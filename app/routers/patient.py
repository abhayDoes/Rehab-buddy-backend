from __future__ import annotations

from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.auth.firebase import get_current_user
from app.db.database import db_session
from app.schemas import (
    AuthSession,
    DoctorMessageDTO,
    PatientPlan,
    PatientProgressSummary,
    PatientSessionRecord,
)
from app.services import patient_service

router = APIRouter(prefix="/patient", tags=["Patient"])


def _resolve_patient_id(requested_id: Optional[str], user: AuthSession) -> str:
    if requested_id is None:
        return user.user_id
    if user.role == "doctor" or requested_id == user.user_id:
        return requested_id
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Patients may only access their own records.",
    )


@router.get("/plan", response_model=Optional[PatientPlan])
def get_plan(
    patient_id: Optional[str] = Query(default=None, alias="patientId"),
    current_user: AuthSession = Depends(get_current_user),
) -> Optional[PatientPlan]:
    target_id = _resolve_patient_id(patient_id, current_user)
    return patient_service.get_assigned_plan(target_id)


@router.get("/sessions", response_model=List[PatientSessionRecord])
def list_patient_sessions(
    patient_id: Optional[str] = Query(default=None, alias="patientId"),
    current_user: AuthSession = Depends(get_current_user),
) -> List[PatientSessionRecord]:
    target_id = _resolve_patient_id(patient_id, current_user)
    return patient_service.list_sessions(target_id)


@router.post("/sessions", response_model=PatientSessionRecord, status_code=status.HTTP_201_CREATED)
def save_patient_session(
    record: PatientSessionRecord,
    current_user: AuthSession = Depends(get_current_user),
) -> PatientSessionRecord:
    if current_user.role != "doctor" and record.patient_id != current_user.user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cannot save session for another patient.",
        )
    return patient_service.save_session(record)


@router.get("/progress", response_model=PatientProgressSummary)
def get_patient_progress(
    patient_id: Optional[str] = Query(default=None, alias="patientId"),
    current_user: AuthSession = Depends(get_current_user),
) -> PatientProgressSummary:
    target_id = _resolve_patient_id(patient_id, current_user)
    return patient_service.get_progress_summary(target_id)


@router.get("/message", response_model=DoctorMessageDTO)
def get_doctor_message(
    patient_id: Optional[str] = Query(default=None, alias="patientId"),
    current_user: AuthSession = Depends(get_current_user),
) -> DoctorMessageDTO:
    target_id = _resolve_patient_id(patient_id, current_user)
    with db_session() as conn:
        row = conn.execute(
            "SELECT doctor_message FROM patients WHERE patient_id = ?",
            (target_id,),
        ).fetchone()
    return DoctorMessageDTO(
        patient_id=target_id,
        message=row["doctor_message"] if row else None,
    )
