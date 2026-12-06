from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional

from app.multimedia.angle_calculator import AngleCalculationResult, POSE_LANDMARKS, angle_at_vertex
from app.schemas import ExerciseDefinition, FormStatus, NormalizedLandmarkSchema


@dataclass
class FormEvaluationResult:
    form_status: FormStatus
    feedback_code: Optional[str]
    message: str
    is_within_target_range: bool
    deviation_deg: Optional[float]


_AUX_VISIBILITY_THRESHOLD = 0.55


def _visible_lm(
    landmarks: List[NormalizedLandmarkSchema],
    name: str,
) -> Optional[NormalizedLandmarkSchema]:
    idx = POSE_LANDMARKS.get(name)
    if idx is None or idx >= len(landmarks):
        return None
    lm = landmarks[idx]
    vis = lm.visibility if lm.visibility is not None else 1.0
    if vis < _AUX_VISIBILITY_THRESHOLD:
        return None
    if not (math.isfinite(lm.x) and math.isfinite(lm.y)):
        return None
    # Ignore unpopulated synthetic origin landmarks (0, 0) unless visibility was explicitly high
    if abs(lm.x) < 1e-6 and abs(lm.y) < 1e-6:
        return None
    return lm


def evaluate_strict_posture(
    landmarks: Optional[List[NormalizedLandmarkSchema]],
    exercise: ExerciseDefinition,
    angle_deg: Optional[float],
    smoothed_vel_deg_per_sec: Optional[float] = None,
    width: Optional[int] = None,
    height: Optional[int] = None,
) -> Optional[FormEvaluationResult]:
    """
    Evaluate strict biomechanical posture & form quality tailored to the specific
    exercise type, landmarks, and smoothed joint kinematics. Returns None when
    posture is acceptable or auxiliary landmarks are not visible.
    """
    sx = float(width) if width and width > 0 else 1.0
    sy = float(height) if height and height > 0 else 1.0

    ex_text = f"{exercise.id} {exercise.name}".lower()
    vertex = (exercise.angle.vertex or "").upper()
    is_pendulum = "pendulum" in ex_text
    is_rotation = "external rotation" in ex_text or "internal rotation" in ex_text
    is_straight_leg_raise = "straight leg" in ex_text or "leg raise" in ex_text
    is_squat_or_lunge = "squat" in ex_text or "lunge" in ex_text
    is_shoulder = (
        not is_pendulum
        and not is_rotation
        and (
            vertex.endswith("SHOULDER")
            or any(k in ex_text for k in ("shoulder", "abduction", "overhead", "arm raise"))
        )
    )
    is_elbow = not is_rotation and not is_pendulum and (vertex.endswith("ELBOW") or "elbow" in ex_text)
    is_lower_limb = (
        exercise.body_region == "lower_limb"
        or any(k in ex_text for k in ("hip", "knee", "ankle", "leg", "squat", "lunge"))
    )

    # 1. Smoothed speed / jerky movement guard (immune to single-frame jitter)
    if smoothed_vel_deg_per_sec is not None and smoothed_vel_deg_per_sec > 220.0:
        return FormEvaluationResult(
            form_status="needs-adjustment",
            feedback_code="FORM_TOO_FAST",
            message="You are moving too fast. Slow down and control each repetition smoothly.",
            is_within_target_range=False,
            deviation_deg=None,
        )

    # 2. Target range overshoot guard
    if angle_deg is not None:
        s_low, s_high = min(exercise.angle.start_range_deg), max(exercise.angle.start_range_deg)
        t_low, t_high = min(exercise.angle.target_range_deg), max(exercise.angle.target_range_deg)
        tol = exercise.angle.tolerance_deg
        overshoot_margin = 14.0
        # Descending target (e.g. start ~160, target ~60)
        if t_high < s_low and angle_deg < (t_low - tol - overshoot_margin):
            return FormEvaluationResult(
                form_status="needs-adjustment",
                feedback_code="FORM_OVERSHOOT",
                message="You went past the target range. Ease back slightly to protect your joint.",
                is_within_target_range=False,
                deviation_deg=round((t_low - tol) - angle_deg, 1),
            )
        # Ascending target (e.g. start ~20, target ~110)
        if t_low > s_high and angle_deg > (t_high + tol + overshoot_margin):
            return FormEvaluationResult(
                form_status="needs-adjustment",
                feedback_code="FORM_OVERSHOOT",
                message="You went past the target range. Ease back slightly to protect your joint.",
                is_within_target_range=False,
                deviation_deg=round(angle_deg - (t_high + tol), 1),
            )

    if not landmarks:
        return None

    side_prefix = "RIGHT" if exercise.side == "right" else "LEFT"

    # Exercise-specific check A: Pendulum swing -> arm should hang straight, torso lean is expected
    if is_pendulum:
        sh = _visible_lm(landmarks, f"{side_prefix}_SHOULDER")
        el = _visible_lm(landmarks, f"{side_prefix}_ELBOW")
        wr = _visible_lm(landmarks, f"{side_prefix}_WRIST")
        if sh and el and wr:
            elbow_ang = angle_at_vertex(sh, el, wr, width=width, height=height)
            if elbow_ang is not None and elbow_ang < 140.0:
                return FormEvaluationResult(
                    form_status="needs-adjustment",
                    feedback_code="POSTURE_ARM_BENT",
                    message="Keep your arm relaxed and straight as it swings gently.",
                    is_within_target_range=False,
                    deviation_deg=None,
                )
        return None

    # Exercise-specific check B: Straight leg raise -> knee must stay straight
    if is_straight_leg_raise:
        hip = _visible_lm(landmarks, f"{side_prefix}_HIP")
        knee = _visible_lm(landmarks, f"{side_prefix}_KNEE")
        ankle = _visible_lm(landmarks, f"{side_prefix}_ANKLE")
        if hip and knee and ankle:
            knee_ang = angle_at_vertex(hip, knee, ankle, width=width, height=height)
            if knee_ang is not None and knee_ang < 148.0:
                return FormEvaluationResult(
                    form_status="needs-adjustment",
                    feedback_code="POSTURE_KNEE_BENT",
                    message="Your knee is bending. Keep your leg straight as you lift.",
                    is_within_target_range=False,
                    deviation_deg=None,
                )

    l_sh = _visible_lm(landmarks, "LEFT_SHOULDER")
    r_sh = _visible_lm(landmarks, "RIGHT_SHOULDER")
    l_hip = _visible_lm(landmarks, "LEFT_HIP")
    r_hip = _visible_lm(landmarks, "RIGHT_HIP")

    is_upright_torso = False
    if l_sh and r_sh and l_hip and r_hip:
        sh_mid_x = ((l_sh.x + r_sh.x) * 0.5) * sx
        sh_mid_y = ((l_sh.y + r_sh.y) * 0.5) * sy
        hip_mid_x = ((l_hip.x + r_hip.x) * 0.5) * sx
        hip_mid_y = ((l_hip.y + r_hip.y) * 0.5) * sy
        dx = abs(sh_mid_x - hip_mid_x)
        dy = abs(sh_mid_y - hip_mid_y)
        # Only check upright posture when person is not lying horizontally
        is_upright_torso = dy > (0.08 * sy) and dy > dx * 0.6
        if is_upright_torso and not is_squat_or_lunge:
            torso_lean_deg = math.degrees(math.atan2(dx, dy))
            max_lean = 16.0 if is_lower_limb else 14.0
            if torso_lean_deg > max_lean:
                return FormEvaluationResult(
                    form_status="incorrect",
                    feedback_code="POSTURE_TORSO_LEAN",
                    message="Your torso is leaning. Keep your back upright, brace your core, and isolate the joint.",
                    is_within_target_range=False,
                    deviation_deg=round(torso_lean_deg, 1),
                )

    # Exercise-specific check C: Upper-limb shoulder hiking (for shoulder, rotation, elbow)
    if (is_shoulder or is_elbow or is_rotation) and l_sh and r_sh and (is_upright_torso or not (l_hip and r_hip)):
        sh_width = math.hypot((l_sh.x - r_sh.x) * sx, (l_sh.y - r_sh.y) * sy)
        if sh_width > (0.05 * sx):
            sh_tilt_ratio = abs((l_sh.y - r_sh.y) * sy) / sh_width
            if sh_tilt_ratio > 0.22:
                return FormEvaluationResult(
                    form_status="incorrect",
                    feedback_code="POSTURE_SHOULDER_HIKE",
                    message="Your shoulders are uneven. Relax your shoulders down away from your ears and keep them level.",
                    is_within_target_range=False,
                    deviation_deg=None,
                )

    # Exercise-specific check D: Lower-limb pelvic/hip tilt when upright
    if is_lower_limb and l_hip and r_hip and is_upright_torso:
        hip_width = math.hypot((l_hip.x - r_hip.x) * sx, (l_hip.y - r_hip.y) * sy)
        if hip_width > (0.04 * sx):
            hip_tilt_ratio = abs((l_hip.y - r_hip.y) * sy) / hip_width
            if hip_tilt_ratio > 0.20:
                return FormEvaluationResult(
                    form_status="incorrect",
                    feedback_code="POSTURE_HIP_TILT",
                    message="Your hips are tilting unevenly. Keep your pelvis level and steady on both sides.",
                    is_within_target_range=False,
                    deviation_deg=None,
                )

    # Exercise-specific check E: Elbow pinned to ribs for elbow isolation & shoulder external/internal rotation
    if is_elbow or is_rotation:
        sh = _visible_lm(landmarks, f"{side_prefix}_SHOULDER")
        el = _visible_lm(landmarks, f"{side_prefix}_ELBOW")
        if sh and el:
            upper_arm_len = math.hypot((el.x - sh.x) * sx, (el.y - sh.y) * sy)
            if upper_arm_len > (0.04 * sy):
                horiz_drift_ratio = abs((el.x - sh.x) * sx) / upper_arm_len
                drift_limit = 0.50 if is_rotation else 0.55
                if horiz_drift_ratio > drift_limit:
                    return FormEvaluationResult(
                        form_status="needs-adjustment",
                        feedback_code="POSTURE_ELBOW_DRIFT",
                        message="Keep your upper arm tucked close to your ribs; move only at the forearm/elbow without swinging.",
                        is_within_target_range=False,
                        deviation_deg=None,
                    )

    return None


