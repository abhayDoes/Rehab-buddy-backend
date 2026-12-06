from __future__ import annotations

import base64
import json
import logging
import re
import struct
from typing import Any, Dict, Optional, Tuple

import httpx

from app.core.config import get_settings
from app.db.database import db_session
from app.domain.exercises import (
    ELBOW_FLEXION_EXTENSION_REP,
    get_exercise_definition,
    infer_body_region,
    infer_exercise_angle_config,
)
from app.multimedia.tracking_service import tracking_service
from app.schemas import (
    CoachFeedbackRequest,
    CoachIntroRequest,
    CoachPainCheckRequest,
    CoachPainCheckResponse,
    CoachSpeechResponse,
    CoachVoiceTurnRequest,
    CoachVoiceTurnResponse,
)

logger = logging.getLogger(__name__)


async def transcribe_gnani(audio_bytes: bytes, filename: str = "speech.webm", language: str = "en") -> Optional[str]:
    """Transcribe patient speech via Gnani Vachana STT API (Prisma v3)."""
    settings = get_settings()
    if not settings.gnani_api_key or not audio_bytes:
        return None

    headers = {"X-API-Key-ID": settings.gnani_api_key}
    data = {
        "language_code": "hi-IN" if language == "hi" else "en-IN",
    }
    mime_type = "audio/wav" if filename.lower().endswith(".wav") else "audio/webm"
    files = {"audio_file": (filename, audio_bytes, mime_type)}

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(settings.gnani_stt_url, headers=headers, data=data, files=files)
            if resp.status_code == 200:
                body = resp.json()
                text = str(body.get("transcript") or body.get("text") or "").strip()
                if text:
                    return text
            else:
                logger.warning("Gnani STT returned %s: %s", resp.status_code, resp.text[:200])
    except Exception as exc:
        logger.warning("Gnani STT failed: %s", exc)

    return None


def _fix_streaming_wav_header(wav_bytes: bytes) -> bytes:
    """Fix 0xFFFFFFFF streaming placeholder sizes in RIFF/WAV headers so browsers can decode them."""
    if len(wav_bytes) < 44 or wav_bytes[:4] != b"RIFF" or wav_bytes[8:12] != b"WAVE":
        return wav_bytes
    buf = bytearray(wav_bytes)
    # RIFF chunk size = total length - 8
    buf[4:8] = struct.pack("<I", len(buf) - 8)
    data_idx = buf.find(b"data", 12)
    if data_idx != -1 and data_idx + 8 <= len(buf):
        data_size = len(buf) - (data_idx + 8)
        buf[data_idx + 4 : data_idx + 8] = struct.pack("<I", data_size)
    return bytes(buf)


async def synthesize_gnani(text: str, language: str = "en") -> Tuple[Optional[str], str]:
    """Synthesize speech via Gnani Vachana TTS API (Timbre) and return (base64_audio, provider)."""
    settings = get_settings()
    if not settings.gnani_api_key or not text.strip():
        return None, "browser_fallback"

    headers = {
        "X-API-Key-ID": settings.gnani_api_key,
        "Content-Type": "application/json",
    }
    payload = {
        "text": text,
        "voice": settings.gnani_tts_voice,
        "model": settings.gnani_tts_model,
        "language": "hi-IN" if language == "hi" else "en-IN",
        "audio_config": {
            "sample_rate": 24000,
            "encoding": "linear_pcm",
            "container": "wav",
        },
    }

    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.post(settings.gnani_tts_url, headers=headers, json=payload)
            if resp.status_code == 200 and resp.content:
                fixed_wav = _fix_streaming_wav_header(resp.content)
                b64 = base64.b64encode(fixed_wav).decode("ascii")
                return b64, "gnani"
            logger.warning("Gnani TTS returned status %s: %s", resp.status_code, resp.text[:200])
    except Exception as exc:
        logger.warning("Gnani TTS failed: %s", exc)

    return None, "browser_fallback"


