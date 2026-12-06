from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.db.database import init_db
from app.main import create_app


@pytest.fixture()
def client(tmp_path: Path):
    db_file = tmp_path / "test_rehab.db"
    os.environ["DATABASE_URL"] = f"sqlite:///{db_file.as_posix()}"
    os.environ["ALLOW_DEMO_AUTH"] = "true"
    get_settings.cache_clear()
    init_db()
    app = create_app()
    with TestClient(app) as tc:
        yield tc
    get_settings.cache_clear()


def _make_landmarks(angle_mode: str = "extended"):
    # 33 landmarks; 11=LEFT_SHOULDER, 13=LEFT_ELBOW, 15=LEFT_WRIST
    lms = [{"x": 0.5, "y": 0.5, "z": 0.0, "visibility": 0.99, "presence": 0.99} for _ in range(33)]
    # Shoulder at (0.5, 0.2), Elbow at (0.5, 0.5)
    lms[11] = {"x": 0.5, "y": 0.2, "z": 0.0, "visibility": 0.99, "presence": 0.99}
    lms[13] = {"x": 0.5, "y": 0.5, "z": 0.0, "visibility": 0.99, "presence": 0.99}
    if angle_mode == "extended":
        # ~180 deg: wrist straight down (0.5, 0.8)
        lms[15] = {"x": 0.5, "y": 0.8, "z": 0.0, "visibility": 0.99, "presence": 0.99}
    elif angle_mode == "flexed":
        # ~60 deg: shoulder vector is (0, -0.3), wrist vector at 60 deg from shoulder -> (0.26, -0.15)
        lms[15] = {"x": 0.76, "y": 0.35, "z": 0.0, "visibility": 0.99, "presence": 0.99}
    return lms


def test_health_and_exercises(client: TestClient):
    res = client.get("/api/v1/health")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"

    ex_res = client.get("/api/v1/exercises")
    assert ex_res.status_code == 200
    exercises = ex_res.json()
    assert len(exercises) == 3
    assert exercises[0]["id"] == "elbow_flexion_extension_rep"


def test_demo_auth_and_role_guards(client: TestClient):
    # Unauthenticated patient endpoint -> 401
    unauth = client.get("/api/v1/patient/plan")
    assert unauth.status_code == 401

    # Patient demo login
    p_login = client.post("/api/v1/auth/demo", json={"role": "patient"})
    assert p_login.status_code == 200
    p_token = p_login.json()["accessToken"]

    # Patient cannot access doctor roster
    forbidden = client.get(
        "/api/v1/doctor/patients",
        headers={"Authorization": f"Bearer {p_token}"},
    )
    assert forbidden.status_code == 403

    # Patient can read plan
    plan_res = client.get(
        "/api/v1/patient/plan",
        headers={"Authorization": f"Bearer {p_token}"},
    )
    assert plan_res.status_code == 200
    assert plan_res.json()["patientId"] == "demo-patient-001"


def test_patient_session_and_pain_alert_logic(client: TestClient):
    p_token = client.post("/api/v1/auth/demo", json={"role": "patient"}).json()["accessToken"]
    d_token = client.post("/api/v1/auth/demo", json={"role": "doctor"}).json()["accessToken"]

    # Save a session with high pain (painAfter=8 >= threshold 7)
    save_res = client.post(
        "/api/v1/patient/sessions",
        headers={"Authorization": f"Bearer {p_token}"},
        json={
            "id": "sess-high-pain-001",
            "patientId": "demo-patient-001",
            "exerciseId": "elbow_flexion_extension_rep",
            "startedAt": "2026-12-01T10:00:00.000Z",
            "endedAt": "2026-12-01T10:05:00.000Z",
            "repsCompleted": 4,
            "repGoal": 10,
            "holdCompletedMs": 0,
            "holdGoalMs": None,
            "accuracyPercent": 82.0,
            "painBefore": 3,
            "painAfter": 8,
            "derivedDataConsentGranted": True,
            "derivedDataConsentAt": "2026-12-01T10:00:00.000Z",
            "stopReason": "pain_threshold",
            "durationSeconds": 300,
        },
    )
    assert save_res.status_code == 201

    # Doctor roster should reflect painAlertCount >= 1
    roster = client.get(
        "/api/v1/doctor/patients",
        headers={"Authorization": f"Bearer {d_token}"},
    ).json()
    p1 = next(p for p in roster if p["patientId"] == "demo-patient-001")
    assert p1["painAlertCount"] >= 1
    assert p1["latestPainRating"] == 8


