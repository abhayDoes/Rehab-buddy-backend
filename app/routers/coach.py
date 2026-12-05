from __future__ import annotations

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, status

from app.core.config import get_settings
from app.schemas import (
    CoachFeedbackRequest,
    CoachIntroRequest,
    CoachPainCheckRequest,
    CoachPainCheckResponse,
    CoachSpeechResponse,
    CoachVoiceTurnRequest,
    CoachVoiceTurnResponse,
)
from app.services import voice_coach_service

router = APIRouter(prefix="/coach", tags=["AI Voice Coach"])


@router.get("/status")
def coach_status() -> dict:
    settings = get_settings()
    return {
        "geminiConfigured": bool(settings.gemini_api_key),
        "gnaniConfigured": bool(settings.gnani_api_key),
        "geminiModel": settings.gemini_model,
    }


@router.post("/intro", response_model=CoachSpeechResponse)
async def get_exercise_intro(payload: CoachIntroRequest) -> CoachSpeechResponse:
    return await voice_coach_service.generate_exercise_intro(payload)


@router.post("/feedback", response_model=CoachSpeechResponse)
async def get_live_feedback(payload: CoachFeedbackRequest) -> CoachSpeechResponse:
    return await voice_coach_service.generate_live_feedback(payload)


@router.post("/pain-check", response_model=CoachPainCheckResponse)
async def check_pain(payload: CoachPainCheckRequest) -> CoachPainCheckResponse:
    return await voice_coach_service.evaluate_pain_check(payload)


@router.post("/voice-turn", response_model=CoachVoiceTurnResponse)
async def handle_voice_turn(payload: CoachVoiceTurnRequest) -> CoachVoiceTurnResponse:
    return await voice_coach_service.process_voice_turn(payload)


@router.post("/voice-audio", response_model=CoachVoiceTurnResponse)
async def handle_voice_audio(
    audio: UploadFile = File(...),
    session_id: str | None = Form(default=None, alias="sessionId"),
    exercise_id: str = Form(default="elbow_flexion_extension_rep", alias="exerciseId"),
    current_angle_deg: float | None = Form(default=None, alias="currentAngleDeg"),
    pain_stop_threshold: int = Form(default=7, alias="painStopThreshold"),
    language: str = Form(default="en"),
    with_audio: bool = Form(default=True, alias="withAudio"),
) -> CoachVoiceTurnResponse:
    audio_bytes = await audio.read()
    if not audio_bytes:
        return CoachVoiceTurnResponse(transcript="", reply_text="", should_stop=False)

    lang_val = "hi" if language == "hi" else "en"
    transcript = await voice_coach_service.transcribe_gnani(
        audio_bytes,
        filename=audio.filename or "speech.wav",
        language=lang_val,
    )
    if not transcript or not transcript.strip():
        return CoachVoiceTurnResponse(transcript="", reply_text="", should_stop=False)

    return await voice_coach_service.process_voice_turn(
        CoachVoiceTurnRequest(
            transcript=transcript.strip(),
            session_id=session_id,
            exercise_id=exercise_id,
            current_angle_deg=current_angle_deg,
            pain_stop_threshold=pain_stop_threshold,
            language=lang_val,  # type: ignore[arg-type]
            with_audio=with_audio,
        )
    )


@router.post("/pain-audio", response_model=CoachPainCheckResponse)
async def check_pain_from_audio(
    audio: UploadFile = File(...),
    exercise_id: str = Form(default="elbow_flexion_extension_rep", alias="exerciseId"),
    pain_stop_threshold: int = Form(default=7, alias="painStopThreshold"),
    language: str = Form(default="en"),
    with_audio: bool = Form(default=True, alias="withAudio"),
) -> CoachPainCheckResponse:
    audio_bytes = await audio.read()
    if not audio_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Recorded audio is empty.",
        )

    lang_val = "hi" if language == "hi" else "en"
    transcript = await voice_coach_service.transcribe_gnani(
        audio_bytes,
        filename=audio.filename or "speech.webm",
        language=lang_val,
    )
    if not transcript:
        fallback_reply = (
            "मैं आपकी आवाज़ साफ़ नहीं सुन पाया। कृपया दोबारा बोलें या दर्द का नंबर लिखें।"
            if lang_val == "hi"
            else "I couldn't hear you clearly. Please speak again or type your pain level."
        )
        audio_b64 = None
        provider = "browser_fallback"
        if with_audio:
            audio_b64, provider = await voice_coach_service.synthesize_gnani(fallback_reply, lang_val)
        return CoachPainCheckResponse(
            transcript=None,
            reply_text=fallback_reply,
            pain_rating=None,
            should_stop=False,
            reason="Speech transcription unavailable or unclear",
            audio_base64=audio_b64,
            provider=provider,  # type: ignore[arg-type]
        )

    return await voice_coach_service.evaluate_pain_check(
        CoachPainCheckRequest(
            transcript=transcript,
            exercise_id=exercise_id,
            pain_stop_threshold=pain_stop_threshold,
            language=lang_val,  # type: ignore[arg-type]
            with_audio=with_audio,
        )
    )