async def _call_gemini(prompt: str, json_mode: bool = False) -> Optional[str]:
    settings = get_settings()
    if not settings.gemini_api_key:
        return None

    gen_config: Dict[str, Any] = {"temperature": 0.35, "maxOutputTokens": 512}
    if json_mode:
        gen_config["responseMimeType"] = "application/json"

    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": gen_config,
    }

    models_to_try = [settings.gemini_model]
    if settings.gemini_model != "gemini-3.5-flash-lite":
        models_to_try.append("gemini-3.5-flash-lite")

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            for model_name in models_to_try:
                url = (
                    f"https://generativelanguage.googleapis.com/v1beta/models/"
                    f"{model_name}:generateContent?key={settings.gemini_api_key}"
                )
                resp = await client.post(url, json=body)
                if resp.status_code == 200:
                    data = resp.json()
                    candidates = data.get("candidates") or []
                    if candidates:
                        parts = candidates[0].get("content", {}).get("parts") or []
                        if parts and "text" in parts[0]:
                            return str(parts[0]["text"]).strip()
                    return None
                if resp.status_code == 404:
                    logger.warning("Gemini model %s returned 404, trying fallback", model_name)
                    continue
                logger.warning("Gemini API returned status %s: %s", resp.status_code, resp.text[:200])
                return None
    except Exception as exc:
        logger.warning("Gemini API call failed: %s", exc)

    return None


def _resolve_exercise_meta(exercise_id: str) -> Tuple[str, str, Optional[int], Optional[int], str, str]:
    """
    Return (name, mode, rep_goal, hold_seconds, limb_en, limb_hi) for any
    built-in or uploaded library exercise.
    """
    ex = get_exercise_definition(exercise_id)
    name = ex.name if ex else exercise_id.replace("_", " ")
    mode = ex.mode if ex else "rep"
    rep_goal = ex.rep_goal if ex else 10
    hold_seconds = ex.hold_seconds if ex else None
    body_part = ""

    if ex is None and exercise_id:
        try:
            with db_session() as conn:
                row = conn.execute(
                    "SELECT name, body_part, mode, rep_goal, hold_seconds FROM exercise_library WHERE exercise_id = ?",
                    (exercise_id,),
                ).fetchone()
            if row:
                name = str(row["name"] or name)
                body_part = str(row["body_part"] or "")
                mode = row["mode"] if row["mode"] in ("rep", "hold") else "rep"
                rep_goal = row["rep_goal"] or (10 if mode == "rep" else None)
                hold_seconds = row["hold_seconds"] if mode == "hold" else None
        except Exception:
            pass

    text = f"{name} {body_part}".lower()
    if any(k in text for k in ("leg", "hip", "knee", "ankle", "squat", "calf", "foot", "thigh")):
        limb_en, limb_hi = "leg", "पैर"
    elif "shoulder" in text or "pendulum" in text or "abduction" in text:
        limb_en, limb_hi = "shoulder and arm", "कंधा और हाथ"
    elif any(k in text for k in ("back", "spine", "neck", "torso", "trunk")):
        limb_en, limb_hi = "upper body", "ऊपरी शरीर"
    else:
        limb_en, limb_hi = "arm", "हाथ"

    return name, mode, rep_goal, hold_seconds, limb_en, limb_hi


