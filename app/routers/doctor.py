from __future__ import annotations

from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status

from app.auth.firebase import require_role
from app.schemas import (
    AuthSession,
    CreatePatientInput,
    DoctorMessageDTO,
    DoctorMessageUpdate,
    DoctorPatientSummaryDTO,
    DoctorPlanSaveResult,
    DoctorPlanUpdateDTO,
    PatientPlan,
    PatientSessionRecord,
)
from app.db.database import db_session
from app.services import doctor_service

router = APIRouter(prefix="/doctor", tags=["Doctor"])


@router.get("/patients", response_model=List[DoctorPatientSummaryDTO])
def list_patients(
    current_user: AuthSession = Depends(require_role("doctor")),
) -> List[DoctorPatientSummaryDTO]:
    return doctor_service.list_patients(current_user.user_id)


@router.post("/patients", response_model=DoctorPatientSummaryDTO, status_code=status.HTTP_201_CREATED)
def add_patient(
    payload: CreatePatientInput,
    current_user: AuthSession = Depends(require_role("doctor")),
) -> DoctorPatientSummaryDTO:
    return doctor_service.add_patient(current_user.user_id, payload)


@router.delete("/patients/{patient_id}")
def delete_patient(
    patient_id: str,
    current_user: AuthSession = Depends(require_role("doctor")),
) -> dict:
    deleted = doctor_service.delete_patient(patient_id)
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Patient not found.",
        )
    return {"deleted": True, "patientId": patient_id}


@router.get("/patients/{patient_id}/sessions", response_model=List[PatientSessionRecord])
def get_patient_sessions(
    patient_id: str,
    current_user: AuthSession = Depends(require_role("doctor")),
) -> List[PatientSessionRecord]:
    return doctor_service.get_patient_sessions_for_doctor(patient_id)


@router.get("/patients/{patient_id}/plan", response_model=Optional[PatientPlan])
def get_patient_plan(
    patient_id: str,
    current_user: AuthSession = Depends(require_role("doctor")),
) -> Optional[PatientPlan]:
    return doctor_service.get_patient_plan_for_doctor(patient_id)


@router.put("/patients/{patient_id}/plan", response_model=DoctorPlanSaveResult)
def save_patient_plan(
    patient_id: str,
    update: DoctorPlanUpdateDTO,
    current_user: AuthSession = Depends(require_role("doctor")),
) -> DoctorPlanSaveResult:
    if update.patient_id != patient_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Path patient_id does not match payload patientId.",
        )
    return doctor_service.save_patient_plan(update)


@router.get("/patients/{patient_id}/message", response_model=DoctorMessageDTO)
def get_patient_message(
    patient_id: str,
    current_user: AuthSession = Depends(require_role("doctor")),
) -> DoctorMessageDTO:
    with db_session() as conn:
        row = conn.execute(
            "SELECT patient_id, doctor_message FROM patients WHERE patient_id = ?",
            (patient_id,),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Patient not found.")
    return DoctorMessageDTO(patient_id=patient_id, message=row["doctor_message"])


@router.put("/patients/{patient_id}/message", response_model=DoctorMessageDTO)
def update_patient_message(
    patient_id: str,
    payload: DoctorMessageUpdate,
    current_user: AuthSession = Depends(require_role("doctor")),
) -> DoctorMessageDTO:
    cleaned = payload.message.strip()
    if not cleaned:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Message cannot be empty.")
    with db_session() as conn:
        cur = conn.execute(
            "UPDATE patients SET doctor_message = ? WHERE patient_id = ?",
            (cleaned, patient_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Patient not found.")
    return DoctorMessageDTO(patient_id=patient_id, message=cleaned)
