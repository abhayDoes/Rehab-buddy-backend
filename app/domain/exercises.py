from __future__ import annotations

from typing import Dict, List, Literal, Optional
from app.schemas import BodyRegion, BodySide, ExerciseAngleConfig, ExerciseDefinition, PatientExerciseAssignment


ELBOW_FLEXION_EXTENSION_REP = ExerciseDefinition(
    id="elbow_flexion_extension_rep",
    name="Elbow Flexion-Extension (Rep Mode)",
    body_region="upper_limb",
    side="left",
    mode="rep",
    angle=ExerciseAngleConfig(
        proximal="LEFT_SHOULDER",
        vertex="LEFT_ELBOW",
        distal="LEFT_WRIST",
        start_range_deg=[145.0, 180.0],
        target_range_deg=[50.0, 75.0],
        tolerance_deg=10.0,
    ),
    rep_goal=10,
    hold_seconds=None,
    min_landmark_visibility=0.65,
    target_entry_dwell_ms=200,
    max_tracking_gap_ms=1000,
    clinician_review_status="demo_unvalidated",
)

ELBOW_ISOMETRIC_HOLD = ExerciseDefinition(
    id="elbow_isometric_hold",
    name="Elbow Isometric Hold (Hold Mode)",
    body_region="upper_limb",
    side="left",
    mode="hold",
    angle=ExerciseAngleConfig(
        proximal="LEFT_SHOULDER",
        vertex="LEFT_ELBOW",
        distal="LEFT_WRIST",
        start_range_deg=[145.0, 180.0],
        target_range_deg=[50.0, 70.0],
        tolerance_deg=10.0,
    ),
    rep_goal=None,
    hold_seconds=3,
    min_landmark_visibility=0.65,
    target_entry_dwell_ms=150,
    max_tracking_gap_ms=1000,
    clinician_review_status="demo_unvalidated",
)

ELBOW_GENTLE_FLEXION_REP = ExerciseDefinition(
    id="elbow_gentle_flexion_rep",
    name="Elbow Gentle Flexion (Low-ROM Demo)",
    body_region="upper_limb",
    side="left",
    mode="rep",
    angle=ExerciseAngleConfig(
        proximal="LEFT_SHOULDER",
        vertex="LEFT_ELBOW",
        distal="LEFT_WRIST",
        start_range_deg=[145.0, 180.0],
        target_range_deg=[80.0, 105.0],
        tolerance_deg=10.0,
    ),
    rep_goal=8,
    hold_seconds=None,
    min_landmark_visibility=0.65,
    target_entry_dwell_ms=200,
    max_tracking_gap_ms=1000,
    clinician_review_status="demo_unvalidated",
)

DEMO_EXERCISES: Dict[str, ExerciseDefinition] = {
    "elbow_flexion_extension_rep": ELBOW_FLEXION_EXTENSION_REP,
    "elbow_isometric_hold": ELBOW_ISOMETRIC_HOLD,
    "elbow_gentle_flexion_rep": ELBOW_GENTLE_FLEXION_REP,
}


def get_exercise_definition(exercise_id: str) -> Optional[ExerciseDefinition]:
    return DEMO_EXERCISES.get(exercise_id)


def get_all_exercise_definitions() -> List[ExerciseDefinition]:
    return list(DEMO_EXERCISES.values())


def infer_body_region(name: str, body_part: str = "") -> BodyRegion:
    text = f"{name} {body_part}".lower()
    if any(k in text for k in ("leg", "hip", "knee", "ankle", "squat", "calf", "foot", "thigh")):
        return "lower_limb"
    if any(k in text for k in ("back", "spine", "trunk", "torso", "lumbar", "neck")):
        return "spine"
    return "upper_limb"


