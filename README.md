# RehabBuddy FastAPI Backend

This folder contains the **FastAPI** backend for RehabBuddy, centralizing:
1. **Authentication (Firebase + Demo Fallback)** — `app/auth/firebase.py`, `app/routers/auth.py`
2. **Multimedia Pose & Motion Pipeline** — `app/multimedia/` (`pose_detector.py` using MediaPipe + OpenCV, `angle_calculator.py`, `form_evaluator.py`, `rep_state_machine.py`, `tracking_service.py`) with both REST and WebSocket (`/api/v1/tracking/ws/{session_id}`) streaming.
3. **Clinical Business Logic & Persistence** — `app/domain/exercises.py`, `app/services/patient_service.py`, `app/services/doctor_service.py`, `app/db/database.py` (SQLite).

## Setup & Run

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
uvicorn app.main:app --reload --port 8000
```

Interactive API docs will be available at:
- Swagger UI: `http://localhost:8000/docs`
- ReDoc: `http://localhost:8000/redoc`

## Firebase Configuration

1. Create a Firebase project and enable **Email/Password** authentication.
2. Download your Firebase Admin service account JSON and set `FIREBASE_CREDENTIALS_PATH` (or `FIREBASE_CREDENTIALS_JSON`) in `backend/.env`.
3. In `Rehab_Buddy/.env.local`, set:
   - `VITE_API_BASE_URL=http://localhost:8000/api/v1`
   - `VITE_FIREBASE_API_KEY=...`
   - `VITE_FIREBASE_AUTH_DOMAIN=...`
   - `VITE_FIREBASE_PROJECT_ID=...`
   - `VITE_FIREBASE_APP_ID=...`
4. For local development without Firebase credentials, `ALLOW_DEMO_AUTH=true` enables `/api/v1/auth/demo`.

## Run Tests

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -v
```
