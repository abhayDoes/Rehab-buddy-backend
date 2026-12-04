from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from app.multimedia.angle_calculator import AngleCalculationResult
from app.schemas import FormStatus


@dataclass
class FormEvaluationResult:
    form_status: FormStatus
    feedback_code: Optional[str]
    message: str
    is_within_target_range: bool
    deviation_deg: Optional[float]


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