def test_multimedia_tracking_rep_cycle_and_websocket(client: TestClient):
    start_res = client.post(
        "/api/v1/tracking/sessions",
        json={"exerciseId": "elbow_flexion_extension_rep"},
    )
    assert start_res.status_code == 201
    session_id = start_res.json()["sessionId"]

    extended = _make_landmarks("extended")
    flexed = _make_landmarks("flexed")

    # 1. Start extended at t=1000
    r1 = client.post(
        f"/api/v1/tracking/sessions/{session_id}/frame",
        json={"landmarks": extended, "width": 640, "height": 480, "timestampMs": 1000},
    )
    assert r1.status_code == 200
    assert r1.json()["snapshot"]["angleDeg"] == 180.0

    # 2. Flexed at t=1400 (enters target), then t=1700 (dwell > 200ms -> TARGET_REACHED)
    client.post(
        f"/api/v1/tracking/sessions/{session_id}/frame",
        json={"landmarks": flexed, "width": 640, "height": 480, "timestampMs": 1400},
    )
    r3 = client.post(
        f"/api/v1/tracking/sessions/{session_id}/frame",
        json={"landmarks": flexed, "width": 640, "height": 480, "timestampMs": 1700},
    )
    assert r3.json()["snapshot"]["phase"] == "target"

    # 3. Return to extended at t=2100 -> repCount == 1
    r4 = client.post(
        f"/api/v1/tracking/sessions/{session_id}/frame",
        json={"landmarks": extended, "width": 640, "height": 480, "timestampMs": 2100},
    )
    assert r4.json()["snapshot"]["repCount"] == 1

    # 4. WebSocket streaming test
    with client.websocket_connect(f"/api/v1/tracking/ws/{session_id}") as ws:
        ws.send_json({"landmarks": flexed, "width": 640, "height": 480, "timestampMs": 2500})
        ws_msg = ws.receive_json()
        assert "snapshot" in ws_msg
        assert ws_msg["snapshot"]["repCount"] == 1

    # 5. Stop session
    stop_res = client.post(f"/api/v1/tracking/sessions/{session_id}/stop")
    assert stop_res.status_code == 200
    assert stop_res.json()["repCount"] == 1


def test_ai_voice_coach_endpoints(client: TestClient):
    status_res = client.get("/api/v1/coach/status")
    assert status_res.status_code == 200
    assert "geminiConfigured" in status_res.json()
    assert "gnaniConfigured" in status_res.json()

    intro_res = client.post(
        "/api/v1/coach/intro",
        json={
            "exerciseId": "elbow_flexion_extension_rep",
            "language": "en",
            "withAudio": False,
        },
    )
    assert intro_res.status_code == 200
    assert len(intro_res.json()["text"]) > 10

    fb_res = client.post(
        "/api/v1/coach/feedback",
        json={
            "exerciseId": "elbow_flexion_extension_rep",
            "language": "en",
            "formStatus": "correct",
            "feedbackCode": "TARGET_REACHED",
            "withAudio": False,
        },
    )
    assert fb_res.status_code == 200
    assert "Hold" in fb_res.json()["text"] or "hold" in fb_res.json()["text"].lower()

    safe_pain = client.post(
        "/api/v1/coach/pain-check",
        json={
            "transcript": "My pain is 2 out of 10, feeling okay",
            "painStopThreshold": 7,
            "language": "en",
            "withAudio": False,
        },
    )
    assert safe_pain.status_code == 200
    assert safe_pain.json()["shouldStop"] is False
    assert safe_pain.json()["painRating"] == 2

    high_pain = client.post(
        "/api/v1/coach/pain-check",
        json={
            "transcript": "I feel sharp pain, around 8 out of 10",
            "painStopThreshold": 7,
            "language": "en",
            "withAudio": False,
        },
    )
    assert high_pain.status_code == 200
    assert high_pain.json()["shouldStop"] is True