def _fallback_intro(
    exercise_name: str,
    mode: str,
    rep_goal: Optional[int],
    hold_s: Optional[int],
    lang: str,
    patient_name: Optional[str],
    limb_en: str = "arm",
    limb_hi: str = "हाथ",
) -> str:
    greeting = f"Hi {patient_name}, " if patient_name else ""
    if lang == "hi":
        first_line = "कृपया खुद पर ज़्यादा ज़ोर न डालें, और अगर आपको किसी भी तरह की असुविधा महसूस हो तो मुझे तुरंत बताएं।"
        if mode == "hold":
            return (
                f"{first_line} अब {exercise_name} के लिए अपना {limb_hi} कैमरे के सामने रखें "
                f"और {hold_s or 3} सेकंड तक आराम से रोकें।"
            )
        return (
            f"{first_line} अब {exercise_name} के लिए अपना {limb_hi} कैमरे के सामने रखें "
            f"और धीरे-धीरे {rep_goal or 10} दोहराव करें।"
        )
    first_line = f"{greeting}please do not push yourself, and if you feel any type of discomfort, tell me right away."
    if mode == "hold":
        return (
            f"{first_line} Now let's do {exercise_name}: keep your {limb_en} visible in the camera "
            f"and hold gently for {hold_s or 3} seconds."
        )
    return (
        f"{first_line} Now let's do {exercise_name}: move smoothly with your {limb_en} in view "
        f"for {rep_goal or 10} reps."
    )


async def generate_exercise_intro(req: CoachIntroRequest) -> CoachSpeechResponse:
    name, mode, rep_goal, hold_seconds, limb_en, limb_hi = _resolve_exercise_meta(req.exercise_id)
    lang_label = "Hindi (Devanagari, conversational)" if req.language == "hi" else "English"
    prompt = (
        f"You are a warm, caring physiotherapist guiding a rehabilitation patient at home. "
        f"In {lang_label}, start with this exact first sentence: "
        f"'Please do not push yourself, and if you feel any type of discomfort, tell me right away.' (or its natural Hindi equivalent). "
        f"Then in 1 short sentence, explain how to perform '{name}' "
        f"(bodyPart={limb_en}, mode={mode}, repGoal={rep_goal}, holdSeconds={hold_seconds}). "
        f"No markdown or bullet points."
    )
    text = await _call_gemini(prompt) or _fallback_intro(
        name, mode, rep_goal, hold_seconds, req.language, req.patient_name, limb_en, limb_hi
    )

    audio_b64 = None
    provider = "browser_fallback"
    if req.with_audio:
        audio_b64, provider = await synthesize_gnani(text, req.language)

    return CoachSpeechResponse(
        text=text,
        audio_base64=audio_b64,
        provider=provider,  # type: ignore[arg-type]
    )


