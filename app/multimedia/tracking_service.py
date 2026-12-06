from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Optional

from app.db.database import db_session
from app.domain.exercises import (
    ELBOW_FLEXION_EXTENSION_REP,
    get_exercise_definition,
    infer_body_region,
    infer_exercise_angle_config,
)
from app.multimedia.angle_calculator import calculate_joint_angle
from app.multimedia.form_evaluator import evaluate_strict_posture
from app.multimedia.pose_detector import pose_detector
from app.multimedia.rep_state_machine import RepStateMachine
from app.schemas import (
    ExerciseDefinition,
    NormalizedLandmarkSchema,
    TrackingFrameInput,
    TrackingFrameResponse,
    TrackingSessionResult,
    TrackingSessionStartResponse,
    TrackingSnapshot,
)


@dataclass
class ActiveTrackingSession:
    session_id: str
    exercise: ExerciseDefinition
    state_machine: RepStateMachine
    started_at: str
    started_mono_ms: float = field(default_factory=lambda: time.monotonic() * 1000.0)
    is_paused: bool = False
    frame_count: int = 0
    latest_snapshot: Optional[TrackingSnapshot] = None
    angle_history: List[tuple[float, float]] = field(default_factory=list)
    consecutive_posture_fault_code: Optional[str] = None
    consecutive_posture_fault_count: int = 0


