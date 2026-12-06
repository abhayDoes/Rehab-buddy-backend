from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse

from app.auth.firebase import init_firebase, is_firebase_configured
from app.core.config import get_settings
from app.db.database import init_db
from app.multimedia.pose_detector import pose_detector
from app.routers import auth, coach, doctor, exercises, patient, tracking


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    init_firebase()
    pose_detector._ensure_initialized()
    yield
    pose_detector.close()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="1.0.0",
        description="FastAPI backend for RehabBuddy: Firebase Auth, MediaPipe multimedia pose pipeline, and clinical rehab logic.",
        lifespan=lifespan,
    )

    allow_origin_regex = r"^https?://.*$"

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_origin_regex=allow_origin_regex,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    api_prefix = "/api/v1"
    app.include_router(auth.router, prefix=api_prefix)
    app.include_router(exercises.router, prefix=api_prefix)
    app.include_router(patient.router, prefix=api_prefix)
    app.include_router(doctor.router, prefix=api_prefix)
    app.include_router(tracking.router, prefix=api_prefix)
    app.include_router(coach.router, prefix=api_prefix)

    @app.get("/health", tags=["Health"])
    @app.get("/api/v1/health", tags=["Health"])
    def health_check() -> dict:
        return {
            "status": "ok",
            "service": settings.app_name,
            "env": settings.app_env,
            "firebaseConfigured": is_firebase_configured(),
            "poseDetectorReady": pose_detector.is_ready(),
            "poseError": pose_detector.get_init_error(),
        }

    @app.get("/admin/exercises", response_class=HTMLResponse, include_in_schema=False)
    def exercise_admin_page() -> HTMLResponse:
        html_path = Path(__file__).resolve().parent / "static" / "exercise_admin.html"
        return HTMLResponse(content=html_path.read_text(encoding="utf-8"))

    return app


app = create_app()
