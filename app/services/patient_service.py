from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import List, Optional

from app.db.database import db_session
from app.domain.exercises import build_default_patient_assignments
from app.schemas import (
    PatientExerciseAssignment,
    PatientPlan,
    PatientProgressSummary,
    PatientSessionRecord,
)


def _row_to_plan(row, conn=None) -> PatientPlan:
    raw_exercises = json.loads(row["assigned_exercises_json"])
    exercises = [PatientExerciseAssignment.model_validate(item) for item in raw_exercises]

    # Enrich assigned exercises with any uploaded video URLs from exercise_library
    if conn is not None:
        lib_rows = conn.execute(
            "SELECT exercise_id, video_url FROM exercise_library WHERE video_url IS NOT NULL"
        ).fetchall()
        video_map = {r["exercise_id"]: r["video_url"] for r in lib_rows}
        for ex in exercises:
            if ex.exercise_id in video_map:
                ex.demo_asset_path = video_map[ex.exercise_id]

    return PatientPlan(
        patient_id=row["patient_id"],
        plan_id=row["plan_id"],
        assigned_at=row["assigned_at"],
        pain_stop_threshold=row["pain_stop_threshold"],
        duration_days=row["duration_days"] if "duration_days" in row.keys() else None,
        assigned_exercises=exercises,
    )


def _row_to_session(row) -> PatientSessionRecord:
    return PatientSessionRecord(
        id=row["id"],
        patient_id=row["patient_id"],
        exercise_id=row["exercise_id"],
        started_at=row["started_at"],
        ended_at=row["ended_at"],
        reps_completed=row["reps_completed"],
        rep_goal=row["rep_goal"],
        hold_completed_ms=row["hold_completed_ms"],
        hold_goal_ms=row["hold_goal_ms"],
        accuracy_percent=row["accuracy_percent"],
        pain_before=row["pain_before"],
        pain_after=row["pain_after"],
        derived_data_consent_granted=bool(row["derived_data_consent_granted"]),
        derived_data_consent_at=row["derived_data_consent_at"],
        stop_reason=row["stop_reason"],
        duration_seconds=row["duration_seconds"],
    )


def get_assigned_plan(patient_id: str, auto_provision_starter: bool = True) -> Optional[PatientPlan]:
    with db_session() as conn:
        row = conn.execute(
            "SELECT * FROM patient_plans WHERE patient_id = ?",
            (patient_id,),
        ).fetchone()
        if row:
            return _row_to_plan(row, conn)

        if not auto_provision_starter:
            return None

        # Provision a default starter plan for newly registered patients
        now = datetime.now(timezone.utc).isoformat()
        assignments = [a.model_dump(by_alias=True) for a in build_default_patient_assignments()]
        plan_id = f"plan-starter-{patient_id[:12]}"
        conn.execute(
            """
            INSERT INTO patient_plans (
                patient_id, plan_id, doctor_id, assigned_at, updated_at, pain_stop_threshold, assigned_exercises_json
            ) VALUES (?, ?, 'demo-doctor-001', ?, ?, 7, ?)
            """,
            (patient_id, plan_id, now, now, json.dumps(assignments)),
        )
        created = conn.execute(
            "SELECT * FROM patient_plans WHERE patient_id = ?",
            (patient_id,),
        ).fetchone()
        return _row_to_plan(created, conn)


