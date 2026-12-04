from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from app.schemas import BodySide, ExerciseAngleConfig, FormStatus, NormalizedLandmarkSchema

EPSILON = 1e-6
CLINICAL_VISIBILITY_THRESHOLD = 0.65

POSE_LANDMARKS: Dict[str, int] = {
    "NOSE": 0,
    "LEFT_EYE_INNER": 1,
    "LEFT_EYE": 2,
    "LEFT_EYE_OUTER": 3,
    "RIGHT_EYE_INNER": 4,
    "RIGHT_EYE": 5,
    "RIGHT_EYE_OUTER": 6,
    "LEFT_EAR": 7,
    "RIGHT_EAR": 8,
    "MOUTH_LEFT": 9,
    "MOUTH_RIGHT": 10,
    "LEFT_SHOULDER": 11,
    "RIGHT_SHOULDER": 12,
    "LEFT_ELBOW": 13,
    "RIGHT_ELBOW": 14,
    "LEFT_WRIST": 15,
    "RIGHT_WRIST": 16,
    "LEFT_PINKY": 17,
    "RIGHT_PINKY": 18,
    "LEFT_INDEX": 19,
    "RIGHT_INDEX": 20,
    "LEFT_THUMB": 21,
    "RIGHT_THUMB": 22,
    "LEFT_HIP": 23,
    "RIGHT_HIP": 24,
    "LEFT_KNEE": 25,
    "RIGHT_KNEE": 26,
    "LEFT_ANKLE": 27,
    "RIGHT_ANKLE": 28,
    "LEFT_HEEL": 29,
    "RIGHT_HEEL": 30,
    "LEFT_FOOT_INDEX": 31,
    "RIGHT_FOOT_INDEX": 32,
}

GENERIC_LANDMARK_SIDE_MAP: Dict[str, Tuple[int, int]] = {
    "shoulder": (POSE_LANDMARKS["LEFT_SHOULDER"], POSE_LANDMARKS["RIGHT_SHOULDER"]),
    "elbow": (POSE_LANDMARKS["LEFT_ELBOW"], POSE_LANDMARKS["RIGHT_ELBOW"]),
    "wrist": (POSE_LANDMARKS["LEFT_WRIST"], POSE_LANDMARKS["RIGHT_WRIST"]),
    "hip": (POSE_LANDMARKS["LEFT_HIP"], POSE_LANDMARKS["RIGHT_HIP"]),
    "knee": (POSE_LANDMARKS["LEFT_KNEE"], POSE_LANDMARKS["RIGHT_KNEE"]),
    "ankle": (POSE_LANDMARKS["LEFT_ANKLE"], POSE_LANDMARKS["RIGHT_ANKLE"]),
}


@dataclass
class AngleCalculationResult:
    angle_deg: Optional[float]
    form_status: FormStatus
    is_reliable: bool
    feedback_code: Optional[str]
    confidence_score: Optional[float]
    missing_landmarks: List[str]


def clamp(val: float, min_val: float, max_val: float) -> float:
    if math.isnan(val):
        return min_val
    return min(max(val, min_val), max_val)


def _is_valid_point(p: Optional[NormalizedLandmarkSchema]) -> bool:
    if p is None:
        return False
    return math.isfinite(p.x) and math.isfinite(p.y)


def angle_at_vertex(
    a: Optional[NormalizedLandmarkSchema],
    vertex: Optional[NormalizedLandmarkSchema],
    c: Optional[NormalizedLandmarkSchema],
    width: Optional[int] = None,
    height: Optional[int] = None,
) -> Optional[float]:
    if not _is_valid_point(a) or not _is_valid_point(vertex) or not _is_valid_point(c):
        return None

    scale_x = float(width) if width and width > 0 else 1.0
    scale_y = float(height) if height and height > 0 else 1.0

    ax, ay = a.x * scale_x, a.y * scale_y  # type: ignore[union-attr]
    vx, vy = vertex.x * scale_x, vertex.y * scale_y  # type: ignore[union-attr]
    cx, cy = c.x * scale_x, c.y * scale_y  # type: ignore[union-attr]

    ux, uy = ax - vx, ay - vy
    vx_vec, vy_vec = cx - vx, cy - vy

    nu = math.hypot(ux, uy)
    nv = math.hypot(vx_vec, vy_vec)

    if not math.isfinite(nu) or not math.isfinite(nv) or nu < EPSILON or nv < EPSILON:
        return None

    dot = ux * vx_vec + uy * vy_vec
    cosine = clamp(dot / (nu * nv), -1.0, 1.0)
    angle_degrees = (math.acos(cosine) * 180.0) / math.pi

    if not math.isfinite(angle_degrees):
        return None

    return round(angle_degrees * 10.0) / 10.0


def resolve_landmark_index(name: str, side: BodySide) -> Optional[int]:
    upper = name.strip().upper()
    if upper in POSE_LANDMARKS:
        return POSE_LANDMARKS[upper]
    lower = name.strip().lower()
    if lower in GENERIC_LANDMARK_SIDE_MAP:
        left_idx, right_idx = GENERIC_LANDMARK_SIDE_MAP[lower]
        return left_idx if side == "left" else right_idx
    return None


def calculate_joint_angle(
    landmarks: Optional[List[NormalizedLandmarkSchema]],
    angle_config: ExerciseAngleConfig,
    side: BodySide,
    min_visibility: float = CLINICAL_VISIBILITY_THRESHOLD,
    width: Optional[int] = None,
    height: Optional[int] = None,
) -> AngleCalculationResult:
    if not landmarks:
        return AngleCalculationResult(
            angle_deg=None,
            form_status="insufficient_data",
            is_reliable=False,
            feedback_code="PERSON_NOT_VISIBLE",
            confidence_score=None,
            missing_landmarks=[angle_config.proximal, angle_config.vertex, angle_config.distal],
        )

    names = [angle_config.proximal, angle_config.vertex, angle_config.distal]
    resolved: List[Optional[NormalizedLandmarkSchema]] = []
    missing: List[str] = []
    visibilities: List[float] = []

    for lm_name in names:
        idx = resolve_landmark_index(lm_name, side)
        if idx is None or idx >= len(landmarks):
            resolved.append(None)
            missing.append(lm_name)
            continue
        lm = landmarks[idx]
        vis = lm.visibility if lm.visibility is not None else 1.0
        if vis < min_visibility or not _is_valid_point(lm):
            missing.append(lm_name)
        visibilities.append(vis)
        resolved.append(lm)

    confidence = round(min(visibilities), 3) if visibilities else None

    if missing:
        return AngleCalculationResult(
            angle_deg=None,
            form_status="insufficient_data",
            is_reliable=False,
            feedback_code="POSE_NOT_CLEAR",
            confidence_score=confidence,
            missing_landmarks=missing,
        )

    angle_deg = angle_at_vertex(resolved[0], resolved[1], resolved[2], width=width, height=height)
    if angle_deg is None:
        return AngleCalculationResult(
            angle_deg=None,
            form_status="insufficient_data",
            is_reliable=False,
            feedback_code="POSE_NOT_CLEAR",
            confidence_score=confidence,
            missing_landmarks=[],
        )

    return AngleCalculationResult(
        angle_deg=angle_deg,
        form_status="not_evaluated",
        is_reliable=True,
        feedback_code=None,
        confidence_score=confidence,
        missing_landmarks=[],
    )
