from __future__ import annotations

from typing import Literal, Optional, List
from pydantic import BaseModel, ConfigDict, Field


def to_camel(string: str) -> str:
    parts = string.split("_")
    return parts[0] + "".join(word.capitalize() for word in parts[1:])


class CamelModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        from_attributes=True,
    )


# ---------------------------------------------------------------------------
# Auth Schemas (Firebase + Demo Fallback)
# ---------------------------------------------------------------------------

AuthRole = Literal["patient", "doctor"]


class AuthSession(CamelModel):
    user_id: str
    display_name: str
    email: str
    role: AuthRole
    signed_in_at: str
    is_demo: bool = False


class FirebaseVerifyRequest(CamelModel):
    id_token: str
    role: Optional[AuthRole] = None
    display_name: Optional[str] = None


class DemoLoginRequest(CamelModel):
    role: AuthRole = "patient"
    display_name: Optional[str] = None
    email: Optional[str] = None


class RoleUpdateRequest(CamelModel):
    role: AuthRole


# ---------------------------------------------------------------------------
# Motion & Exercise Schemas
# ---------------------------------------------------------------------------

ExerciseMode = Literal["rep", "hold"]
BodyRegion = Literal["upper_limb", "lower_limb", "spine"]
BodySide = Literal["left", "right"]
ClinicianReviewStatus = Literal["demo_unvalidated", "reviewed"]

TrackingStatus = Literal[
    "idle",
    "initializing",
    "ready",
    "tracking",
    "no_person",
    "low_confidence",
    "paused",
    "completed",
    "error",
]

FormStatus = Literal[
    "correct",
    "incorrect",
    "insufficient_data",
    "not_evaluated",
    "needs-adjustment",
]

MovementPhase = Literal[
    "waiting",
    "outbound",
    "target",
    "returning",
    "holding",
    "complete",
]


class ExerciseAngleConfig(CamelModel):
    proximal: str
    vertex: str
    distal: str
    start_range_deg: List[float] = Field(min_length=2, max_length=2)
    target_range_deg: List[float] = Field(min_length=2, max_length=2)
    tolerance_deg: float


class ExerciseDefinition(CamelModel):
    id: str
    name: str
    body_region: BodyRegion
    side: BodySide
    mode: ExerciseMode
    angle: ExerciseAngleConfig
    rep_goal: Optional[int] = None
    hold_seconds: Optional[int] = None
    min_landmark_visibility: float = 0.65
    target_entry_dwell_ms: int = 200
    max_tracking_gap_ms: int = 1000
    max_cycle_duration_ms: Optional[int] = 15000
    max_angular_velocity_deg_per_sec: Optional[float] = 900.0
    clinician_review_status: ClinicianReviewStatus = "demo_unvalidated"


class NormalizedLandmarkSchema(CamelModel):
    x: float
    y: float
    z: float = 0.0
    visibility: float = 1.0
    presence: float = 1.0


class TrackingSnapshot(CamelModel):
    status: TrackingStatus
    updated_at: int
    form_status: FormStatus
    phase: MovementPhase
    angle_deg: Optional[float] = None
    rep_count: int = 0
    rep_goal: Optional[int] = None
    hold_elapsed_ms: int = 0
    hold_goal_ms: Optional[int] = None
    hold_complete: bool = False
    feedback_code: Optional[str] = None
    confidence: Optional[float] = None
    fps: Optional[float] = None
    missing_landmarks: List[str] = Field(default_factory=list)
    error_code: Optional[str] = None


class TrackingFrameResponse(CamelModel):
    snapshot: TrackingSnapshot
    landmarks: Optional[List[NormalizedLandmarkSchema]] = None
    inference_ms: Optional[float] = None


class TrackingSessionStartRequest(CamelModel):
    exercise_id: Optional[str] = None
    exercise: Optional[ExerciseDefinition] = None
    patient_id: Optional[str] = None


class TrackingSessionStartResponse(CamelModel):
    session_id: str
    exercise: ExerciseDefinition
    snapshot: TrackingSnapshot


class TrackingFrameInput(CamelModel):
    image_base64: Optional[str] = None
    landmarks: Optional[List[NormalizedLandmarkSchema]] = None
    width: Optional[int] = None
    height: Optional[int] = None
    timestamp_ms: Optional[float] = None


class TrackingSessionResult(CamelModel):
    exercise_id: str
    started_at: str
    ended_at: str
    rep_count: int
    hold_completed_ms: int
    accuracy_percent: Optional[float] = None
    correct_frames: int
    evaluated_frames: int
    average_fps: Optional[float] = None
    stop_reason: Literal["completed", "user_stopped", "tracking_error", "camera_lost"]


# ---------------------------------------------------------------------------
# Patient & Doctor Schemas
# ---------------------------------------------------------------------------

class PatientExerciseAssignment(CamelModel):
    exercise_id: str
    display_name: str
    short_description: str
    instruction_key: str
    demo_asset_path: Optional[str] = None
    clinician_review_status: ClinicianReviewStatus = "demo_unvalidated"
    tracking_definition: ExerciseDefinition


class PatientPlan(CamelModel):
    patient_id: str
    plan_id: str
    assigned_at: str
    pain_stop_threshold: int = Field(ge=0, le=10)
    duration_days: Optional[int] = Field(default=None, ge=1, le=365)
    assigned_exercises: List[PatientExerciseAssignment]