def test_exercise_video_upload_and_admin_page(client: TestClient):
    admin_res = client.get("/admin/exercises")
    assert admin_res.status_code == 200
    assert "Exercise Video Uploader" in admin_res.text

    upload_res = client.post(
        "/api/v1/exercises/upload",
        data={
            "bodyPart": "shoulder",
            "name": "Shoulder Forward Raise",
            "exerciseId": "201",
            "mode": "rep",
            "repGoal": "12",
        },
        files={"video": ("shoulder.mp4", b"fake-mp4-bytes", "video/mp4")},
    )
    assert upload_res.status_code == 201
    uploaded = upload_res.json()
    assert uploaded["exerciseId"] == "201"
    assert uploaded["bodyPart"] == "shoulder"
    assert uploaded["videoUrl"].startswith("/api/v1/exercises/videos/")

    # Auto-generated 3-digit ID when omitted
    auto_res = client.post(
        "/api/v1/exercises/upload",
        data={"bodyPart": "hip", "name": "Hip Flexion"},
        files={"video": ("hip.mp4", b"fake-hip-bytes", "video/mp4")},
    )
    assert auto_res.status_code == 201
    assert len(auto_res.json()["exerciseId"]) == 3
    assert auto_res.json()["exerciseId"].isdigit()

    lib_res = client.get("/api/v1/exercises/library")
    assert lib_res.status_code == 200
    assert any(item["exerciseId"] == "201" for item in lib_res.json())

    video_res = client.get(uploaded["videoUrl"])
    assert video_res.status_code == 200
    assert video_res.content == b"fake-mp4-bytes"

    del_res = client.delete("/api/v1/exercises/library/201")
    assert del_res.status_code == 200


def test_doctor_creates_patient_with_email_exercise_reps_days(client: TestClient):
    d_token = client.post("/api/v1/auth/demo", json={"role": "doctor"}).json()["accessToken"]

    create_res = client.post(
        "/api/v1/doctor/patients",
        headers={"Authorization": f"Bearer {d_token}"},
        json={
            "displayName": "Karan Patel",
            "email": "karan.patel@example.com",
            "exerciseId": "elbow_flexion_extension_rep",
            "repGoal": 15,
            "durationDays": 21,
        },
    )
    assert create_res.status_code == 201
    created_pid = create_res.json()["patientId"]

    plan_res = client.get(
        f"/api/v1/doctor/patients/{created_pid}/plan",
        headers={"Authorization": f"Bearer {d_token}"},
    )
    assert plan_res.status_code == 200
    plan = plan_res.json()
    assert plan["durationDays"] == 21
    assert len(plan["assignedExercises"]) == 1
    assert plan["assignedExercises"][0]["trackingDefinition"]["repGoal"] == 15


def test_coach_pain_audio_endpoint_fallback(client: TestClient):
    res = client.post(
        "/api/v1/coach/pain-audio",
        data={"exerciseId": "elbow_flexion_extension_rep", "painStopThreshold": "7", "language": "en", "withAudio": "false"},
        files={"audio": ("speech.webm", b"dummy-audio-bytes", "audio/webm")},
    )
    assert res.status_code == 200
    assert "replyText" in res.json()


def test_coach_voice_turn_adapts_target_range_and_counts_rep(client: TestClient):
    start_res = client.post(
        "/api/v1/tracking/sessions",
        json={"exerciseId": "elbow_flexion_extension_rep"},
    )
    assert start_res.status_code == 201
    session_id = start_res.json()["sessionId"]

    # Patient says "I can only do till this, it hurts after this" while at 95 deg
    turn_res = client.post(
        "/api/v1/coach/voice-turn",
        json={
            "transcript": "I can only do till this, it hurts after this",
            "sessionId": session_id,
            "exerciseId": "elbow_flexion_extension_rep",
            "currentAngleDeg": 95.0,
            "language": "en",
            "withAudio": False,
        },
    )
    assert turn_res.status_code == 200
    body = turn_res.json()
    assert body["intent"] == "adapt_range"
    assert body["adjustedTargetDeg"] == 95.0
    assert body["adjustedTargetRange"] == [85.0, 105.0]
    assert body["shouldStop"] is False


