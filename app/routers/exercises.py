from __future__ import annotations

import mimetypes
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse

from app.db.database import db_session
from app.domain.exercises import (
    ELBOW_FLEXION_EXTENSION_REP,
    get_all_exercise_definitions,
    get_exercise_definition,
)
from app.schemas import ExerciseAngleConfig, ExerciseDefinition

router = APIRouter(prefix="/exercises", tags=["Exercises"])

UPLOAD_DIR = Path(__file__).resolve().parents[2] / "uploads" / "exercise_videos"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


def _next_three_digit_id(conn) -> str:
    rows = conn.execute("SELECT exercise_id FROM exercise_library").fetchall()
    existing = {r["exercise_id"] for r in rows}
    for num in range(100, 1000):
        candidate = f"{num:03d}"
        if candidate not in existing:
            return candidate
    return str(uuid.uuid4().int % 900 + 100)


def _default_angle_for_body_part(body_part: str) -> ExerciseAngleConfig:
    bp = body_part.strip().lower()
    if "shoulder" in bp:
        return ExerciseAngleConfig(
            proximal="LEFT_HIP",
            vertex="LEFT_SHOULDER",
            distal="LEFT_ELBOW",
            start_range_deg=[10.0, 35.0],
            target_range_deg=[75.0, 120.0],
            tolerance_deg=15.0,
        )
    if "hip" in bp:
        return ExerciseAngleConfig(
            proximal="LEFT_SHOULDER",
            vertex="LEFT_HIP",
            distal="LEFT_KNEE",
            start_range_deg=[155.0, 180.0],
            target_range_deg=[80.0, 120.0],
            tolerance_deg=15.0,
        )
    if "knee" in bp:
        return ExerciseAngleConfig(
            proximal="LEFT_HIP",
            vertex="LEFT_KNEE",
            distal="LEFT_ANKLE",
            start_range_deg=[80.0, 105.0],
            target_range_deg=[155.0, 180.0],
            tolerance_deg=15.0,
        )
    return ELBOW_FLEXION_EXTENSION_REP.angle


@router.get("", response_model=List[ExerciseDefinition])
def list_exercises() -> List[ExerciseDefinition]:
    base = list(get_all_exercise_definitions())
    known_ids = {ex.id for ex in base}

    with db_session() as conn:
        rows = conn.execute(
            "SELECT * FROM exercise_library ORDER BY created_at DESC"
        ).fetchall()
        for row in rows:
            eid = row["exercise_id"]
            if eid in known_ids:
                continue
            mode = row["mode"] if row["mode"] in ("rep", "hold") else "rep"
            base.append(
                ExerciseDefinition(
                    id=eid,
                    name=row["name"],
                    body_region="upper_limb",
                    side="left",
                    mode=mode,
                    angle=_default_angle_for_body_part(row["body_part"]),
                    rep_goal=row["rep_goal"] if mode == "rep" else None,
                    hold_seconds=row["hold_seconds"] if mode == "hold" else None,
                    clinician_review_status="demo_unvalidated",
                )
            )
    return base


@router.get("/library")
def list_exercise_library() -> List[dict]:
    with db_session() as conn:
        rows = conn.execute(
            "SELECT * FROM exercise_library ORDER BY created_at DESC"
        ).fetchall()
        return [
            {
                "exerciseId": row["exercise_id"],
                "bodyPart": row["body_part"],
                "name": row["name"],
                "mode": row["mode"],
                "repGoal": row["rep_goal"],
                "holdSeconds": row["hold_seconds"],
                "videoFilename": row["video_filename"],
                "videoUrl": row["video_url"],
                "createdAt": row["created_at"],
            }
            for row in rows
        ]


