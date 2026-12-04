from __future__ import annotations

import base64
import json
import logging
import re
import struct
from typing import Any, Dict, Optional, Tuple

import httpx

from app.core.config import get_settings
from app.domain.exercises import ELBOW_FLEXION_EXTENSION_REP, get_exercise_definition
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
    files = {"audio": (filename, audio_bytes, mime_type)}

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
        async with httpx.AsyncClient(timeout=12.0) as client:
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

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{settings.gemini_model}:generateContent?key={settings.gemini_api_key}"
    )
    gen_config: Dict[str, Any] = {"temperature": 0.35, "maxOutputTokens": 220}
    if json_mode:
        gen_config["responseMimeType"] = "application/json"

    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": gen_config,
    }

    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.post(url, json=body)
            if resp.status_code == 200:
                data = resp.json()
                candidates = data.get("candidates") or []
                if candidates:
                    parts = candidates[0].get("content", {}).get("parts") or []
                    if parts and "text" in parts[0]:
                        return str(parts[0]["text"]).strip()
            else:
                logger.warning("Gemini API returned status %s: %s", resp.status_code, resp.text[:200])
    except Exception as exc:
        logger.warning("Gemini API call failed: %s", exc)

    return None


def _fallback_intro(exercise_name: str, mode: str, rep_goal: Optional[int], hold_s: Optional[int], lang: str, patient_name: Optional[str]) -> str:
    greeting = f"Hi {patient_name}, " if patient_name else ""
    if lang == "hi":
        first_line = "कृपया खुद पर ज़्यादा ज़ोर न डालें, और अगर आपको किसी भी तरह की असुविधा महसूस हो तो मुझे तुरंत बताएं।"
        if mode == "hold":
            return (
                f"{first_line} अब {exercise_name} के लिए अपना हाथ कैमरे के सामने रखें "
                f"और {hold_s or 3} सेकंड तक आराम से रोकें।"
            )
        return (
            f"{first_line} अब {exercise_name} के लिए अपनी बांह कैमरे के सामने रखें "
            f"और धीरे-धीरे {rep_goal or 10} दोहराव करें।"
        )
    first_line = f"{greeting}please do not push yourself, and if you feel any type of discomfort, tell me right away."
    if mode == "hold":
        return (
            f"{first_line} Now let's do {exercise_name}: keep your arm visible in the camera "
            f"and hold gently for {hold_s or 3} seconds."
        )
    return (
        f"{first_line} Now let's do {exercise_name}: move smoothly with your arm in view "
        f"for {rep_goal or 10} reps."
    )


async def generate_exercise_intro(req: CoachIntroRequest) -> CoachSpeechResponse:
    ex = get_exercise_definition(req.exercise_id) or ELBOW_FLEXION_EXTENSION_REP
    lang_label = "Hindi (Devanagari, conversational)" if req.language == "hi" else "English"
    prompt = (
        f"You are a warm, caring physiotherapist guiding a fracture recovery patient at home. "
        f"In {lang_label}, start with this exact first sentence: "
        f"'Please do not push yourself, and if you feel any type of discomfort, tell me right away.' (or its natural Hindi equivalent). "
        f"Then in 1 short sentence, explain how to perform '{ex.name}' "
        f"(mode={ex.mode}, repGoal={ex.rep_goal}, holdSeconds={ex.hold_seconds}). "
        f"No markdown or bullet points."
    )
    text = await _call_gemini(prompt) or _fallback_intro(
        ex.name, ex.mode, ex.rep_goal, ex.hold_seconds, req.language, req.patient_name
    )

    audio_b64 = None
    provider = "browser_fallback"
    if req.with_audio:
        audio_b64, provider = await synthesize_gnani(text, payload.language)

    return CoachSpeechResponse(
        text=text,
        audio_base64=audio_b64,
        provider=provider,  # type: ignore[arg-type]
    )


def _fallback_feedback(req: CoachFeedbackRequest) -> str:
    hi = req.language == "hi"
    code = req.feedback_code or ""
    if code == "EXERCISE_COMPLETE":
        return "बहुत बढ़िया! आपने यह सत्र पूरा कर लिया है।" if hi else "Great job! You completed the exercise."
    if code == "TARGET_REACHED":
        return "बहुत अच्छा, इसी स्थिति में रुकें।" if hi else "Good form! Hold steady at the target."
    if code == "RETURN_TO_START":
        return "शाबाश, अब धीरे-धीरे हाथ वापस नीचे लाएं।" if hi else "Nice reach! Now slowly return your arm to the start."
    if code == "POSE_NOT_CLEAR":
        return "आपका हाथ साफ नहीं दिख रहा, थोड़ा पीछे हटें।" if hi else "Your arm is not clearly visible. Step back slightly."
    if code == "PERSON_NOT_VISIBLE":
        return "कृपया कैमरे के सामने आएं।" if hi else "Please step into the camera view."
    if req.form_status in ("incorrect", "needs-adjustment"):
        return "कोहनी को थोड़ा और ऊपर मोड़ें।" if hi else "Bend your elbow a little closer to the target."
    return "धीरे-धीरे कोहनी को लक्ष्य कोण तक मोड़ें।" if hi else "Move smoothly toward the target angle."