def test_doctor_4_digit_code_gives_patient_exact_plan(client: TestClient):
    d_token = client.post("/api/v1/auth/demo", json={"role": "doctor"}).json()["accessToken"]

    create_res = client.post(
        "/api/v1/doctor/patients",
        headers={"Authorization": f"Bearer {d_token}"},
        json={
            "displayName": "Meera Joshi",
            "age": 42,
            "injuryFocus": "Right Elbow Stiffness",
            "email": "meera.joshi@example.com",
            "durationDays": 10,
            "exercises": [
                {"exerciseId": "elbow_flexion_extension_rep", "repGoal": 12},
                {"exerciseId": "elbow_isometric_hold", "repGoal": 8},
            ],
        },
    )
    assert create_res.status_code == 201
    created = create_res.json()
    code = created["accessCode"]
    assert code is not None
    assert len(code) == 4 and code.isdigit()

    # Patient enters 4-digit code to sign in
    login_res = client.post("/api/v1/auth/patient-code", json={"accessCode": code})
    assert login_res.status_code == 200
    login_body = login_res.json()
    assert login_body["session"]["role"] == "patient"
    assert login_body["session"]["displayName"] == "Meera Joshi"
    p_token = login_body["accessToken"]

    # Patient fetches their plan
    plan_res = client.get(
        "/api/v1/patient/plan",
        headers={"Authorization": f"Bearer {p_token}"},
    )
    assert plan_res.status_code == 200
    plan = plan_res.json()
    assert plan["patientId"] == created["patientId"]
    assert plan["durationDays"] == 10
    assert plan["assignedExercises"][0]["trackingDefinition"]["repGoal"] == 12

    # Invalid code returns 404
    bad_res = client.post("/api/v1/auth/patient-code", json={"accessCode": "0000"})
    assert bad_res.status_code == 404


def test_coach_status_reports_gnani(client: TestClient):
    res = client.get("/api/v1/coach/status")
    assert res.status_code == 200
    body = res.json()
    assert "gnaniConfigured" in body
    assert "elevenLabsConfigured" not in body


def test_different_exercises_use_distinct_landmarks_and_count_reps(client: TestClient):
    from app.domain.exercises import infer_exercise_angle_config

    shoulder = infer_exercise_angle_config("shoulder side raise", "shoulder")
    leg = infer_exercise_angle_config("straight leg raise (lying)", "hip")
    knee = infer_exercise_angle_config("knee flexion", "knee")
    elbow = infer_exercise_angle_config("elbow bend and straight", "elbow")

    assert (shoulder.proximal, shoulder.vertex, shoulder.distal) == (
        "LEFT_HIP",
        "LEFT_SHOULDER",
        "LEFT_ELBOW",
    )
    assert (leg.proximal, leg.vertex, leg.distal) == (
        "LEFT_SHOULDER",
        "LEFT_HIP",
        "LEFT_KNEE",
    )
    assert (knee.proximal, knee.vertex, knee.distal) == (
        "LEFT_HIP",
        "LEFT_KNEE",
        "LEFT_ANKLE",
    )
    assert (elbow.proximal, elbow.vertex, elbow.distal) == (
        "LEFT_SHOULDER",
        "LEFT_ELBOW",
        "LEFT_WRIST",
    )

    # Start a shoulder raise tracking session and verify shoulder-specific rep cycle
    start_res = client.post(
        "/api/v1/tracking/sessions",
        json={
            "exercise": {
                "id": "shoulder_side_raise",
                "name": "Shoulder Side Raise",
                "bodyRegion": "upper_limb",
                "side": "left",
                "mode": "rep",
                "angle": {
                    "proximal": shoulder.proximal,
                    "vertex": shoulder.vertex,
                    "distal": shoulder.distal,
                    "startRangeDeg": shoulder.start_range_deg,
                    "targetRangeDeg": shoulder.target_range_deg,
                    "toleranceDeg": shoulder.tolerance_deg,
                },
                "repGoal": 5,
                "holdSeconds": None,
                "minLandmarkVisibility": 0.65,
                "targetEntryDwellMs": 0,
                "maxTrackingGapMs": 1000,
                "clinicianReviewStatus": "reviewed",
            }
        },
    )
    assert start_res.status_code == 201
    sid = start_res.json()["sessionId"]

    def make_shoulder_landmarks(arm_up: bool):
        lms = [{"x": 0.5, "y": 0.5, "z": 0.0, "visibility": 0.99, "presence": 0.99} for _ in range(33)]
        lms[11] = {"x": 0.5, "y": 0.3, "z": 0.0, "visibility": 0.99, "presence": 0.99}  # LEFT_SHOULDER
        lms[23] = {"x": 0.5, "y": 0.7, "z": 0.0, "visibility": 0.99, "presence": 0.99}  # LEFT_HIP
        # Arm down (~0-10 deg) vs raised out (~90 deg)
        lms[13] = (
            {"x": 0.8, "y": 0.3, "z": 0.0, "visibility": 0.99, "presence": 0.99}
            if arm_up
            else {"x": 0.52, "y": 0.65, "z": 0.0, "visibility": 0.99, "presence": 0.99}
        )
        return lms

    r1 = client.post(
        f"/api/v1/tracking/sessions/{sid}/frame",
        json={"landmarks": make_shoulder_landmarks(False), "timestampMs": 1000},
    )
    r2 = client.post(
        f"/api/v1/tracking/sessions/{sid}/frame",
        json={"landmarks": make_shoulder_landmarks(True), "timestampMs": 1400},
    )
    r3 = client.post(
        f"/api/v1/tracking/sessions/{sid}/frame",
        json={"landmarks": make_shoulder_landmarks(False), "timestampMs": 1800},
    )
    assert r1.status_code == 200 and r2.status_code == 200 and r3.status_code == 200
    assert r3.json()["snapshot"]["repCount"] == 1