def infer_exercise_angle_config(
    name: str,
    body_part: str = "",
    side: BodySide = "left",
) -> ExerciseAngleConfig:
    """
    Return the biomechanical joint triplet (proximal, vertex, distal) and
    start/target angle ranges specific to each exercise type and body side.
    """
    text = f"{name} {body_part}".lower()
    resolved_side: BodySide = (
        "right" if side == "right" or "right" in text else "left"
    )
    p = "RIGHT_" if resolved_side == "right" else "LEFT_"

    if "pendulum" in text:
        return ExerciseAngleConfig(
            proximal=f"{p}HIP",
            vertex=f"{p}SHOULDER",
            distal=f"{p}WRIST",
            start_range_deg=[0.0, 18.0],
            target_range_deg=[22.0, 55.0],
            tolerance_deg=10.0,
        )

    if "external rotation" in text or "internal rotation" in text:
        return ExerciseAngleConfig(
            proximal=f"{p}SHOULDER",
            vertex=f"{p}ELBOW",
            distal=f"{p}WRIST",
            start_range_deg=[60.0, 95.0],
            target_range_deg=[115.0, 160.0],
            tolerance_deg=12.0,
        )

    if "shoulder" in text or "abduction" in text or "overhead" in text or "arm raise" in text:
        return ExerciseAngleConfig(
            proximal=f"{p}HIP",
            vertex=f"{p}SHOULDER",
            distal=f"{p}ELBOW",
            start_range_deg=[0.0, 35.0],
            target_range_deg=[75.0, 125.0],
            tolerance_deg=15.0,
        )

    if any(k in text for k in ("straight leg", "hip flexion", "leg raise", "hip")):
        return ExerciseAngleConfig(
            proximal=f"{p}SHOULDER",
            vertex=f"{p}HIP",
            distal=f"{p}KNEE",
            start_range_deg=[155.0, 180.0],
            target_range_deg=[95.0, 135.0],
            tolerance_deg=12.0,
        )

    if any(k in text for k in ("knee", "squat", "lunge", "quad")):
        return ExerciseAngleConfig(
            proximal=f"{p}HIP",
            vertex=f"{p}KNEE",
            distal=f"{p}ANKLE",
            start_range_deg=[155.0, 180.0],
            target_range_deg=[70.0, 115.0],
            tolerance_deg=12.0,
        )

    if any(k in text for k in ("ankle", "calf", "dorsiflexion", "foot")):
        return ExerciseAngleConfig(
            proximal=f"{p}KNEE",
            vertex=f"{p}ANKLE",
            distal=f"{p}FOOT_INDEX",
            start_range_deg=[105.0, 135.0],
            target_range_deg=[70.0, 92.0],
            tolerance_deg=10.0,
        )

    if any(k in text for k in ("wrist", "hand")):
        return ExerciseAngleConfig(
            proximal=f"{p}ELBOW",
            vertex=f"{p}WRIST",
            distal=f"{p}INDEX",
            start_range_deg=[155.0, 180.0],
            target_range_deg=[110.0, 145.0],
            tolerance_deg=12.0,
        )

    if "gentle" in text or "low-rom" in text or "low rom" in text:
        return ExerciseAngleConfig(
            proximal=f"{p}SHOULDER",
            vertex=f"{p}ELBOW",
            distal=f"{p}WRIST",
            start_range_deg=list(ELBOW_GENTLE_FLEXION_REP.angle.start_range_deg),
            target_range_deg=list(ELBOW_GENTLE_FLEXION_REP.angle.target_range_deg),
            tolerance_deg=ELBOW_GENTLE_FLEXION_REP.angle.tolerance_deg,
        )

    return ExerciseAngleConfig(
        proximal=f"{p}SHOULDER",
        vertex=f"{p}ELBOW",
        distal=f"{p}WRIST",
        start_range_deg=list(ELBOW_FLEXION_EXTENSION_REP.angle.start_range_deg),
        target_range_deg=list(ELBOW_FLEXION_EXTENSION_REP.angle.target_range_deg),
        tolerance_deg=ELBOW_FLEXION_EXTENSION_REP.angle.tolerance_deg,
    )


def apply_side_to_exercise(definition: ExerciseDefinition, side: BodySide) -> ExerciseDefinition:
    cloned = definition.model_copy(deep=True)
    if side not in ("left", "right"):
        return cloned
    from_prefix = "RIGHT_" if side == "left" else "LEFT_"
    to_prefix = "RIGHT_" if side == "right" else "LEFT_"
    cloned.side = side
    cloned.angle.proximal = cloned.angle.proximal.replace(from_prefix, to_prefix)
    cloned.angle.vertex = cloned.angle.vertex.replace(from_prefix, to_prefix)
    cloned.angle.distal = cloned.angle.distal.replace(from_prefix, to_prefix)
    return cloned


def build_default_patient_assignments() -> List[PatientExerciseAssignment]:
    return [
        PatientExerciseAssignment(
            exercise_id=ELBOW_FLEXION_EXTENSION_REP.id,
            display_name="Elbow Flexion & Extension",
            short_description="Bend and straighten your elbow smoothly through a comfortable range.",
            instruction_key="exercises.elbowFlexion.instructions",
            demo_asset_path="/demo-exercises/elbow-flexion.mp4",
            clinician_review_status="demo_unvalidated",
            tracking_definition=ELBOW_FLEXION_EXTENSION_REP,
        ),
        PatientExerciseAssignment(
            exercise_id=ELBOW_ISOMETRIC_HOLD.id,
            display_name="Elbow Isometric Hold",
            short_description="Hold your elbow at the target angle steadily for 3 seconds.",
            instruction_key="exercises.elbowHold.instructions",
            demo_asset_path="/demo-exercises/elbow-hold.mp4",
            clinician_review_status="demo_unvalidated",
            tracking_definition=ELBOW_ISOMETRIC_HOLD,
        ),
        PatientExerciseAssignment(
            exercise_id=ELBOW_GENTLE_FLEXION_REP.id,
            display_name="Gentle Elbow Flexion (Low ROM)",
            short_description="Perform a gentle, low-range elbow bend without forcing movement.",
            instruction_key="exercises.elbowGentle.instructions",
            demo_asset_path="/demo-exercises/elbow-gentle.mp4",
            clinician_review_status="demo_unvalidated",
            tracking_definition=ELBOW_GENTLE_FLEXION_REP,
        ),
    ]