class TrackingService:
    def __init__(self) -> None:
        self._sessions: Dict[str, ActiveTrackingSession] = {}

    def start_session(
        self,
        exercise_id: Optional[str] = None,
        exercise: Optional[ExerciseDefinition] = None,
    ) -> TrackingSessionStartResponse:
        resolved = exercise or (get_exercise_definition(exercise_id) if exercise_id else None)
        if resolved is None and exercise_id:
            with db_session() as conn:
                lib_row = conn.execute(
                    "SELECT * FROM exercise_library WHERE exercise_id = ?",
                    (exercise_id,),
                ).fetchone()
            if lib_row:
                mode = lib_row["mode"] if lib_row["mode"] in ("rep", "hold") else "rep"
                bp = str(lib_row["body_part"] or "elbow")
                resolved = ExerciseDefinition(
                    id=lib_row["exercise_id"],
                    name=lib_row["name"],
                    body_region=infer_body_region(lib_row["name"], bp),
                    side="left",
                    mode=mode,
                    angle=infer_exercise_angle_config(lib_row["name"], bp),
                    rep_goal=lib_row["rep_goal"] or (10 if mode == "rep" else None),
                    hold_seconds=lib_row["hold_seconds"] if mode == "hold" else None,
                    clinician_review_status="reviewed",
                )
        if resolved is None:
            resolved = ELBOW_FLEXION_EXTENSION_REP

        session_id = f"trk_{uuid.uuid4().hex[:12]}"
        sm = RepStateMachine(resolved)
        now_ms = int(time.monotonic() * 1000)
        initial_snapshot = TrackingSnapshot(
            status="ready",
            updated_at=now_ms,
            form_status="not_evaluated",
            phase="waiting",
            angle_deg=None,
            rep_count=0,
            rep_goal=resolved.rep_goal,
            hold_elapsed_ms=0,
            hold_goal_ms=resolved.hold_seconds * 1000 if resolved.hold_seconds else None,
            hold_complete=False,
            feedback_code="MOVE_TOWARD_TARGET",
            confidence=None,
            fps=0.0,
            missing_landmarks=[],
            error_code=None,
        )
        self._sessions[session_id] = ActiveTrackingSession(
            session_id=session_id,
            exercise=resolved,
            state_machine=sm,
            started_at=datetime.now(timezone.utc).isoformat(),
            latest_snapshot=initial_snapshot,
        )
        return TrackingSessionStartResponse(
            session_id=session_id,
            exercise=resolved,
            snapshot=initial_snapshot,
        )

    def get_session(self, session_id: str) -> Optional[ActiveTrackingSession]:
        return self._sessions.get(session_id)

    def adapt_target_range(
        self, session_id: str, new_target_angle_deg: float
    ) -> Optional[ExerciseDefinition]:
        """
        Dynamically adapt the exercise target range to the patient's comfortable
        limit without resetting their current rep count or hold progress.
        """
        sess = self._sessions.get(session_id)
        if not sess:
            return None

        clamped = max(0.0, min(180.0, round(float(new_target_angle_deg), 1)))
        low = max(0.0, round(clamped - 10.0, 1))
        high = min(180.0, round(clamped + 10.0, 1))

        updated_angle = sess.exercise.angle.model_copy(
            update={"target_range_deg": [low, high]}
        )
        updated_ex = sess.exercise.model_copy(update={"angle": updated_angle})
        sess.exercise = updated_ex
        sess.state_machine.definition = updated_ex
        return updated_ex

    def pause_session(self, session_id: str) -> Optional[TrackingSnapshot]:
        sess = self._sessions.get(session_id)
        if not sess:
            return None
        sess.is_paused = True
        sess.state_machine.freeze(pause_cycle=True)
        if sess.latest_snapshot:
            sess.latest_snapshot.status = "paused"
            sess.latest_snapshot.updated_at = int(time.monotonic() * 1000)
        return sess.latest_snapshot

    def resume_session(self, session_id: str) -> Optional[TrackingSnapshot]:
        sess = self._sessions.get(session_id)
        if not sess:
            return None
        sess.is_paused = False
        if sess.latest_snapshot:
            sess.latest_snapshot.status = "tracking"
            sess.latest_snapshot.updated_at = int(time.monotonic() * 1000)
        return sess.latest_snapshot

    def process_frame(
        self,
        session_id: str,
        frame_input: TrackingFrameInput,
        raw_bytes: Optional[bytes] = None,
    ) -> Optional[TrackingFrameResponse]:
        sess = self._sessions.get(session_id)
        if not sess:
            return None

        if sess.is_paused and sess.latest_snapshot is not None:
            return TrackingFrameResponse(snapshot=sess.latest_snapshot, landmarks=None, inference_ms=0.0)

        t0 = time.perf_counter()
        landmarks: Optional[List[NormalizedLandmarkSchema]] = frame_input.landmarks
        width = frame_input.width
        height = frame_input.height

        if landmarks is None:
            frame_bgr = None
            if raw_bytes is not None:
                frame_bgr = pose_detector.decode_bytes_image(raw_bytes)
            elif frame_input.image_base64:
                frame_bgr = pose_detector.decode_base64_image(frame_input.image_base64)

            if frame_bgr is not None:
                landmarks, det_w, det_h = pose_detector.detect_from_bgr(frame_bgr)
                width = width or det_w
                height = height or det_h

        sess.frame_count += 1
        elapsed_sec = max((time.monotonic() * 1000.0 - sess.started_mono_ms) / 1000.0, 0.001)
        fps = round(sess.frame_count / elapsed_sec, 1)

        angle_res = calculate_joint_angle(
            landmarks=landmarks,
            angle_config=sess.exercise.angle,
            side=sess.exercise.side,
            min_visibility=sess.exercise.min_landmark_visibility,
            width=width,
            height=height,
        )

        now_for_dt = (
            float(frame_input.timestamp_ms)
            if frame_input.timestamp_ms is not None
            else (time.monotonic() * 1000.0)
        )
        smoothed_vel: Optional[float] = None
        if angle_res.is_reliable and angle_res.angle_deg is not None:
            sess.angle_history.append((now_for_dt, angle_res.angle_deg))
            cutoff_ms = now_for_dt - 700.0
            sess.angle_history = [(t, a) for t, a in sess.angle_history if t >= cutoff_ms]
            anchor = next(
                ((t, a) for t, a in sess.angle_history if (now_for_dt - t) >= 300.0),
                None,
            )
            if anchor is not None:
                dt_win = (now_for_dt - anchor[0]) / 1000.0
                delta_deg = abs(angle_res.angle_deg - anchor[1])
                if dt_win >= 0.30 and delta_deg >= 45.0:
                    smoothed_vel = delta_deg / dt_win

        posture_res = (
            evaluate_strict_posture(
                landmarks=landmarks,
                exercise=sess.exercise,
                angle_deg=angle_res.angle_deg,
                smoothed_vel_deg_per_sec=smoothed_vel,
                width=width,
                height=height,
            )
            if angle_res.is_reliable
            else None
        )

        if posture_res is not None and posture_res.feedback_code:
            if sess.consecutive_posture_fault_code == posture_res.feedback_code:
                sess.consecutive_posture_fault_count += 1
            else:
                sess.consecutive_posture_fault_code = posture_res.feedback_code
                sess.consecutive_posture_fault_count = 1
        else:
            sess.consecutive_posture_fault_code = None
            sess.consecutive_posture_fault_count = 0

        confirmed_posture = (
            posture_res
            if posture_res is not None and sess.consecutive_posture_fault_count >= 3
            else None
        )

        snapshot = sess.state_machine.update(
            angle_deg=angle_res.angle_deg,
            confidence=angle_res.confidence_score,
            is_reliable=angle_res.is_reliable,
            is_person_visible=landmarks is not None and len(landmarks) > 0,
            missing_landmarks=angle_res.missing_landmarks,
            now_ms=frame_input.timestamp_ms,
            fps=fps,
            posture_form_status=confirmed_posture.form_status if confirmed_posture else None,
            posture_feedback_code=confirmed_posture.feedback_code if confirmed_posture else None,
        )
        sess.latest_snapshot = snapshot
        inference_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        return TrackingFrameResponse(
            snapshot=snapshot,
            landmarks=landmarks,
            inference_ms=inference_ms,
        )

    def stop_session(
        self,
        session_id: str,
        stop_reason: str = "user_stopped",
    ) -> Optional[TrackingSessionResult]:
        sess = self._sessions.pop(session_id, None)
        if not sess:
            return None

        ended_at = datetime.now(timezone.utc).isoformat()
        hold_ms, _, hold_complete = sess.state_machine.get_hold_metrics()
        correct_frames, evaluated_frames, accuracy_percent = sess.state_machine.get_accuracy_metrics()
        elapsed_sec = max((time.monotonic() * 1000.0 - sess.started_mono_ms) / 1000.0, 0.001)
        avg_fps = round(sess.frame_count / elapsed_sec, 1) if sess.frame_count > 0 else None

        goal_reached = (
            hold_complete
            if sess.exercise.mode == "hold"
            else (
                sess.exercise.rep_goal is not None
                and sess.state_machine.rep_count >= sess.exercise.rep_goal
            )
        )
        final_reason = "completed" if goal_reached else stop_reason
        if final_reason not in ("completed", "user_stopped", "tracking_error", "camera_lost"):
            final_reason = "user_stopped"

        return TrackingSessionResult(
            exercise_id=sess.exercise.id,
            started_at=sess.started_at,
            ended_at=ended_at,
            rep_count=sess.state_machine.rep_count,
            hold_completed_ms=hold_ms,
            accuracy_percent=accuracy_percent,
            correct_frames=correct_frames,
            evaluated_frames=evaluated_frames,
            average_fps=avg_fps,
            stop_reason=final_reason,  # type: ignore[arg-type]
        )


tracking_service = TrackingService()