def _fallback_feedback(req: CoachFeedbackRequest) -> str:
    hi = req.language == "hi"
    code = req.feedback_code or ""
    _, _, _, _, limb_en, limb_hi = _resolve_exercise_meta(req.exercise_id)
    if code == "EXERCISE_COMPLETE":
        return "बहुत बढ़िया! आपने यह सत्र पूरा कर लिया है।" if hi else "Great job! You completed the exercise."
    if code == "TARGET_REACHED":
        return "बहुत अच्छा, इसी स्थिति में रुकें।" if hi else "Good form! Hold steady at the target."
    if code == "RETURN_TO_START":
        return (
            f"शाबाश, अब धीरे-धीरे {limb_hi} वापस शुरुआती स्थिति में लाएं।"
            if hi
            else f"Nice reach! Now slowly return your {limb_en} to the start."
        )
    if code == "POSE_NOT_CLEAR":
        return (
            f"आपका {limb_hi} साफ नहीं दिख रहा, थोड़ा पीछे हटें।"
            if hi
            else f"Your {limb_en} is not clearly visible. Step back slightly."
        )
    if code == "POSTURE_TORSO_LEAN":
        return (
            "आपका शरीर एक तरफ झुक रहा है। अपनी पीठ सीधी रखें और केवल जोड़ को हिलाएं।"
            if hi
            else "Your form needs adjustment—your torso is leaning. Keep your back straight, engage your core, and move only the target joint."
        )
    if code == "POSTURE_SHOULDER_HIKE":
        return (
            "आपका कंधा ऊपर उठ रहा है। दोनों कंधों को नीचे और बराबर रखें।"
            if hi
            else "Your form is off—you are hiking your shoulder. Relax both shoulders down away from your ears and keep them level."
        )
    if code == "POSTURE_HIP_TILT":
        return (
            "आपके कूल्हे एक तरफ झुक रहे हैं। दोनों तरफ से कमर को सीधा और स्थिर रखें।"
            if hi
            else "Your hips are tilting unevenly. Keep your pelvis level and steady on both sides."
        )
    if code == "POSTURE_ELBOW_DRIFT":
        return (
            "आपकी कोहनी शरीर से दूर जा रही है। ऊपरी बांह को पसलियों के पास टिकाकर रखें।"
            if hi
            else "Your upper arm is drifting away from your body. Tuck your elbow close to your ribs and bend only at the elbow."
        )
    if code == "POSTURE_KNEE_BENT":
        return (
            "आपका घुटना मुड़ रहा है। पैर उठाते समय घुटने को बिल्कुल सीधा रखें।"
            if hi
            else "Your knee is bending. Keep your leg straight and gently lock your knee as you lift."
        )
    if code == "POSTURE_ARM_BENT":
        return (
            "पेंडुलम स्विंग में अपनी बांह को ढीला और सीधा रखें।"
            if hi
            else "Keep your arm relaxed and straight as it swings gently."
        )
    if code == "FORM_TOO_FAST":
        return (
            "आप बहुत तेज़ी से कर रहे हैं। बेहतर नियंत्रण के लिए धीरे-धीरे अभ्यास करें।"
            if hi
            else "You are moving too fast. Slow down and control each repetition smoothly for better form."
        )
    if code == "FORM_OVERSHOOT":
        return (
            f"आप लक्ष्य कोण से आगे निकल गए हैं। अपने {limb_hi} को थोड़ा वापस लाएं।"
            if hi
            else f"You went past the target range. Ease your {limb_en} back slightly to stay within the safe angle."
        )
    if code == "PERSON_NOT_VISIBLE":
        return "कृपया कैमरे के सामने आएं।" if hi else "Please step into the camera view."
    if req.form_status in ("incorrect", "needs-adjustment"):
        return (
            f"फॉर्म सही नहीं है—अपने {limb_hi} को धीरे-धीरे सही लक्ष्य कोण की ओर लाएं।"
            if hi
            else f"Your form needs adjustment—move your {limb_en} smoothly toward the target angle and keep your posture upright."
        )
    return (
        f"धीरे-धीरे {limb_hi} को लक्ष्य कोण तक ले जाएं।"
        if hi
        else f"Move your {limb_en} smoothly toward the target angle."
    )


async def generate_live_feedback(req: CoachFeedbackRequest) -> CoachSpeechResponse:
    text = ""
    if req.form_status in ("incorrect", "needs-adjustment") or req.feedback_code in ("POSE_NOT_CLEAR", "EXERCISE_COMPLETE"):
        name, _, _, _, limb_en, _ = _resolve_exercise_meta(req.exercise_id)
        ex = get_exercise_definition(req.exercise_id)
        target_range = (
            ex.angle.target_range_deg
            if ex
            else infer_exercise_angle_config(name, limb_en).target_range_deg
        )
        lang_label = "Hindi" if req.language == "hi" else "English"
        prompt = (
            f"You are a strict, supportive live physiotherapist coaching '{name}' (focus body part: {limb_en}). "
            f"Current joint angle={req.angle_deg}, targetRange={target_range}, "
            f"formStatus={req.form_status}, feedbackCode={req.feedback_code}, reps={req.rep_count}/{req.rep_goal}. "
            f"If formStatus is 'incorrect' or 'needs-adjustment' or feedbackCode starts with 'POSTURE_' or 'FORM_', "
            f"explicitly tell the patient what is wrong with their form/posture AND give one clear, practical tip to improve it "
            f"(referring specifically to their {limb_en}, never say arm for a leg exercise). "
            f"Respond in 1 to 2 short spoken sentences in {lang_label}. No markdown."
        )
        text = await _call_gemini(prompt) or ""

    if not text:
        text = _fallback_feedback(req)

    audio_b64 = None
    provider = "browser_fallback"
    if req.with_audio:
        audio_b64, provider = await synthesize_gnani(text, req.language)

    return CoachSpeechResponse(
        text=text,
        audio_base64=audio_b64,
        provider=provider,  # type: ignore[arg-type]
    )