def save_session(record: PatientSessionRecord) -> PatientSessionRecord:
    now = datetime.now(timezone.utc).isoformat()
    with db_session() as conn:
        # Ensure patient exists
        pat = conn.execute(
            "SELECT patient_id FROM patients WHERE patient_id = ?",
            (record.patient_id,),
        ).fetchone()
        if not pat:
            conn.execute(
                """
                INSERT INTO patients (patient_id, doctor_id, display_name, email, injury_focus, created_at)
                VALUES (?, 'demo-doctor-001', ?, NULL, 'Elbow Rehabilitation', ?)
                """,
                (record.patient_id, record.patient_id, now),
            )

        conn.execute(
            """
            INSERT OR REPLACE INTO patient_sessions (
                id, patient_id, exercise_id, started_at, ended_at,
                reps_completed, rep_goal, hold_completed_ms, hold_goal_ms,
                accuracy_percent, pain_before, pain_after,
                derived_data_consent_granted, derived_data_consent_at,
                stop_reason, duration_seconds, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record.id,
                record.patient_id,
                record.exercise_id,
                record.started_at,
                record.ended_at,
                record.reps_completed,
                record.rep_goal,
                record.hold_completed_ms,
                record.hold_goal_ms,
                record.accuracy_percent,
                record.pain_before,
                record.pain_after,
                int(record.derived_data_consent_granted),
                record.derived_data_consent_at,
                record.stop_reason,
                record.duration_seconds,
                now,
            ),
        )

        # Evaluate clinical pain safety threshold
        plan_row = conn.execute(
            "SELECT pain_stop_threshold FROM patient_plans WHERE patient_id = ?",
            (record.patient_id,),
        ).fetchone()
        threshold = plan_row["pain_stop_threshold"] if plan_row else 7

        if record.pain_after >= threshold or (record.pain_after - record.pain_before) >= 3:
            reason = (
                f"Pain after ({record.pain_after}/10) reached threshold ({threshold}/10)"
                if record.pain_after >= threshold
                else f"Pain spiked by {record.pain_after - record.pain_before} points"
            )
            conn.execute(
                """
                INSERT INTO pain_alerts (
                    patient_id, session_id, pain_before, pain_after, threshold, reason, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.patient_id,
                    record.id,
                    record.pain_before,
                    record.pain_after,
                    threshold,
                    reason,
                    now,
                ),
            )

    return record


def list_sessions(patient_id: str) -> List[PatientSessionRecord]:
    with db_session() as conn:
        rows = conn.execute(
            "SELECT * FROM patient_sessions WHERE patient_id = ? ORDER BY ended_at DESC",
            (patient_id,),
        ).fetchall()
        return [_row_to_session(r) for r in rows]


def get_progress_summary(patient_id: str) -> PatientProgressSummary:
    sessions = list_sessions(patient_id)
    plan = get_assigned_plan(patient_id, auto_provision_starter=False)

    total_sessions = len(sessions)
    completed_sessions = sum(1 for s in sessions if s.stop_reason == "completed")
    accuracies = [s.accuracy_percent for s in sessions if s.accuracy_percent is not None]
    avg_accuracy = round(sum(accuracies) / len(accuracies), 1) if accuracies else None
    latest_pain = sessions[0].pain_after if sessions else None
    total_reps = sum(s.reps_completed for s in sessions)
    total_hold_ms = sum(s.hold_completed_ms for s in sessions)

    # Adherence: ratio of completed/valid sessions vs assigned exercises (capped at 100%)
    adherence_percent: Optional[float] = None
    if plan and len(plan.assigned_exercises) > 0:
        adherence_percent = round(min(100.0, (total_sessions / len(plan.assigned_exercises)) * 100.0), 1)
    elif total_sessions > 0:
        adherence_percent = round((completed_sessions / total_sessions) * 100.0, 1)

    with db_session() as conn:
        alert_cnt = conn.execute(
            "SELECT COUNT(*) AS cnt FROM pain_alerts WHERE patient_id = ?",
            (patient_id,),
        ).fetchone()["cnt"]

    return PatientProgressSummary(
        patient_id=patient_id,
        total_sessions=total_sessions,
        completed_sessions=completed_sessions,
        adherence_percent=adherence_percent,
        average_accuracy_percent=avg_accuracy,
        latest_pain_rating=latest_pain,
        pain_alert_count=alert_cnt,
        total_reps=total_reps,
        total_hold_ms=total_hold_ms,
    )