def test_right_side_targeting_and_resilient_rep_counting(client: TestClient):
    d_token = client.post("/api/v1/auth/demo", json={"role": "doctor"}).json()["accessToken"]

    # Doctor creates patient with right-side shoulder/elbow pain
    create_res = client.post(
        "/api/v1/doctor/patients",
        headers={"Authorization": f"Bearer {d_token}"},
        json={
            "displayName": "Vikram Rao",
            "age": 38,
            "injuryFocus": "Right Elbow Pain",
            "side": "right",
            "durationDays": 14,
            "exercises": [{"exerciseId": "elbow_flexion_extension_rep", "repGoal": 10, "side": "right"}],
        },
    )
    assert create_res.status_code == 201
    code = create_res.json()["accessCode"]

    p_token = client.post("/api/v1/auth/patient-code", json={"accessCode": code}).json()["accessToken"]
    plan = client.get("/api/v1/patient/plan", headers={"Authorization": f"Bearer {p_token}"}).json()
    ex_def = plan["assignedExercises"][0]["trackingDefinition"]
    assert ex_def["side"] == "right"
    assert ex_def["angle"]["proximal"] == "RIGHT_SHOULDER"
    assert ex_def["angle"]["vertex"] == "RIGHT_ELBOW"
    assert ex_def["angle"]["distal"] == "RIGHT_WRIST"

    # Start tracking with right-side definition and verify rep counts even with brief occlusion + 136 deg return
    sid = client.post("/api/v1/tracking/sessions", json={"exercise": ex_def}).json()["sessionId"]

    def make_right_elbow(angle_mode: str):
        lms = [{"x": 0.5, "y": 0.5, "z": 0.0, "visibility": 0.99, "presence": 0.99} for _ in range(33)]
        lms[12] = {"x": 0.5, "y": 0.3, "z": 0.0, "visibility": 0.99, "presence": 0.99}  # RIGHT_SHOULDER
        lms[14] = {"x": 0.5, "y": 0.5, "z": 0.0, "visibility": 0.99, "presence": 0.99}  # RIGHT_ELBOW
        if angle_mode == "start":
            lms[16] = {"x": 0.5, "y": 0.7, "z": 0.0, "visibility": 0.99, "presence": 0.99}  # ~180 deg
        elif angle_mode == "flexed":
            lms[16] = {"x": 0.65, "y": 0.4, "z": 0.0, "visibility": 0.99, "presence": 0.99}  # ~56 deg
        elif angle_mode == "near_start":
            lms[16] = {"x": 0.63, "y": 0.65, "z": 0.0, "visibility": 0.99, "presence": 0.99}  # ~139 deg
        return lms

    client.post(f"/api/v1/tracking/sessions/{sid}/frame", json={"landmarks": make_right_elbow("start"), "timestampMs": 1000})
    client.post(f"/api/v1/tracking/sessions/{sid}/frame", json={"landmarks": make_right_elbow("flexed"), "timestampMs": 1200})
    client.post(f"/api/v1/tracking/sessions/{sid}/frame", json={"landmarks": make_right_elbow("flexed"), "timestampMs": 1350})
    # Brief 4-frame low-confidence occlusion shouldn't discard TARGET_REACHED
    for t in (1400, 1450, 1500, 1550):
        client.post(f"/api/v1/tracking/sessions/{sid}/frame", json={"landmarks": [], "timestampMs": t})
    res_done = client.post(
        f"/api/v1/tracking/sessions/{sid}/frame",
        json={"landmarks": make_right_elbow("near_start"), "timestampMs": 1700},
    )
    assert res_done.status_code == 200
    assert res_done.json()["snapshot"]["repCount"] == 1


