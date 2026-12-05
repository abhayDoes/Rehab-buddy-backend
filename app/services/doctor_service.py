from __future__ import annotations

import json
import secrets
import uuid
from datetime import datetime, timezone
from typing import List, Optional

from app.db.database import db_session
from app.domain.exercises import (
    ELBOW_FLEXION_EXTENSION_REP,
    apply_side_to_exercise,
    build_default_patient_assignments,
    get_exercise_definition,
    infer_body_region,
    infer_exercise_angle_config,
)
from app.schemas import (
    BodySide,
    CreatePatientInput,
    DoctorPatientSummaryDTO,
    DoctorPlanSaveResult,
    DoctorPlanUpdateDTO,
    ExerciseAngleConfig,
    ExerciseDefinition,
    PatientExerciseAssignment,
    PatientExerciseItemInput,
    PatientPlan,
    PatientSessionRecord,
)
from app.services.patient_service import (
    get_assigned_plan,
    get_progress_summary,
    list_sessions,
)


def _generate_unique_4_digit_code(conn) -> str:
    for _ in range(100):
        candidate = f"{secrets.randbelow(9000) + 1000}"
        exists = conn.execute(
            "SELECT 1 FROM patients WHERE access_code = ?",
            (candidate,),
        ).fetchone()
        if not exists:
            return candidate
    raise RuntimeError("Unable to allocate unique 4-digit access code.")


def list_patients(doctor_id: str) -> List[DoctorPatientSummaryDTO]:
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT p.patient_id, p.display_name, p.access_code, pl.plan_id AS assigned_plan_id
            FROM patients p
            LEFT JOIN patient_plans pl ON p.patient_id = pl.patient_id
            WHERE p.doctor_id = ? OR p.doctor_id = 'demo-doctor-001'
            ORDER BY p.created_at ASC
            """,
            (doctor_id,),
        ).fetchall()

    summaries: List[DoctorPatientSummaryDTO] = []
    for row in rows:
        pid = row["patient_id"]
        sessions = list_sessions(pid)
        progress = get_progress_summary(pid)
        summaries.append(
            DoctorPatientSummaryDTO(
                patient_id=pid,
                display_name=row["display_name"],
                assigned_plan_id=row["assigned_plan_id"],
                access_code=row["access_code"],
                last_session_at=sessions[0].ended_at if sessions else None,
                adherence_percent=progress.adherence_percent,
                latest_pain_rating=progress.latest_pain_rating,
                pain_alert_count=progress.pain_alert_count,
            )
        )
    return summaries


def get_patient_sessions_for_doctor(patient_id: str) -> List[PatientSessionRecord]:
    return list_sessions(patient_id)


def get_patient_plan_for_doctor(patient_id: str) -> Optional[PatientPlan]:
    return get_assigned_plan(patient_id, auto_provision_starter=False)


def save_patient_plan(update: DoctorPlanUpdateDTO) -> DoctorPlanSaveResult:
    now = datetime.now(timezone.utc).isoformat()
    assignments = [a.model_dump(by_alias=True) for a in update.plan.assigned_exercises]
    with db_session() as conn:
        # Ensure patient row exists and has a 4-digit access code
        pat = conn.execute(
            "SELECT patient_id, access_code FROM patients WHERE patient_id = ?",
            (update.patient_id,),
        ).fetchone()
        if not pat:
            access_code = _generate_unique_4_digit_code(conn)
            conn.execute(
                """
                INSERT INTO patients (patient_id, doctor_id, display_name, email, injury_focus, access_code, created_at)
                VALUES (?, ?, ?, NULL, 'Elbow Rehabilitation', ?, ?)
                """,
                (update.patient_id, update.doctor_id, update.patient_id, access_code, now),
            )
        else:
            access_code = pat["access_code"]
            if not access_code:
                access_code = _generate_unique_4_digit_code(conn)
                conn.execute(
                    "UPDATE patients SET access_code = ? WHERE patient_id = ?",
                    (access_code, update.patient_id),
                )

        conn.execute(
            """
            INSERT OR REPLACE INTO patient_plans (
                patient_id, plan_id, doctor_id, assigned_at, updated_at, pain_stop_threshold, duration_days, assigned_exercises_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                update.patient_id,
                update.plan.plan_id,
                update.doctor_id,
                update.plan.assigned_at,
                update.updated_at or now,
                update.plan.pain_stop_threshold,
                update.plan.duration_days,
                json.dumps(assignments),
            ),
        )

    return DoctorPlanSaveResult(
        outcome="synced_cloud",
        durable_storage=True,
        warning_code=None,
        access_code=access_code,
    )