def _heuristic_pain_parse(transcript: str, threshold: int, lang: str) -> Tuple[Optional[int], bool, str, str]:
    lower = transcript.lower()
    nums = re.findall(r"\b(10|[0-9])\b", lower)
    rating = int(nums[0]) if nums else None

    sharp_words = ["sharp", "severe", "bad", "stop", "can't", "cannot", "tears", "बहुत दर्द", "तेज़", "रुक"]
    mild_ok_words = ["no pain", "fine", "good", "okay", "ok", "zero", "none", "ठीक", "दर्द नहीं"]

    has_sharp = any(w in lower for w in sharp_words)
    is_fine = any(w in lower for w in mild_ok_words) and rating is None

    if is_fine:
        rating = 0

    should_stop = has_sharp or (rating is not None and rating >= threshold)
    reason = "Pain reached threshold or sharp pain reported" if should_stop else "Pain within safe range"

    if lang == "hi":
        if should_stop:
            reply = "समझ गया। कृपया अभी अभ्यास रोक दें और आराम करें। मैंने आपके डॉक्टर को अलर्ट भेज दिया है।"
        elif rating is not None:
            reply = f"धन्यवाद, दर्द स्तर {rating} दर्ज किया गया है। आप धीरे-धीरे अभ्यास जारी रख सकते हैं।"
        else:
            reply = "धन्यवाद। यदि दर्द बढ़े तो तुरंत रुक जाएं। आप जारी रख सकते हैं।"
    else:
        if should_stop:
            reply = "Thank you for telling me. Please stop the exercise right now and rest. I'm logging this for your doctor."
        elif rating is not None:
            reply = f"Got it, pain rated {rating} out of 10. That's within your safe range—take it slow and continue."
        else:
            reply = "Thanks for checking in. Stay comfortable and stop anytime if pain increases."

    return rating, should_stop, reason, reply


async def evaluate_pain_check(req: CoachPainCheckRequest) -> CoachPainCheckResponse:
    lang_label = "Hindi" if req.language == "hi" else "English"
    prompt = (
        f"You are a physiotherapist checking on a patient mid-rehab. "
        f"The patient said: \"{req.transcript}\". "
        f"Their clinical pain-stop threshold is {req.pain_stop_threshold}/10 "
        f"(pain before session was {req.pain_before}). "
        f"Respond with STRICT JSON with keys: "
        f"\"painRating\" (integer 0-10 or null), "
        f"\"shouldStop\" (boolean: true if painRating >= {req.pain_stop_threshold} or sharp/worsening pain), "
        f"\"reason\" (short string), "
        f"\"replyText\" (1-2 warm, caring sentences in {lang_label} telling them whether to stop or continue safely)."
    )

    raw_json = await _call_gemini(prompt, json_mode=True)
    rating: Optional[int] = None
    should_stop = False
    reason: Optional[str] = None
    reply_text = ""

    if raw_json:
        try:
            parsed = json.loads(raw_json)
            raw_rating = parsed.get("painRating")
            if isinstance(raw_rating, (int, float)) and 0 <= int(raw_rating) <= 10:
                rating = int(raw_rating)
            should_stop = bool(parsed.get("shouldStop", False))
            if rating is not None and rating >= req.pain_stop_threshold:
                should_stop = True
            reason = str(parsed.get("reason") or "")
            reply_text = str(parsed.get("replyText") or "").strip()
        except Exception as exc:
            logger.warning("Failed to parse Gemini pain check JSON: %s", exc)

    if not reply_text:
        rating, should_stop, reason, reply_text = _heuristic_pain_parse(
            req.transcript, req.pain_stop_threshold, req.language
        )

    audio_b64 = None
    provider = "browser_fallback"
    if req.with_audio:
        audio_b64, provider = await synthesize_gnani(reply_text, req.language)

    return CoachPainCheckResponse(
        transcript=req.transcript,
        reply_text=reply_text,
        pain_rating=rating,
        should_stop=should_stop,
        reason=reason,
        audio_base64=audio_b64,
        provider=provider,  # type: ignore[arg-type]
    )