def evaluate_posture_form(
    angle_result: AngleCalculationResult,
    target_angle_deg: float,
    tolerance_deg: float,
) -> FormEvaluationResult:
    if not angle_result.is_reliable or angle_result.angle_deg is None:
        return FormEvaluationResult(
            form_status="insufficient_data",
            feedback_code="INSUFFICIENT_DATA",
            message="Joint position unclear. Please ensure elbow and wrist are in full view of the camera.",
            is_within_target_range=False,
            deviation_deg=None,
        )

    current_angle = angle_result.angle_deg
    lower_bound = target_angle_deg - tolerance_deg
    upper_bound = target_angle_deg + tolerance_deg

    if lower_bound <= current_angle <= upper_bound:
        return FormEvaluationResult(
            form_status="correct",
            feedback_code="FORM_CORRECT",
            message="Great form! Hold this position.",
            is_within_target_range=True,
            deviation_deg=round(abs(current_angle - target_angle_deg), 1),
        )

    deviation = round(abs(current_angle - target_angle_deg), 1)
    return FormEvaluationResult(
        form_status="needs-adjustment",
        feedback_code="ADJUST_TOO_HIGH" if current_angle > target_angle_deg else "ADJUST_TOO_LOW",
        message="Move slightly lower." if current_angle > target_angle_deg else "Lift slightly higher.",
        is_within_target_range=False,
        deviation_deg=deviation,
    )
