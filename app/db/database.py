import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from app.core.config import get_settings


def _resolve_sqlite_path(database_url: str) -> str:
    if database_url.startswith("sqlite:///"):
        raw = database_url[len("sqlite:///") :]
        if raw == ":memory:":
            return ":memory:"
        path = Path(raw)
        path.parent.mkdir(parents=True, exist_ok=True)
        return str(path)
    return "rehab_buddy.db"


def get_connection(database_url: str | None = None) -> sqlite3.Connection:
    url = database_url or get_settings().database_url
    db_path = _resolve_sqlite_path(url)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


@contextmanager
def db_session(database_url: str | None = None) -> Iterator[sqlite3.Connection]:
    conn = get_connection(database_url)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(database_url: str | None = None) -> None:
    with db_session(database_url) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id TEXT PRIMARY KEY,
                email TEXT NOT NULL,
                display_name TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('patient', 'doctor')),
                is_demo INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS patients (
                patient_id TEXT PRIMARY KEY,
                doctor_id TEXT NOT NULL DEFAULT 'demo-doctor-001',
                display_name TEXT NOT NULL,
                age INTEGER,
                email TEXT,
                injury_focus TEXT,
                access_code TEXT,
                doctor_message TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS patient_plans (
                patient_id TEXT PRIMARY KEY,
                plan_id TEXT NOT NULL,
                doctor_id TEXT NOT NULL,
                assigned_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                pain_stop_threshold INTEGER NOT NULL DEFAULT 7,
                duration_days INTEGER,
                assigned_exercises_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS patient_sessions (
                id TEXT PRIMARY KEY,
                patient_id TEXT NOT NULL,
                exercise_id TEXT NOT NULL,
                started_at TEXT NOT NULL,
                ended_at TEXT NOT NULL,
                reps_completed INTEGER NOT NULL DEFAULT 0,
                rep_goal INTEGER,
                hold_completed_ms INTEGER NOT NULL DEFAULT 0,
                hold_goal_ms INTEGER,
                accuracy_percent REAL,
                pain_before INTEGER NOT NULL,
                pain_after INTEGER NOT NULL,
                derived_data_consent_granted INTEGER NOT NULL DEFAULT 0,
                derived_data_consent_at TEXT,
                stop_reason TEXT NOT NULL,
                duration_seconds INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS pain_alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                patient_id TEXT NOT NULL,
                session_id TEXT NOT NULL,
                pain_before INTEGER NOT NULL,
                pain_after INTEGER NOT NULL,
                threshold INTEGER NOT NULL,
                reason TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS exercise_library (
                exercise_id TEXT PRIMARY KEY,
                body_part TEXT NOT NULL,
                name TEXT NOT NULL,
                mode TEXT NOT NULL DEFAULT 'rep',
                rep_goal INTEGER,
                hold_seconds INTEGER,
                video_filename TEXT,
                video_url TEXT,
                created_at TEXT NOT NULL
            );
            """
        )

        # Safe migration for existing SQLite DBs missing duration_days or access_code
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(patient_plans)").fetchall()}
        if "duration_days" not in cols:
            conn.execute("ALTER TABLE patient_plans ADD COLUMN duration_days INTEGER")

        pat_cols = {r["name"] for r in conn.execute("PRAGMA table_info(patients)").fetchall()}
        if "age" not in pat_cols:
            conn.execute("ALTER TABLE patients ADD COLUMN age INTEGER")
        if "access_code" not in pat_cols:
            conn.execute("ALTER TABLE patients ADD COLUMN access_code TEXT")
        if "doctor_message" not in pat_cols:
            conn.execute("ALTER TABLE patients ADD COLUMN doctor_message TEXT")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_patients_access_code ON patients(access_code) WHERE access_code IS NOT NULL"
        )

        # Auto-seed demo patients & default exercise library when DB is empty
        # (ensures Render / fresh deployments have working demo data & video exercises out of the box)
        existing_patients = conn.execute("SELECT COUNT(*) AS cnt FROM patients").fetchone()["cnt"]
        if existing_patients == 0:
            _seed_demo_data(conn)

        if not os.environ.get("PYTEST_CURRENT_TEST"):
            existing_exercises = conn.execute("SELECT COUNT(*) AS cnt FROM exercise_library").fetchone()["cnt"]
            if existing_exercises == 0:
                _seed_default_exercise_library(conn)


def _seed_default_exercise_library(conn: sqlite3.Connection) -> None:
    now = datetime.now(timezone.utc).isoformat()
    defaults = [
        ("100", "elbow", "elbow bend and straight", "rep", 10, None, "100_64f113.mp4", "/api/v1/exercises/videos/100_64f113.mp4"),
        ("101", "hip", "standing hip flexion", "rep", 10, None, "101_557227.mp4", "/api/v1/exercises/videos/101_557227.mp4"),
        ("102", "shoulder", "shoulder raise", "rep", 10, None, "102_60a5c4.mp4", "/api/v1/exercises/videos/102_60a5c4.mp4"),
        ("103", "shoulder", "shoulder external rotation", "rep", 10, None, "103_baf1fa.mp4", "/api/v1/exercises/videos/103_baf1fa.mp4"),
        ("104", "shoulder", "shoulder side raise", "rep", 10, None, "104_64aff5.mp4", "/api/v1/exercises/videos/104_64aff5.mp4"),
        ("105", "shoulder", "pendulum swing", "rep", 10, None, "105_ef4868.mp4", "/api/v1/exercises/videos/105_ef4868.mp4"),
        ("106", "knee", "straight leg raise (lying)", "rep", 10, None, "106_19cbe3.mp4", "/api/v1/exercises/videos/106_19cbe3.mp4"),
    ]
    for ex_id, body_part, name, mode, rep_goal, hold_sec, fname, url in defaults:
        conn.execute(
            """
            INSERT OR IGNORE INTO exercise_library (
                exercise_id, body_part, name, mode, rep_goal, hold_seconds, video_filename, video_url, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (ex_id, body_part, name, mode, rep_goal, hold_sec, fname, url, now),
        )


def _seed_demo_data(conn: sqlite3.Connection) -> None:
    from app.domain.exercises import build_default_patient_assignments

    now = datetime.now(timezone.utc).isoformat()
    demo_patients = [
        ("demo-patient-001", "demo-doctor-001", "Aarav Sharma (Demo)", "aarav.demo@rehabbuddy.local", "Left Elbow Fracture Rehab", "1001"),
        ("demo-patient-002", "demo-doctor-001", "Priya Nair (Demo)", "priya.demo@rehabbuddy.local", "Post-Cast Elbow Mobility", "1002"),
    ]
    for pid, did, name, email, focus, code in demo_patients:
        conn.execute(
            """
            INSERT INTO patients (patient_id, doctor_id, display_name, email, injury_focus, access_code, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (pid, did, name, email, focus, code, now),
        )

    assignments = [a.model_dump(by_alias=True) for a in build_default_patient_assignments()]
    conn.execute(
        """
        INSERT INTO patient_plans (
            patient_id, plan_id, doctor_id, assigned_at, updated_at, pain_stop_threshold, assigned_exercises_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "demo-patient-001",
            "plan-demo-elbow-001",
            "demo-doctor-001",
            "2026-11-26T08:00:00.000Z",
            "2026-11-26T08:00:00.000Z",
            7,
            json.dumps(assignments),
        ),
    )

    conn.execute(
        """
        INSERT INTO patient_plans (
            patient_id, plan_id, doctor_id, assigned_at, updated_at, pain_stop_threshold, assigned_exercises_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "demo-patient-002",
            "plan-demo-elbow-002",
            "demo-doctor-001",
            "2026-11-27T09:00:00.000Z",
            "2026-11-27T09:00:00.000Z",
            6,
            json.dumps(assignments[:2]),
        ),
    )

    # Seed one sample session for demo-patient-001
    conn.execute(
        """
        INSERT INTO patient_sessions (
            id, patient_id, exercise_id, started_at, ended_at,
            reps_completed, rep_goal, hold_completed_ms, hold_goal_ms,
            accuracy_percent, pain_before, pain_after,
            derived_data_consent_granted, derived_data_consent_at,
            stop_reason, duration_seconds, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "sess-demo-001",
            "demo-patient-001",
            "elbow_flexion_extension_rep",
            "2026-11-28T09:00:00.000Z",
            "2026-11-28T09:06:30.000Z",
            10,
            10,
            0,
            None,
            88.5,
            3,
            3,
            1,
            "2026-11-28T09:00:00.000Z",
            "completed",
            390,
            now,
        ),
    )