def _heuristic_voice_turn(
    req: CoachVoiceTurnRequest,
) -> Tuple[str, Optional[int], Optional[float], bool, str]:
    lower = req.transcript.lower()
    limit_phrases = [
        "only do till",
        "till this",
        "till here",
        "up to here",
        "as far as",
        "my limit",
        "hurts after",
        "pain after",
        "can't go further",
        "cannot go further",
        "yahi tak",
        "यहीं तक",
        "इसके आगे दर्द",
    ]
    if any(p in lower for p in limit_phrases) and req.current_angle_deg is not None:
        ang = round(req.current_angle_deg, 1)
        reply = (
            f"समझ गया, मैंने आपका लक्ष्य {int(round(ang))} डिग्री पर सेट कर दिया है। अब आपके अगले दोहराव यहीं तक गिने जाएंगे।"
            if req.language == "hi"
            else f"Got it. I have adjusted your target to {int(round(ang))} degrees so your next reps count safely right here."
        )
        return "adapt_range", None, ang, False, reply

    rating, should_stop, _, pain_reply = _heuristic_pain_parse(
        req.transcript, req.pain_stop_threshold, req.language
    )
    if should_stop:
        stop_reply = (
            "आपका दर्द ज़्यादा लग रहा है। कृपया अभी यह अभ्यास बंद करें और अपने डॉक्टर से बात करें।"
            if req.language == "hi"
            else "Your pain sounds severe. Please end this exercise right now, rest, and talk to your doctor before continuing."
        )
        return "pain_stop", rating, None, True, stop_reply

    discomfort_phrases = [
        "feeling wrong",
        "feels wrong",
        "pain is increasing",
        "pain increasing",
        "hurting more",
        "getting worse",
        "uncomfortable",
        "discomfort",
        "pain",
        "hurt",
        "dard",
        "दर्द",
    ]
    if rating is not None:
        if rating >= 4 and req.current_angle_deg is not None:
            ang = round(req.current_angle_deg, 1)
            reply = (
                f"समझ गया, दर्द {rating}/10 है। मैंने लक्ष्य को {int(round(ang))} डिग्री पर हल्का कर दिया है। आराम से करें और बढ़ने पर बताएं।"
                if req.language == "hi"
                else f"Thanks for rating your pain {rating} out of 10. I've adjusted your target gently to {int(round(ang))} degrees — stop and tell me if it increases."
            )
            return "adapt_range", rating, ang, False, reply
        return "pain_ok", rating, None, False, pain_reply

    if any(p in lower for p in discomfort_phrases):
        ask_reply = (
            "मैं समझ रहा हूँ। कृपया 0 से 10 के बीच अपना दर्द बताएं, ताकि मैं अभ्यास को सुरक्षित रूप से समायोजित कर सकूँ।"
            if req.language == "hi"
            else "I hear you. Please rate your pain from 0 to 10 so I can adjust the exercise safely or help you stop."
        )
        return "ask_pain_rating", None, None, False, ask_reply

    return "general", None, None, False, pain_reply