def test_doctor_message_connected_to_patient(client: TestClient):
    d_token = client.post("/api/v1/auth/demo", json={"role": "doctor"}).json()["accessToken"]
    create_res = client.post(
        "/api/v1/doctor/patients",
        headers={"Authorization": f"Bearer {d_token}"},
        json={
            "displayName": "Neha Kapoor",
            "age": 31,
            "injuryFocus": "Left Shoulder Pain",
            "side": "left",
            "durationDays": 14,
        },
    )
    assert create_res.status_code == 201
    pid = create_res.json()["patientId"]
    code = create_res.json()["accessCode"]

    put_res = client.put(
        f"/api/v1/doctor/patients/{pid}/message",
        headers={"Authorization": f"Bearer {d_token}"},
        json={"message": "Keep your elbow tucked and do 10 slow reps today."},
    )
    assert put_res.status_code == 200
    assert put_res.json()["message"] == "Keep your elbow tucked and do 10 slow reps today."

    p_token = client.post("/api/v1/auth/patient-code", json={"accessCode": code}).json()["accessToken"]
    get_res = client.get("/api/v1/patient/message", headers={"Authorization": f"Bearer {p_token}"})
    assert get_res.status_code == 200
    assert get_res.json()["patientId"] == pid
    assert get_res.json()["message"] == "Keep your elbow tucked and do 10 slow reps today."


def test_voice_agent_with_audio_pain_rating_and_severe_stop(client: TestClient):
    # 1. Intro with audio enabled must not crash (no NameError)
    intro_res = client.post(
        "/api/v1/coach/intro",
        json={"exerciseId": "elbow_flexion_extension_rep", "language": "en", "withAudio": True},
    )
    assert intro_res.status_code == 200
    assert "text" in intro_res.json()

    # 2. Saying "I am feeling wrong, pain is increasing" asks to rate pain
    ask_res = client.post(
        "/api/v1/coach/voice-turn",
        json={
            "transcript": "I am feeling wrong, my pain is increasing",
            "exerciseId": "elbow_flexion_extension_rep",
            "currentAngleDeg": 100.0,
            "painStopThreshold": 7,
            "language": "en",
            "withAudio": True,
        },
    )
    assert ask_res.status_code == 200
    assert ask_res.json()["shouldStop"] is False
    assert "replyText" in ask_res.json()

    # 3. Severe pain >= threshold suggests talking to doctor and ending exercise
    stop_res = client.post(
        "/api/v1/coach/voice-turn",
        json={
            "transcript": "My pain is 9 out of 10, severe sharp pain",
            "exerciseId": "elbow_flexion_extension_rep",
            "currentAngleDeg": 100.0,
            "painStopThreshold": 7,
            "language": "en",
            "withAudio": True,
        },
    )
    assert stop_res.status_code == 200
    assert stop_res.json()["shouldStop"] is True
    assert stop_res.json()["intent"] == "pain_stop"


def test_leg_exercise_feedback_mentions_leg_not_arm():
    from app.schemas import CoachFeedbackRequest
    from app.services.voice_coach_service import _fallback_feedback

    fb = _fallback_feedback(
        CoachFeedbackRequest(
            exercise_id="straight_leg_raise_lying",
            language="en",
            form_status="insufficient_data",
            feedback_code="POSE_NOT_CLEAR",
        )
    )
    assert "leg" in fb.lower()
    assert "arm" not in fb.lower()


def test_doctor_delete_patient(client: TestClient):
    d_token = client.post("/api/v1/auth/demo", json={"role": "doctor"}).json()["accessToken"]
    create_res = client.post(
        "/api/v1/doctor/patients",
        headers={"Authorization": f"Bearer {d_token}"},
        json={"displayName": "Temp Patient", "durationDays": 7},
    )
    assert create_res.status_code == 201
    pid = create_res.json()["patientId"]

    del_res = client.delete(
        f"/api/v1/doctor/patients/{pid}",
        headers={"Authorization": f"Bearer {d_token}"},
    )
    assert del_res.status_code == 200
    assert del_res.json()["deleted"] is True

    roster = client.get("/api/v1/doctor/patients", headers={"Authorization": f"Bearer {d_token}"}).json()
    assert all(p["patientId"] != pid for p in roster)