def _build_single_assignment(
    conn, exercise_id: str, rep_goal: Optional[int], side: BodySide = "left"
) -> Optional[dict]:
    # Check custom exercise_library first, then built-in catalog
    lib_row = conn.execute(
        "SELECT * FROM exercise_library WHERE exercise_id = ?", (exercise_id,)
    ).fetchone()
    builtin = get_exercise_definition(exercise_id)

    if lib_row:
        mode = lib_row["mode"] if lib_row["mode"] in ("rep", "hold") else "rep"
        bp = str(lib_row["body_part"] or "elbow")
        angle = infer_exercise_angle_config(lib_row["name"], bp, side=side)
        definition = (
            apply_side_to_exercise(builtin, side)
            if builtin
            else ExerciseDefinition(
                id=lib_row["exercise_id"],
                name=lib_row["name"],
                body_region=infer_body_region(lib_row["name"], bp),
                side=side,
                mode=mode,
                angle=angle,
                rep_goal=rep_goal or lib_row["rep_goal"] or 10,
                hold_seconds=lib_row["hold_seconds"] if mode == "hold" else None,
                clinician_review_status="reviewed",
            )
        )
        if rep_goal is not None:
            definition.rep_goal = rep_goal
        assignment = PatientExerciseAssignment(
            exercise_id=definition.id,
            display_name=lib_row["name"],
            short_description=f"{lib_row['body_part']} ({side} side) rehabilitation exercise",
            instruction_key="exercises.elbowFlexion.instructions",
            demo_asset_path=lib_row["video_url"],
            clinician_review_status="reviewed",
            tracking_definition=definition,
        )
        return assignment.model_dump(by_alias=True)

    if builtin:
        cloned = apply_side_to_exercise(builtin, side)
        if rep_goal is not None and cloned.mode == "rep":
            cloned.rep_goal = rep_goal
        assignment = PatientExerciseAssignment(
            exercise_id=cloned.id,
            display_name=f"{cloned.name} ({side.capitalize()})",
            short_description=f"Doctor-prescribed {side}-side rehabilitation exercise.",
            instruction_key="exercises.elbowFlexion.instructions",
            demo_asset_path=None,
            clinician_review_status="reviewed",
            tracking_definition=cloned,
        )
        return assignment.model_dump(by_alias=True)

    return None


def _build_assignment_for_new_patient(
    conn,
    exercise_id: Optional[str],
    rep_goal: Optional[int],
    exercises: Optional[List[PatientExerciseItemInput]] = None,
    default_side: BodySide = "left",
) -> List[dict]:
    if exercises:
        built: List[dict] = []
        for item in exercises:
            item_side = item.side or default_side
            built_item = _build_single_assignment(conn, item.exercise_id, item.rep_goal, side=item_side)
            if built_item is not None:
                built.append(built_item)
        if built:
            return built

    if exercise_id:
        single = _build_single_assignment(conn, exercise_id, rep_goal, side=default_side)
        if single is not None:
            return [single]

    return [a.model_dump(by_alias=True) for a in build_default_patient_assignments()]


def add_patient(doctor_id: str, payload: CreatePatientInput) -> DoctorPatientSummaryDTO:
    now = datetime.now(timezone.utc).isoformat()
    patient_id = f"patient-{uuid.uuid4().hex[:10]}"
    plan_id = f"plan-{uuid.uuid4().hex[:8]}"
    normalized_email = payload.email.strip().lower() if payload.email and payload.email.strip() else None

    with db_session() as conn:
        access_code = _generate_unique_4_digit_code(conn)
        inferred_side: BodySide = (
            payload.side
            if payload.side in ("left", "right")
            else ("right" if payload.injury_focus and "right" in payload.injury_focus.lower() else "left")
        )
        assignments = _build_assignment_for_new_patient(
            conn, payload.exercise_id, payload.rep_goal, payload.exercises, default_side=inferred_side
        )
        conn.execute(
            """
            INSERT INTO patients (patient_id, doctor_id, display_name, age, email, injury_focus, access_code, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                patient_id,
                doctor_id,
                payload.display_name.strip(),
                payload.age,
                normalized_email,
                payload.injury_focus.strip() if payload.injury_focus and payload.injury_focus.strip() else "Elbow Rehabilitation",
                access_code,
                now,
            ),
        )
        conn.execute(
            """
            INSERT INTO patient_plans (
                patient_id, plan_id, doctor_id, assigned_at, updated_at, pain_stop_threshold, duration_days, assigned_exercises_json
            ) VALUES (?, ?, ?, ?, ?, 7, ?, ?)
            """,
            (patient_id, plan_id, doctor_id, now, now, payload.duration_days, json.dumps(assignments)),
        )

    return DoctorPatientSummaryDTO(
        patient_id=patient_id,
        display_name=payload.display_name.strip(),
        assigned_plan_id=plan_id,
        access_code=access_code,
        last_session_at=None,
        adherence_percent=0.0,
        latest_pain_rating=None,
        pain_alert_count=0,
    )


def delete_patient(patient_id: str) -> bool:
    with db_session() as conn:
        existing = conn.execute(
            "SELECT patient_id FROM patients WHERE patient_id = ?",
            (patient_id,),
        ).fetchone()
        if not existing:
            return False
        for table in ("pain_alerts", "patient_sessions", "patient_plans", "patients"):
            conn.execute(f"DELETE FROM {table} WHERE patient_id = ?", (patient_id,))
        conn.execute(
            "DELETE FROM users WHERE user_id = ? AND role = 'patient'",
            (patient_id,),
        )
    return True