async def generate_live_feedback(req: CoachFeedbackRequest) -> CoachSpeechResponse:
    text = ""
    if req.form_status in ("incorrect", "needs-adjustment") or req.feedback_code in ("POSE_NOT_CLEAR", "EXERCISE_COMPLETE"):
        ex = get_exercise_definition(req.exercise_id) or ELBOW_FLEXION_EXTENSION_REP
        lang_label = "Hindi" if req.language == "hi" else "English"
        prompt = (
            f"You are a live physiotherapist coaching '{ex.name}'. "
            f"Current joint angle={req.angle_deg}, targetRange={ex.angle.target_range_deg}, "
            f"formStatus={req.form_status}, feedbackCode={req.feedback_code}, reps={req.rep_count}/{req.rep_goal}. "
            f"Give ONE short, encouraging spoken sentence in {lang_label} correcting their form or praising completion. No markdown."
        )
        text = await _call_gemini(prompt) or ""

    if not text:
        text = _fallback_feedback(req)

    audio_b64 = None
    provider = "browser_fallback"
    if req.with_audio:
        audio_b64, provider = await synthesize_gnani(text, payload.language)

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
            reply = "Thank you for telling me. Please stop the exercise right now and rest your arm. I'm logging this for your doctor."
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
        audio_b64, provider = await synthesize_gnani(reply_text, payload.language)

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
) -> Tuple[str, Optional[float], bool, str]:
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
        return "adapt_range", ang, False, reply

    rating, should_stop, _, pain_reply = _heuristic_pain_parse(
        req.transcript, req.pain_stop_threshold, req.language
    )
    if should_stop:
        return "pain_stop", None, True, pain_reply
    if rating is not None:
        return "pain_ok", None, False, pain_reply
    return "general", None, False, pain_reply


async def process_voice_turn(req: CoachVoiceTurnRequest) -> CoachVoiceTurnResponse:
    lang_label = "Hindi" if req.language == "hi" else "English"
    prompt = (
        f"You are a physiotherapist coaching a patient live during rehab. "
        f"The patient just said: \"{req.transcript}\". "
        f"Their current joint angle is {req.current_angle_deg} degrees, and pain-stop threshold is {req.pain_stop_threshold}/10. "
        f"Classify their intent into STRICT JSON with keys: "
        f"\"intent\": one of \"adapt_range\" (if they say they can only move up to this point / it hurts beyond this angle), "
        f"\"pain_stop\" (if they report severe/sharp pain or want to stop), \"pain_ok\" (mild/no pain), or \"general\". "
        f"\"shouldStop\": boolean (true only for pain_stop). "
        f"\"replyText\": 1 warm spoken sentence in {lang_label} confirming the adjustment or advising safely."
    )

    intent = "general"
    should_stop = False
    reply_text = ""
    adjusted_deg: Optional[float] = None
    adjusted_range: Optional[list[float]] = None

    raw_json = await _call_gemini(prompt, json_mode=True)
    if raw_json:
        try:
            parsed = json.loads(raw_json)
            raw_intent = str(parsed.get("intent") or "general")
            if raw_intent in ("adapt_range", "pain_stop", "pain_ok", "general"):
                intent = raw_intent
            should_stop = bool(parsed.get("shouldStop", False)) or intent == "pain_stop"
            reply_text = str(parsed.get("replyText") or "").strip()
        except Exception:
            pass

    if not reply_text:
        intent, adjusted_deg, should_stop, reply_text = _heuristic_voice_turn(req)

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
        audio_b64, provider = await synthesize_gnani(reply_text, payload.language)

    return CoachVoiceTurnResponse(
        transcript=req.transcript,
        intent=intent,  # type: ignore[arg-type]
        reply_text=reply_text,
        adjusted_target_deg=adjusted_deg,
        adjusted_target_range=adjusted_range,
        should_stop=should_stop,
        audio_base64=audio_b64,
        provider=provider,  # type: ignore[arg-type]
    )