def test_strict_posture_evaluation_and_coach_improvement_cue(client: TestClient):
    start_res = client.post("/api/v1/tracking/sessions", json={"exerciseId": "elbow_flexion_rep"})
    assert start_res.status_code == 201
    sid = start_res.json()["sessionId"]

    def make_upright_frame(sh_mid_x: float = 0.5, r_sh_y: float = 0.35):
        lms = [{"x": 0.0, "y": 0.0, "z": 0.0, "visibility": 0.0} for _ in range(33)]
        # Left shoulder, elbow, wrist (active side, ~150 deg)
        lms[11] = {"x": sh_mid_x - 0.1, "y": 0.35, "z": 0.0, "visibility": 0.98}
        lms[12] = {"x": sh_mid_x + 0.1, "y": r_sh_y, "z": 0.0, "visibility": 0.98}
        lms[13] = {"x": sh_mid_x - 0.1, "y": 0.55, "z": 0.0, "visibility": 0.98}
        lms[15] = {"x": sh_mid_x - 0.05, "y": 0.72, "z": 0.0, "visibility": 0.98}
        # Hips centered at x=0.5, y=0.70
        lms[23] = {"x": 0.42, "y": 0.70, "z": 0.0, "visibility": 0.98}
        lms[24] = {"x": 0.58, "y": 0.70, "z": 0.0, "visibility": 0.98}
        return lms

    # 1. Good upright posture
    good_res = client.post(
        f"/api/v1/tracking/sessions/{sid}/frame",
        json={"landmarks": make_upright_frame(sh_mid_x=0.5, r_sh_y=0.35), "timestampMs": 1000},
    )
    assert good_res.status_code == 200
    assert good_res.json()["snapshot"]["formStatus"] == "correct"

    # 2. Torso leaning (> 22 deg) persisted for 3 frames
    for idx in range(3):
        lean_res = client.post(
            f"/api/v1/tracking/sessions/{sid}/frame",
            json={"landmarks": make_upright_frame(sh_mid_x=0.70, r_sh_y=0.35), "timestampMs": 1500 + idx * 100},
        )
    assert lean_res.status_code == 200
    lean_snap = lean_res.json()["snapshot"]
    assert lean_snap["formStatus"] == "incorrect"
    assert lean_snap["feedbackCode"] == "POSTURE_TORSO_LEAN"

    # 3. Shoulder hike (> 0.30 ratio) persisted for 3 frames
    for idx in range(3):
        hike_res = client.post(
            f"/api/v1/tracking/sessions/{sid}/frame",
            json={"landmarks": make_upright_frame(sh_mid_x=0.5, r_sh_y=0.22), "timestampMs": 2000 + idx * 100},
        )
    assert hike_res.status_code == 200
    hike_snap = hike_res.json()["snapshot"]
    assert hike_snap["formStatus"] == "incorrect"
    assert hike_snap["feedbackCode"] == "POSTURE_SHOULDER_HIKE"

    # 4. Coach feedback returns how-to-improve cue
    fb_res = client.post(
        "/api/v1/coach/feedback",
        json={
            "exerciseId": "elbow_flexion_rep",
            "language": "en",
            "formStatus": "incorrect",
            "phase": "outbound",
            "feedbackCode": "POSTURE_TORSO_LEAN",
            "withAudio": False,
        },
    )
    assert fb_res.status_code == 200
    assert len(fb_res.json()["text"]) > 10