class PatientSessionRecord(CamelModel):
    id: str
    patient_id: str
    exercise_id: str
    started_at: str
    ended_at: str
    reps_completed: int = Field(ge=0)
    rep_goal: Optional[int] = None
    hold_completed_ms: int = Field(ge=0)
    hold_goal_ms: Optional[int] = None
    accuracy_percent: Optional[float] = None
    pain_before: int = Field(ge=0, le=10)
    pain_after: int = Field(ge=0, le=10)
    derived_data_consent_granted: bool = False
    derived_data_consent_at: Optional[str] = None
    stop_reason: str
    duration_seconds: int = Field(ge=0)


class PatientProgressSummary(CamelModel):
    patient_id: str
    total_sessions: int
    completed_sessions: int
    adherence_percent: Optional[float] = None
    average_accuracy_percent: Optional[float] = None
    latest_pain_rating: Optional[int] = None
    pain_alert_count: int = 0
    total_reps: int = 0
    total_hold_ms: int = 0


class DoctorPatientSummaryDTO(CamelModel):
    patient_id: str
    display_name: str
    assigned_plan_id: Optional[str] = None
    access_code: Optional[str] = None
    last_session_at: Optional[str] = None
    adherence_percent: Optional[float] = None
    latest_pain_rating: Optional[int] = None
    pain_alert_count: int = 0


class DoctorPlanUpdateDTO(CamelModel):
    patient_id: str
    doctor_id: str
    plan: PatientPlan
    updated_at: str
    operation_id: Optional[str] = None


class DoctorPlanSaveResult(CamelModel):
    outcome: Literal["synced_cloud", "saved_local_pending_sync", "saved_offline_demo"]
    durable_storage: bool = True
    warning_code: Optional[str] = None
    access_code: Optional[str] = None


class CodeLoginRequest(CamelModel):
    access_code: str = Field(min_length=4, max_length=10)


class DoctorMessageUpdate(CamelModel):
    message: str = Field(min_length=1, max_length=1000)


class DoctorMessageDTO(CamelModel):
    patient_id: str
    message: Optional[str] = None
    updated_at: Optional[str] = None


class PatientExerciseItemInput(CamelModel):
    exercise_id: str = Field(min_length=1)
    rep_goal: Optional[int] = Field(default=None, ge=1, le=100)
    side: Optional[BodySide] = None


class CreatePatientInput(CamelModel):
    display_name: str = Field(min_length=1)
    age: Optional[int] = Field(default=None, ge=1, le=120)
    email: Optional[str] = None
    injury_focus: Optional[str] = None
    side: Optional[BodySide] = None
    exercise_id: Optional[str] = None
    rep_goal: Optional[int] = Field(default=None, ge=1, le=100)
    duration_days: Optional[int] = Field(default=None, ge=1, le=365)
    exercises: Optional[List[PatientExerciseItemInput]] = None


# ---------------------------------------------------------------------------
# AI Voice Coach Schemas (Gemini + Gnani)
# ---------------------------------------------------------------------------

class CoachIntroRequest(CamelModel):
    exercise_id: str = "elbow_flexion_extension_rep"
    language: Literal["en", "hi"] = "en"
    patient_name: Optional[str] = None
    with_audio: bool = True


class CoachFeedbackRequest(CamelModel):
    exercise_id: str = "elbow_flexion_extension_rep"
    language: Literal["en", "hi"] = "en"
    form_status: FormStatus = "not_evaluated"
    phase: MovementPhase = "waiting"
    feedback_code: Optional[str] = None
    angle_deg: Optional[float] = None
    rep_count: int = 0
    rep_goal: Optional[int] = None
    with_audio: bool = True


class CoachSpeechResponse(CamelModel):
    text: str
    audio_base64: Optional[str] = None
    content_type: str = "audio/wav"
    provider: Literal["gnani", "browser_fallback"] = "browser_fallback"


class CoachPainCheckRequest(CamelModel):
    transcript: str = Field(min_length=1)
    exercise_id: str = "elbow_flexion_extension_rep"
    pain_stop_threshold: int = Field(default=7, ge=0, le=10)
    pain_before: Optional[int] = Field(default=None, ge=0, le=10)
    language: Literal["en", "hi"] = "en"
    with_audio: bool = True


class CoachPainCheckResponse(CamelModel):
    transcript: Optional[str] = None
    reply_text: str
    pain_rating: Optional[int] = None
    should_stop: bool = False
    reason: Optional[str] = None
    audio_base64: Optional[str] = None
    content_type: str = "audio/wav"
    provider: Literal["gnani", "browser_fallback"] = "browser_fallback"


class CoachVoiceTurnRequest(CamelModel):
    transcript: str = Field(min_length=1)
    session_id: Optional[str] = None
    exercise_id: str = "elbow_flexion_extension_rep"
    current_angle_deg: Optional[float] = None
    pain_stop_threshold: int = Field(default=7, ge=0, le=10)
    language: Literal["en", "hi"] = "en"
    with_audio: bool = True


class CoachVoiceTurnResponse(CamelModel):
    transcript: str
    intent: Literal["adapt_range", "pain_stop", "pain_ok", "ask_pain_rating", "general"] = "general"
    reply_text: str
    pain_rating: Optional[int] = None
    adjusted_target_deg: Optional[float] = None
    adjusted_target_range: Optional[List[float]] = None
    should_stop: bool = False
    audio_base64: Optional[str] = None
    content_type: str = "audio/wav"
    provider: Literal["gnani", "browser_fallback"] = "browser_fallback"