async def process_voice_turn(req: CoachVoiceTurnRequest) -> CoachVoiceTurnResponse:
    lang_label = "Hindi" if req.language == "hi" else "English"
    ex_def = get_exercise_definition(req.exercise_id)
    ex_name = ex_def.name if ex_def else req.exercise_id.replace("_", " ")
    prompt = (
        f"You are a caring, knowledgeable physiotherapist coaching a patient live during their {ex_name} exercise. "
        f"The patient just said: \"{req.transcript}\". "
        f"Their current joint angle is {req.current_angle_deg} degrees, and pain-stop threshold is {req.pain_stop_threshold}/10. "
        f"Respond in STRICT JSON with keys:\n"
        f"- \"intent\": one of \"adapt_range\" (if they say they can only move up to this point / it hurts beyond this angle / moderate pain 4-{max(4, req.pain_stop_threshold - 1)}), "
        f"\"pain_stop\" (if severe/sharp/unbearable pain or rating >= {req.pain_stop_threshold}), "
        f"\"ask_pain_rating\" (if they say they feel wrong, discomfort, or pain is increasing without a 0-10 number), "
        f"\"pain_ok\" (low pain 0-3 or feeling good), or \"general\" (questions about form, breathing, speed, posture, clicking, soreness, or general conversation).\n"
        f"- \"painRating\": integer 0-10 if mentioned, else null.\n"
        f"- \"shouldStop\": boolean (true only for pain_stop).\n"
        f"- \"replyText\": 1-2 warm, natural spoken sentences in {lang_label}. "
        f"If the patient asked a physiotherapy question, directly answer their question clearly and safely in the context of {ex_name}. "
        f"If ask_pain_rating, ask them to rate their pain from 0 to 10. "
        f"If pain_stop, tell them to end the exercise now and talk to their doctor."
    )

    intent = "general"
    should_stop = False
    reply_text = ""
    pain_rating: Optional[int] = None
    adjusted_deg: Optional[float] = None
    adjusted_range: Optional[list[float]] = None

    raw_json = await _call_gemini(prompt, json_mode=True)
    if raw_json:
        try:
            parsed = json.loads(raw_json)
            raw_intent = str(parsed.get("intent") or "general")
            if raw_intent in ("adapt_range", "pain_stop", "pain_ok", "ask_pain_rating", "general"):
                intent = raw_intent
            raw_rating = parsed.get("painRating")
            if isinstance(raw_rating, (int, float)) and 0 <= int(raw_rating) <= 10:
                pain_rating = int(raw_rating)
            if pain_rating is not None and pain_rating >= req.pain_stop_threshold:
                intent = "pain_stop"
            should_stop = bool(parsed.get("shouldStop", False)) or intent == "pain_stop"
            reply_text = str(parsed.get("replyText") or "").strip()
        except Exception:
            pass

    if not reply_text:
        intent, pain_rating, adjusted_deg, should_stop, reply_text = _heuristic_voice_turn(req)

    if intent == "adapt_range" and req.current_angle_deg is not None:
        adjusted_deg = round(req.current_angle_deg, 1)
        if req.session_id:
            updated_ex = tracking_service.adapt_target_range(req.session_id, adjusted_deg)
            if updated_ex:
                adjusted_range = list(updated_ex.angle.target_range_deg)
        if not adjusted_range:
            adjusted_range = [
                max(0.0, round(adjusted_deg - 10.0, 1)),
                min(180.0, round(adjusted_deg + 10.0, 1)),
            ]

    audio_b64 = None
    provider = "browser_fallback"
    if req.with_audio and reply_text:
        audio_b64, provider = await synthesize_gnani(reply_text, req.language)

    return CoachVoiceTurnResponse(
        transcript=req.transcript,
        intent=intent,  # type: ignore[arg-type]
        reply_text=reply_text,
        pain_rating=pain_rating,
        adjusted_target_deg=adjusted_deg,
        adjusted_target_range=adjusted_range,
        should_stop=should_stop,
        audio_base64=audio_b64,
        provider=provider,  # type: ignore[arg-type]
    )