def test_slow_movement_jitter_and_exercise_specific_posture(client: TestClient):
    # 1. Slow movement with 12-deg single-frame jitter across 66ms must NOT trigger FORM_TOO_FAST
    sid = client.post("/api/v1/tracking/sessions", json={"exerciseId": "elbow_flexion_rep"}).json()["sessionId"]

    def make_elbow_angle(dx_wrist: float):
        lms = [{"x": 0.0, "y": 0.0, "z": 0.0, "visibility": 0.0} for _ in range(33)]
        lms[11] = {"x": 0.40, "y": 0.35, "z": 0.0, "visibility": 0.98}
        lms[13] = {"x": 0.40, "y": 0.55, "z": 0.0, "visibility": 0.98}
        lms[15] = {"x": 0.40 + dx_wrist, "y": 0.72, "z": 0.0, "visibility": 0.98}
        lms[23] = {"x": 0.42, "y": 0.70, "z": 0.0, "visibility": 0.98}
        lms[24] = {"x": 0.58, "y": 0.70, "z": 0.0, "visibility": 0.98}
        lms[12] = {"x": 0.60, "y": 0.35, "z": 0.0, "visibility": 0.98}
        return lms

    r1 = client.post(f"/api/v1/tracking/sessions/{sid}/frame", json={"landmarks": make_elbow_angle(0.02), "timestampMs": 1000})
    r2 = client.post(f"/api/v1/tracking/sessions/{sid}/frame", json={"landmarks": make_elbow_angle(0.06), "timestampMs": 1066})
    assert r1.status_code == 200 and r2.status_code == 200
    assert r2.json()["snapshot"]["feedbackCode"] != "FORM_TOO_FAST"

    # 2. Pendulum swing allows forward torso lean
    pend_sid = client.post(
        "/api/v1/tracking/sessions",
        json={
            "exercise": {
                "id": "105",
                "name": "pendulum swing",
                "bodyRegion": "upper_limb",
                "side": "left",
                "mode": "rep",
                "angle": {
                    "proximal": "LEFT_HIP",
                    "vertex": "LEFT_SHOULDER",
                    "distal": "LEFT_WRIST",
                    "startRangeDeg": [0, 18],
                    "targetRangeDeg": [22, 55],
                    "toleranceDeg": 10,
                },
                "repGoal": 10,
            }
        },
    ).json()["sessionId"]
    pend_lms = [{"x": 0.0, "y": 0.0, "z": 0.0, "visibility": 0.0} for _ in range(33)]
    pend_lms[11] = {"x": 0.65, "y": 0.35, "z": 0.0, "visibility": 0.98}
    pend_lms[12] = {"x": 0.75, "y": 0.35, "z": 0.0, "visibility": 0.98}
    pend_lms[13] = {"x": 0.65, "y": 0.55, "z": 0.0, "visibility": 0.98}
    pend_lms[15] = {"x": 0.65, "y": 0.75, "z": 0.0, "visibility": 0.98}
    pend_lms[23] = {"x": 0.42, "y": 0.70, "z": 0.0, "visibility": 0.98}
    pend_lms[24] = {"x": 0.58, "y": 0.70, "z": 0.0, "visibility": 0.98}
    pend_res = client.post(f"/api/v1/tracking/sessions/{pend_sid}/frame", json={"landmarks": pend_lms, "timestampMs": 1000})
    assert pend_res.status_code == 200
    assert pend_res.json()["snapshot"]["formStatus"] == "correct"

    # 3. Straight leg raise flags bent knee
    slr_start = client.post(
        "/api/v1/tracking/sessions",
        json={
            "exercise": {
                "id": "106",
                "name": "straight leg raise (lying)",
                "bodyRegion": "lower_limb",
                "side": "left",
                "mode": "rep",
                "angle": {
                    "proximal": "LEFT_SHOULDER",
                    "vertex": "LEFT_HIP",
                    "distal": "LEFT_KNEE",
                    "startRangeDeg": [155, 180],
                    "targetRangeDeg": [95, 135],
                    "toleranceDeg": 12,
                },
                "repGoal": 10,
                "holdSeconds": None,
                "minLandmarkVisibility": 0.65,
                "targetEntryDwellMs": 200,
                "maxTrackingGapMs": 1000,
                "clinicianReviewStatus": "reviewed",
            }
        },
    )
    assert slr_start.status_code == 201, slr_start.text
    slr_sid = slr_start.json()["sessionId"]
    slr_lms = [{"x": 0.0, "y": 0.0, "z": 0.0, "visibility": 0.0} for _ in range(33)]
    slr_lms[11] = {"x": 0.25, "y": 0.70, "z": 0.0, "visibility": 0.98}
    slr_lms[23] = {"x": 0.45, "y": 0.70, "z": 0.0, "visibility": 0.98}
    slr_lms[25] = {"x": 0.60, "y": 0.50, "z": 0.0, "visibility": 0.98}
    slr_lms[27] = {"x": 0.75, "y": 0.70, "z": 0.0, "visibility": 0.98}  # bent knee (~105 deg)
    for idx in range(3):
        slr_res = client.post(
            f"/api/v1/tracking/sessions/{slr_sid}/frame",
            json={"landmarks": slr_lms, "timestampMs": 1000 + idx * 100},
        )
    assert slr_res.status_code == 200
    assert slr_res.json()["snapshot"]["feedbackCode"] == "POSTURE_KNEE_BENT"