@router.post("/upload", status_code=status.HTTP_201_CREATED)
async def upload_exercise_video(
    body_part: str = Form(..., alias="bodyPart"),
    name: str = Form(...),
    exercise_id: Optional[str] = Form(default=None, alias="exerciseId"),
    mode: str = Form(default="rep"),
    rep_goal: Optional[int] = Form(default=10, alias="repGoal"),
    hold_seconds: Optional[int] = Form(default=None, alias="holdSeconds"),
    video: UploadFile = File(...),
) -> dict:
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    with db_session() as conn:
        if exercise_id and exercise_id.strip():
            candidate = exercise_id.strip()
            if not re.fullmatch(r"\d{3}", candidate):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Exercise ID must be a 3-digit number (e.g. 101).",
                )
            resolved_id = candidate
        else:
            resolved_id = _next_three_digit_id(conn)

    resolved_mode = mode if mode in ("rep", "hold") else "rep"

    ext = Path(video.filename or "demo.mp4").suffix.lower()
    if ext not in (".mp4", ".webm", ".mov", ".m4v"):
        ext = ".mp4"
    filename = f"{resolved_id}_{uuid.uuid4().hex[:6]}{ext}"
    dest = UPLOAD_DIR / filename

    content = await video.read()
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded video file is empty.",
        )
    dest.write_bytes(content)

    video_url = f"/api/v1/exercises/videos/{filename}"
    now = datetime.now(timezone.utc).isoformat()

    with db_session() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO exercise_library (
                exercise_id, body_part, name, mode, rep_goal, hold_seconds,
                video_filename, video_url, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                resolved_id,
                body_part.strip().lower(),
                name.strip(),
                resolved_mode,
                rep_goal if resolved_mode == "rep" else None,
                hold_seconds if resolved_mode == "hold" else None,
                filename,
                video_url,
                now,
            ),
        )

    return {
        "exerciseId": resolved_id,
        "bodyPart": body_part.strip().lower(),
        "name": name.strip(),
        "mode": resolved_mode,
        "repGoal": rep_goal if resolved_mode == "rep" else None,
        "holdSeconds": hold_seconds if resolved_mode == "hold" else None,
        "videoFilename": filename,
        "videoUrl": video_url,
        "createdAt": now,
    }


@router.get("/videos/{filename}")
def stream_exercise_video(filename: str) -> FileResponse:
    safe_name = Path(filename).name
    target = UPLOAD_DIR / safe_name
    if not target.exists() or not target.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Exercise video not found.",
        )
    media_type, _ = mimetypes.guess_type(str(target))
    return FileResponse(path=str(target), media_type=media_type or "video/mp4")


@router.delete("/library/{exercise_id}")
def delete_exercise_from_library(exercise_id: str) -> dict:
    with db_session() as conn:
        row = conn.execute(
            "SELECT video_filename FROM exercise_library WHERE exercise_id = ?",
            (exercise_id,),
        ).fetchone()
        if not row:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Exercise not found in library.",
            )
        filename = row["video_filename"]
        conn.execute("DELETE FROM exercise_library WHERE exercise_id = ?", (exercise_id,))

    if filename:
        target = UPLOAD_DIR / Path(filename).name
        if target.exists():
            try:
                target.unlink()
            except Exception:
                pass
    return {"deleted": True, "exerciseId": exercise_id}


@router.get("/{exercise_id}", response_model=ExerciseDefinition)
def get_exercise(exercise_id: str) -> ExerciseDefinition:
    definition = get_exercise_definition(exercise_id)
    if definition is not None:
        return definition

    with db_session() as conn:
        row = conn.execute(
            "SELECT * FROM exercise_library WHERE exercise_id = ?",
            (exercise_id,),
        ).fetchone()
        if row:
            mode = row["mode"] if row["mode"] in ("rep", "hold") else "rep"
            return ExerciseDefinition(
                id=row["exercise_id"],
                name=row["name"],
                body_region="upper_limb",
                side="left",
                mode=mode,
                angle=_default_angle_for_body_part(row["body_part"]),
                rep_goal=row["rep_goal"] if mode == "rep" else None,
                hold_seconds=row["hold_seconds"] if mode == "hold" else None,
                clinician_review_status="demo_unvalidated",
            )

    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"Exercise '{exercise_id}' not found.",
    )
