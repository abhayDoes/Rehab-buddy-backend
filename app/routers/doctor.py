from __future__ import annotations

from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, status

from app.auth.firebase import require_role
from app.schemas import (
    AuthSession,
    CreatePatientInput,
    DoctorPatientSummaryDTO,
    DoctorPlanSaveResult,
    DoctorPlanUpdateDTO,
    PatientPlan,
    PatientSessionRecord,
)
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
