from __future__ import annotations

import time
from typing import List, Optional, Tuple

from app.schemas import (
    ExerciseDefinition,
    FormStatus,
    MovementPhase,
    TrackingSnapshot,
    TrackingStatus,
)


def _now_ms() -> float:
    return time.monotonic() * 1000.0


class RepStateMachine:
    """
    Repetition & Isometric Hold Finite State Machine.
    Supports both descending (e.g. 160° -> 60°) and ascending (e.g. 25° -> 160°) ranges,
    boundary hysteresis, target entry dwell, impossible angular-velocity guard,
    max-cycle guard, confidence debounce, and monotonic hold timer.
    """

    HYSTERESIS_DEG = 3.0
    START_RETURN_HYSTERESIS_DEG = 12.0
    DEFAULT_MAX_CYCLE_DURATION_MS = 15000.0
    DEFAULT_MAX_ANGULAR_VELOCITY_DEG_PER_SEC = 1500.0
    LOW_CONFIDENCE_DEBOUNCE_FRAMES = 4

    def __init__(self, definition: ExerciseDefinition) -> None:
        self.definition = definition
        self.state: str = "WAITING_FOR_START"
        self._pre_pause_state: Optional[str] = None
        self.rep_count: int = 0
        self.hold_elapsed_ms: float = 0.0

        self.cycle_start_time: Optional[float] = None
        self.target_entry_time: Optional[float] = None
        self.last_hold_tick_time: Optional[float] = None
        self.last_valid_tracking_time: float = _now_ms()
        self.last_explicit_now: Optional[float] = None
        self.last_valid_angle_deg: Optional[float] = None
        self.last_valid_angle_time: Optional[float] = None
        self.consecutive_low_confidence_frames: int = 0

        self.correct_frames: int = 0
        self.evaluated_frames: int = 0

    def reset(self) -> None:
        self.state = "WAITING_FOR_START"
        self._pre_pause_state = None
        self.rep_count = 0
        self.hold_elapsed_ms = 0.0
        self.cycle_start_time = None
        self.target_entry_time = None
        self.last_hold_tick_time = None
        self.last_valid_tracking_time = _now_ms()
        self.last_explicit_now = None
        self.last_valid_angle_deg = None
        self.last_valid_angle_time = None
        self.consecutive_low_confidence_frames = 0
        self.correct_frames = 0
        self.evaluated_frames = 0

    def freeze(self, pause_cycle: bool = True) -> None:
        self.last_hold_tick_time = None
        self.target_entry_time = None
        if pause_cycle and self.state not in ("STOPPED", "REP_COMPLETED", "PAUSED_LOW_CONFIDENCE"):
            self._pre_pause_state = self.state
            self.state = "PAUSED_LOW_CONFIDENCE"

    def get_hold_metrics(self) -> Tuple[int, Optional[int], bool]:
        is_hold_mode = self.definition.mode == "hold"
        hold_goal_ms = (
            self.definition.hold_seconds * 1000
            if is_hold_mode and self.definition.hold_seconds
            else None
        )
        hold_complete = hold_goal_ms is not None and self.hold_elapsed_ms >= hold_goal_ms
        return round(self.hold_elapsed_ms), hold_goal_ms, hold_complete

    def get_accuracy_metrics(self) -> Tuple[int, int, Optional[float]]:
        accuracy_percent = (
            round((self.correct_frames / self.evaluated_frames) * 1000.0) / 10.0
            if self.evaluated_frames > 0
            else None
        )
        return self.correct_frames, self.evaluated_frames, accuracy_percent

    def _is_in_range(self, angle: float, range_pair: List[float], hysteresis: float = 0.0) -> bool:
        low, high = min(range_pair[0], range_pair[1]), max(range_pair[0], range_pair[1])
        return (low - hysteresis) <= angle <= (high + hysteresis)

    def _is_in_target_zone(self, angle: float, hysteresis: float = 0.0) -> bool:
        tol = self.definition.angle.tolerance_deg
        t_low, t_high = self.definition.angle.target_range_deg
        low = min(t_low, t_high) - tol - hysteresis
        high = max(t_low, t_high) + tol + hysteresis
        return low <= angle <= high

    def _is_goal_reached(self) -> bool:
        if self.definition.mode == "hold":
            _, _, hold_complete = self.get_hold_metrics()
            return hold_complete
        return self.definition.rep_goal is not None and self.rep_count >= self.definition.rep_goal

    def _map_phase(self) -> MovementPhase:
        mapping: dict[str, MovementPhase] = {
            "WAITING_FOR_START": "waiting",
            "MOVING_TO_TARGET": "outbound",
            "TARGET_REACHED": "holding" if self.definition.mode == "hold" else "target",
            "RETURNING": "returning",
            "REP_COMPLETED": "complete",
            "PAUSED_LOW_CONFIDENCE": "waiting",
            "STOPPED": "complete" if self._is_goal_reached() else "waiting",
        }
        return mapping.get(self.state, "waiting")

    def update(
        self,
        angle_deg: Optional[float],
        confidence: Optional[float],
        is_reliable: bool,
        is_person_visible: bool = True,
        missing_landmarks: Optional[List[str]] = None,
        now_ms: Optional[float] = None,
        fps: Optional[float] = None,
        posture_form_status: Optional[FormStatus] = None,
        posture_feedback_code: Optional[str] = None,
    ) -> TrackingSnapshot:
        now = now_ms if now_ms is not None else _now_ms()
        missing = missing_landmarks or []

        # Stale timestamp guard
        if self.last_explicit_now is not None and now < self.last_explicit_now:
            now = self.last_explicit_now
        self.last_explicit_now = now

        # Check person visibility / tracking loss
        if not is_person_visible:
            self.consecutive_low_confidence_frames += 1
            self.freeze(pause_cycle=(now - self.last_valid_tracking_time > self.definition.max_tracking_gap_ms))
            return self._build_snapshot(
                status="no_person",
                form_status="insufficient_data",
                angle_deg=None,
                feedback_code="PERSON_NOT_VISIBLE",
                confidence=confidence,
                fps=fps,
                missing_landmarks=missing,
                now_ms=now,
            )

        # Confidence / reliability gating
        if not is_reliable or angle_deg is None:
            self.consecutive_low_confidence_frames += 1
            if self.consecutive_low_confidence_frames >= self.LOW_CONFIDENCE_DEBOUNCE_FRAMES:
                self.freeze(pause_cycle=True)
            else:
                self.last_hold_tick_time = None
            return self._build_snapshot(
                status="low_confidence",
                form_status="insufficient_data",
                angle_deg=None,
                feedback_code="POSE_NOT_CLEAR",
                confidence=confidence,
                fps=fps,
                missing_landmarks=missing,
                now_ms=now,
            )

        # Impossible angular velocity guard
        max_vel = (
            self.definition.max_angular_velocity_deg_per_sec
            or self.DEFAULT_MAX_ANGULAR_VELOCITY_DEG_PER_SEC
        )
        if self.last_valid_angle_deg is not None and self.last_valid_angle_time is not None:
            dt_sec = max((now - self.last_valid_angle_time) / 1000.0, 0.001)
            vel = abs(angle_deg - self.last_valid_angle_deg) / dt_sec
            if dt_sec > 0.005 and vel > max_vel:
                self.last_hold_tick_time = None
                return self._build_snapshot(
                    status="low_confidence",
                    form_status="insufficient_data",
                    angle_deg=self.last_valid_angle_deg,
                    feedback_code="POSE_NOT_CLEAR",
                    confidence=confidence,
                    fps=fps,
                    missing_landmarks=missing,
                    now_ms=now,
                )

        # Valid reliable frame
        self.consecutive_low_confidence_frames = 0
        self.last_valid_tracking_time = now
        self.last_valid_angle_deg = angle_deg
        self.last_valid_angle_time = now

        if self.state == "PAUSED_LOW_CONFIDENCE":
            self.state = self._pre_pause_state or "WAITING_FOR_START"
            self._pre_pause_state = None

        if self._is_goal_reached():
            self.state = "REP_COMPLETED"
            return self._build_snapshot(
                status="completed",
                form_status="correct",
                angle_deg=angle_deg,
                feedback_code="EXERCISE_COMPLETE",
                confidence=confidence,
                fps=fps,
                missing_landmarks=[],
                now_ms=now,
            )

        in_start = self._is_in_range(
            angle_deg,
            self.definition.angle.start_range_deg,
            hysteresis=(
                self.START_RETURN_HYSTERESIS_DEG
                if self.state in ("TARGET_REACHED", "RETURNING")
                else 0.0
            ),
        )
        in_target = self._is_in_target_zone(
            angle_deg,
            hysteresis=self.HYSTERESIS_DEG if self.state == "TARGET_REACHED" else 0.0,
        )

        self.evaluated_frames += 1
        prev_correct_frames = self.correct_frames
        form_status: FormStatus = "correct"
        feedback_code = "MOVE_TOWARD_TARGET"

        # Max cycle duration guard
        max_cycle = self.definition.max_cycle_duration_ms or self.DEFAULT_MAX_CYCLE_DURATION_MS
        if (
            self.definition.mode == "rep"
            and self.cycle_start_time is not None
            and (now - self.cycle_start_time) > max_cycle
            and self.state in ("MOVING_TO_TARGET", "TARGET_REACHED", "RETURNING")
        ):
            self.state = "WAITING_FOR_START"
            self.cycle_start_time = None
            self.target_entry_time = None

        if self.definition.mode == "hold":
            if in_target:
                if self.target_entry_time is None:
                    self.target_entry_time = now
                if (now - self.target_entry_time) >= self.definition.target_entry_dwell_ms:
                    self.state = "TARGET_REACHED"
                    if self.last_hold_tick_time is not None:
                        self.hold_elapsed_ms += max(0.0, now - self.last_hold_tick_time)
                    self.last_hold_tick_time = now
                    hold_goal_ms = (self.definition.hold_seconds or 0) * 1000
                    if hold_goal_ms > 0 and self.hold_elapsed_ms >= hold_goal_ms:
                        self.hold_elapsed_ms = float(hold_goal_ms)
                        self.state = "REP_COMPLETED"
                        feedback_code = "EXERCISE_COMPLETE"
                    else:
                        feedback_code = "TARGET_REACHED"
                else:
                    self.state = "MOVING_TO_TARGET"
                    feedback_code = "MOVE_TOWARD_TARGET"
                self.correct_frames += 1
            else:
                self.target_entry_time = None
                self.last_hold_tick_time = None
                self.state = "WAITING_FOR_START" if in_start else "MOVING_TO_TARGET"
                feedback_code = "MOVE_TOWARD_TARGET"
                form_status = "correct" if in_start else "incorrect"
        else:
            # Repetition Mode State Machine
            if self.state in ("WAITING_FOR_START", "REP_COMPLETED"):
                if in_start:
                    self.state = "WAITING_FOR_START"
                    self.cycle_start_time = now
                    feedback_code = "MOVE_TOWARD_TARGET"
                elif in_target:
                    if self.target_entry_time is None:
                        self.target_entry_time = now
                    if (now - self.target_entry_time) >= min(self.definition.target_entry_dwell_ms, 100):
                        self.state = "TARGET_REACHED"
                        self.cycle_start_time = self.cycle_start_time or now
                        feedback_code = "TARGET_REACHED"
                else:
                    self.state = "MOVING_TO_TARGET"
                    self.cycle_start_time = self.cycle_start_time or now
                    feedback_code = "MOVE_TOWARD_TARGET"
                self.correct_frames += 1

            elif self.state == "MOVING_TO_TARGET":
                if in_target:
                    if self.target_entry_time is None:
                        self.target_entry_time = now
                    if (now - self.target_entry_time) >= min(self.definition.target_entry_dwell_ms, 100):
                        self.state = "TARGET_REACHED"
                        feedback_code = "TARGET_REACHED"
                    else:
                        feedback_code = "MOVE_TOWARD_TARGET"
                else:
                    self.target_entry_time = None
                    if in_start:
                        self.state = "WAITING_FOR_START"
                        self.cycle_start_time = now
                    feedback_code = "MOVE_TOWARD_TARGET"
                self.correct_frames += 1

            elif self.state == "TARGET_REACHED":
                if in_target:
                    feedback_code = "RETURN_TO_START"
                elif in_start:
                    self.rep_count += 1
                    self.state = "REP_COMPLETED" if self._is_goal_reached() else "WAITING_FOR_START"
                    self.cycle_start_time = now
                    self.target_entry_time = None
                    feedback_code = "EXERCISE_COMPLETE" if self._is_goal_reached() else "MOVE_TOWARD_TARGET"
                else:
                    self.state = "RETURNING"
                    self.target_entry_time = None
                    feedback_code = "RETURN_TO_START"
                self.correct_frames += 1

            elif self.state == "RETURNING":
                if in_start:
                    self.rep_count += 1
                    self.state = "REP_COMPLETED" if self._is_goal_reached() else "WAITING_FOR_START"
                    self.cycle_start_time = now
                    self.target_entry_time = None
                    feedback_code = "EXERCISE_COMPLETE" if self._is_goal_reached() else "MOVE_TOWARD_TARGET"
                elif in_target:
                    self.state = "TARGET_REACHED"
                    feedback_code = "RETURN_TO_START"
                else:
                    feedback_code = "RETURN_TO_START"
                self.correct_frames += 1

        if (
            not self._is_goal_reached()
            and posture_form_status in ("incorrect", "needs-adjustment")
            and posture_feedback_code
        ):
            form_status = posture_form_status
            feedback_code = posture_feedback_code
            if self.correct_frames > prev_correct_frames:
                self.correct_frames = prev_correct_frames

        status: TrackingStatus = "completed" if self._is_goal_reached() else "tracking"
        return self._build_snapshot(
            status=status,
            form_status=form_status,
            angle_deg=angle_deg,
            feedback_code=feedback_code,
            confidence=confidence,
            fps=fps,
            missing_landmarks=[],
            now_ms=now,
        )

    def _build_snapshot(
        self,
        status: TrackingStatus,
        form_status: FormStatus,
        angle_deg: Optional[float],
        feedback_code: Optional[str],
        confidence: Optional[float],
        fps: Optional[float],
        missing_landmarks: List[str],
        now_ms: float,
    ) -> TrackingSnapshot:
        hold_elapsed_ms, hold_goal_ms, hold_complete = self.get_hold_metrics()
        return TrackingSnapshot(
            status=status,
            updated_at=int(now_ms),
            form_status=form_status,
            phase=self._map_phase(),
            angle_deg=angle_deg,
            rep_count=self.rep_count,
            rep_goal=self.definition.rep_goal,
            hold_elapsed_ms=hold_elapsed_ms,
            hold_goal_ms=hold_goal_ms,
            hold_complete=hold_complete,
            feedback_code=feedback_code,
            confidence=confidence,
            fps=fps,
            missing_landmarks=missing_landmarks,
            error_code=None,
        )
