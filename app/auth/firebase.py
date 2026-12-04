from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Optional

import firebase_admin
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from firebase_admin import auth as firebase_auth, credentials

from app.core.config import get_settings
from app.db.database import db_session
from app.schemas import AuthRole, AuthSession

logger = logging.getLogger(__name__)
bearer_scheme = HTTPBearer(auto_error=False)

_firebase_initialized = False
_firebase_available = False


def init_firebase() -> bool:
    """Initialize Firebase Admin SDK if credentials or project ID are configured."""
    global _firebase_initialized, _firebase_available
    if _firebase_initialized:
        return _firebase_available

    _firebase_initialized = True
    settings = get_settings()

    if firebase_admin._apps:
        _firebase_available = True
        return True

    try:
        if settings.firebase_credentials_json:
            cert_dict = json.loads(settings.firebase_credentials_json)
            cred = credentials.Certificate(cert_dict)
            firebase_admin.initialize_app(cred)
            _firebase_available = True
        elif settings.firebase_credentials_path:
            cred = credentials.Certificate(settings.firebase_credentials_path)
            firebase_admin.initialize_app(cred)
            _firebase_available = True
        elif settings.firebase_project_id:
            firebase_admin.initialize_app(options={"projectId": settings.firebase_project_id})
            _firebase_available = True
        else:
            logger.info(
                "Firebase Admin credentials not configured; running with demo auth fallback enabled=%s.",
                settings.allow_demo_auth,
            )
            _firebase_available = False
    except Exception as exc:
        logger.warning("Failed to initialize Firebase Admin SDK: %s", exc)
        _firebase_available = False

    return _firebase_available


def is_firebase_configured() -> bool:
    return init_firebase()


def verify_firebase_id_token(id_token: str) -> dict:
    if not init_firebase():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Firebase authentication is not configured on the server.",
        )
    try:
        return firebase_auth.verify_id_token(id_token)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid Firebase ID token: {exc}",
        ) from exc


def upsert_user_record(
    user_id: str,
    email: str,
    display_name: str,
    role: Optional[AuthRole] = None,
    is_demo: bool = False,
) -> AuthSession:
    now = datetime.now(timezone.utc).isoformat()
    with db_session() as conn:
        existing = conn.execute(
            "SELECT user_id, email, display_name, role, is_demo FROM users WHERE user_id = ?",
            (user_id,),
        ).fetchone()

        resolved_role: AuthRole = role or (existing["role"] if existing else "patient")
        resolved_name = display_name or (existing["display_name"] if existing else email.split("@")[0])

        if existing:
            conn.execute(
                """
                UPDATE users
                SET email = ?, display_name = ?, role = ?, is_demo = ?, updated_at = ?
                WHERE user_id = ?
                """,
                (email, resolved_name, resolved_role, int(is_demo), now, user_id),
            )
        else:
            conn.execute(
                """
                INSERT INTO users (user_id, email, display_name, role, is_demo, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (user_id, email, resolved_name, resolved_role, int(is_demo), now, now),
            )

        # Link doctor-created patient profile by email if one exists under a pre-created ID
        if resolved_role == "patient":
            by_id = conn.execute(
                "SELECT patient_id FROM patients WHERE patient_id = ?", (user_id,)
            ).fetchone()
            if not by_id:
                by_email = conn.execute(
                    "SELECT patient_id FROM patients WHERE LOWER(email) = LOWER(?)",
                    (email,),
                ).fetchone()
                if by_email:
                    old_pid = by_email["patient_id"]
                    conn.execute(
                        "UPDATE patients SET patient_id = ?, display_name = ? WHERE patient_id = ?",
                        (user_id, resolved_name, old_pid),
                    )
                    conn.execute(
                        "UPDATE patient_plans SET patient_id = ? WHERE patient_id = ?",
                        (user_id, old_pid),
                    )
                    conn.execute(
                        "UPDATE patient_sessions SET patient_id = ? WHERE patient_id = ?",
                        (user_id, old_pid),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO patients (patient_id, doctor_id, display_name, email, injury_focus, created_at)
                        VALUES (?, 'demo-doctor-001', ?, ?, 'Elbow Rehabilitation', ?)
                        """,
                        (user_id, resolved_name, email.lower(), now),
                    )

    return AuthSession(
        user_id=user_id,
        display_name=resolved_name,
        email=email,
        role=resolved_role,
        signed_in_at=now,
        is_demo=is_demo,
    )


def _parse_demo_token(token: str) -> Optional[AuthSession]:
    """
    Demo token format: demo:<role>:<user_id>
    Only accepted when ALLOW_DEMO_AUTH=true.
    """
    if not token.startswith("demo:"):
        return None
    parts = token.split(":", 2)
    if len(parts) != 3:
        return None
    _, role_raw, user_id = parts
    if role_raw not in ("patient", "doctor") or not user_id:
        return None
    role: AuthRole = role_raw  # type: ignore[assignment]
    with db_session() as conn:
        existing = conn.execute(
            "SELECT user_id, email, display_name, role, is_demo, updated_at FROM users WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        if existing and existing["role"] == role:
            return AuthSession(
                user_id=existing["user_id"],
                display_name=existing["display_name"],
                email=existing["email"],
                role=existing["role"],
                signed_in_at=existing["updated_at"],
                is_demo=bool(existing["is_demo"]),
            )
    default_name = "Aarav Sharma (Demo)" if role == "patient" else "Dr. Meera Kulkarni (Demo)"
    default_email = f"{role}.demo@rehabbuddy.local"
    return upsert_user_record(
        user_id=user_id,
        email=default_email,
        display_name=default_name,
        role=role,
        is_demo=True,
    )


def get_current_user(
    creds: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
) -> AuthSession:
    if creds is None or not creds.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Authorization Bearer token.",
        )

    token = creds.credentials.strip()
    settings = get_settings()

    if token.startswith("demo:"):
        if not settings.allow_demo_auth:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Demo authentication is disabled.",
            )
        session = _parse_demo_token(token)
        if session is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Malformed demo token.",
            )
        return session

    decoded = verify_firebase_id_token(token)
    uid = decoded["uid"]
    email = decoded.get("email") or f"{uid}@firebase.local"
    display_name = decoded.get("name") or email.split("@")[0]
    claim_role = decoded.get("role")
    role: Optional[AuthRole] = claim_role if claim_role in ("patient", "doctor") else None
    return upsert_user_record(
        user_id=uid,
        email=email,
        display_name=display_name,
        role=role,
        is_demo=False,
    )


def get_optional_user(
    creds: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
) -> Optional[AuthSession]:
    if creds is None or not creds.credentials:
        return None
    return get_current_user(creds)


def require_role(required_role: AuthRole):
    def _checker(user: AuthSession = Depends(get_current_user)) -> AuthSession:
        if user.role != required_role:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Role '{required_role}' is required for this resource.",
            )
        return user

    return _checker
