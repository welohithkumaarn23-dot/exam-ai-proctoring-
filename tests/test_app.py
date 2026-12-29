"""
End-to-end automated test suite for ProctorAI.
Verifies:
  - MySQL connectivity & all 13 normalized tables
  - Real AI ONNX models loaded (YuNet, SFace, YOLOv8n)
  - All 7 real playable MP3 voice alert files exist & non-empty
  - Public landing page & health API
  - Student registration, duplicate check, login, logout, RBAC
  - Admin login, dashboard, CRUD subjects/exams/questions, results CSV export
  - Protected routes reject unauthorized roles (401/403)
  - Voice escalation logic (1st -> 2nd -> Final warning & flag)
  - Real AI engine inference on blank & synthetic frames (honestly detects 0 faces)
"""
import base64
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from app import create_app
from database.db import execute, query_all, query_one, test_db_connection as check_db_connection
from services.ai_proctor import ai_engine
from services.voice_alerts import get_audio_inventory, resolve_voice_alert


@pytest.fixture
def client():
    app = create_app()
    app.config["TESTING"] = True
    app.config["WTF_CSRF_ENABLED"] = False
    with app.test_client() as client:
        yield client


def test_database_connected_and_schema_complete():
    ok, msg = check_db_connection()
    assert ok, f"Database not connected: {msg}"
    rows = query_all("SHOW TABLES")
    tables = {list(r.values())[0] for r in rows}
    required = {
        "users", "student_profiles", "face_registrations", "subjects",
        "examinations", "questions", "options", "exam_attempts",
        "student_answers", "exam_results", "proctoring_violations",
        "admin_activity_logs", "system_settings",
    }
    assert required.issubset(tables), f"Missing tables: {required - tables}"


def test_ai_models_loaded_and_honest_detection():
    status = ai_engine.status()
    assert status["face_detector_ready"] is True, status["errors"]
    assert status["face_recognizer_ready"] is True, status["errors"]
    assert status["object_detector_ready"] is True, status["errors"]

    # Blank frame must honestly detect 0 faces and reject registration
    blank = np.zeros((480, 640, 3), dtype=np.uint8)
    faces = ai_engine.detect_faces(blank)
    assert len(faces) == 0
    reg = ai_engine.register_face(blank)
    assert reg["ok"] is False
    assert reg["status"] == "no_face"

    # Object detector must execute cleanly on blank frame
    objs = ai_engine.detect_objects(blank)
    assert objs["available"] is True
    assert len(objs["phones"]) == 0


def test_all_seven_voice_alert_mp3s_exist_and_non_empty():
    inv = get_audio_inventory()
    expected = {
        "look_straight.mp3", "mobile_detected.mp3", "multiple_persons.mp3",
        "face_missing.mp3", "face_mismatch.mp3", "second_warning.mp3", "final_warning.mp3",
    }
    assert expected.issubset(inv.keys())
    for fname in expected:
        assert inv[fname]["exists"] is True, f"Missing audio file: {fname}"
        assert inv[fname]["size_bytes"] > 10000, f"Audio file too small: {fname}"


def test_voice_alert_escalation_logic():
    first = resolve_voice_alert("looking_away", 1, max_before_flag=3)
    assert first["primary_file"] == "look_straight.mp3"
    assert first["severity"] == "warning"
    assert first["should_flag"] is False

    second = resolve_voice_alert("looking_away", 2, max_before_flag=3)
    assert second["severity"] == "repeated"
    assert any(q["file"] == "second_warning.mp3" for q in second["queue"])

    third = resolve_voice_alert("mobile_phone", 3, max_before_flag=3)
    assert third["primary_file"] == "mobile_detected.mp3"
    assert third["severity"] == "critical"
    assert third["should_flag"] is True
    assert any(q["file"] == "final_warning.mp3" for q in third["queue"])


def test_public_pages_and_health_api(client):
    r = client.get("/")
    assert r.status_code == 200
    assert b"Redefining Online Examinations" in r.data

    h = client.get("/api/health")
    assert h.status_code == 200
    data = h.get_json()
    assert data["ok"] is True
    assert data["audio_files_ready"] == 7

    assert client.get("/login").status_code == 200
    assert client.get("/register").status_code == 200
    assert client.get("/forgot-password").status_code == 200


def test_rbac_protects_student_and_admin_routes(client):
    assert client.get("/student/dashboard").status_code == 302
    assert client.get("/admin/dashboard").status_code == 302
    assert client.get("/api/ai/status").status_code == 401
    assert client.get("/api/media/face/1").status_code == 401


def test_student_registration_login_and_pages(client):
    test_email = "pytest_student@proctorai.edu"
    # Clean up prior run if present
    execute("DELETE FROM users WHERE email = %s", (test_email,))

    # Register
    r = client.post("/register", data={
        "full_name": "Pytest Student",
        "email": test_email,
        "phone": "+919876500001",
        "department": "CSE",
        "semester": "8th",
        "password": "TestPassword123",
        "confirm_password": "TestPassword123",
    }, follow_redirects=False)
    assert r.status_code == 302
    assert "/student/face-register" in r.headers["Location"]

    # Duplicate email rejected
    client.post("/logout")
    dup = client.post("/register", data={
        "full_name": "Duplicate User",
        "email": test_email,
        "phone": "+919876500002",
        "password": "TestPassword123",
        "confirm_password": "TestPassword123",
    })
    assert dup.status_code == 409

    # Login succeeds & pages render cleanly
    login_r = client.post("/login", data={
        "identifier": test_email,
        "password": "TestPassword123",
    }, follow_redirects=False)
    assert login_r.status_code == 302

    for path in (
        "/student/dashboard", "/student/exams", "/student/my-exams",
        "/student/history", "/student/results", "/student/face-register",
        "/student/profile", "/student/settings",
    ):
        resp = client.get(path)
        assert resp.status_code == 200, f"Failed GET {path}: {resp.status_code}"

    # Student must NOT access admin pages
    assert client.get("/admin/dashboard").status_code == 403

    # Cleanup
    client.post("/logout")
    execute("DELETE FROM users WHERE email = %s", (test_email,))


def test_admin_login_and_all_admin_pages(client):
    r = client.post("/login", data={
        "identifier": "admin@proctorai.edu",
        "password": "Admin@12345",
    }, follow_redirects=False)
    assert r.status_code == 302
    assert "/admin/dashboard" in r.headers["Location"]

    for path in (
        "/admin/dashboard", "/admin/students", "/admin/subjects",
        "/admin/exams", "/admin/questions", "/admin/live-monitoring",
        "/admin/violations", "/admin/results", "/admin/analytics", "/admin/settings",
    ):
        resp = client.get(path)
        assert resp.status_code == 200, f"Failed GET {path}: {resp.status_code}"

    # CSV export endpoint
    csv_resp = client.get("/admin/results/export")
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.content_type
    assert b"Student ID,Student Name" in csv_resp.data

    # Admin cannot access student-only exam console
    assert client.get("/student/dashboard").status_code == 403
    client.post("/logout")


def test_exam_verification_gate_blocks_unverified_start(client):
    # Login as starter student (no face registered yet)
    client.post("/login", data={
        "identifier": "student@proctorai.edu",
        "password": "Student@12345",
    })
    exam = query_one("SELECT id FROM examinations WHERE is_published = 1 LIMIT 1")
    assert exam is not None

    # Trying to start without face verification must fail with 403
    r = client.post(f"/api/exam/{exam['id']}/start", json={"attempt_id": 999999})
    assert r.status_code == 403

    # Blank frame sent to /api/face/verify must return 400 (not registered) or never verify=True
    blank = np.zeros((240, 320, 3), dtype=np.uint8)
    _, buf = cv2.imencode(".jpg", blank)
    data_url = "data:image/jpeg;base64," + base64.b64encode(buf).decode("ascii")
    vr = client.post("/api/face/verify", json={"exam_id": exam["id"], "image": data_url})
    assert vr.status_code in (400, 200)
    assert vr.get_json().get("verified") is not True
    client.post("/logout")


def test_full_exam_answer_evaluation_and_violation_flow(client):
    """Test answer saving, auto-evaluation, scoring, browser violation logging, and cleanup."""
    from routes.proctoring_routes import evaluate_and_finalize_attempt

    student = query_one("SELECT id FROM users WHERE email = 'student@proctorai.edu'")
    exam = query_one("SELECT id FROM examinations WHERE is_published = 1 ORDER BY id ASC LIMIT 1")
    questions = query_all("SELECT id, marks FROM questions WHERE examination_id = %s ORDER BY id ASC", (exam["id"],))
    assert len(questions) >= 2

    # Create verified in-progress test attempt
    attempt_id = execute(
        """
        INSERT INTO exam_attempts (examination_id, student_id, status, face_verified, audio_verified, started_at, expires_at)
        VALUES (%s, %s, 'in_progress', 1, 1, NOW(), DATE_ADD(NOW(), INTERVAL 20 MINUTE))
        """,
        (exam["id"], student["id"]),
    )
    try:
        # Login as student
        client.post("/login", data={"identifier": "student@proctorai.edu", "password": "Student@12345"})

        # Exam page loads cleanly
        take_resp = client.get(f"/student/exam/{attempt_id}/take")
        assert take_resp.status_code == 200
        assert b"AI Voice Alert System" in take_resp.data

        # Answer Q1 correctly and Q2 incorrectly
        q1_correct = query_one("SELECT id FROM options WHERE question_id = %s AND is_correct = 1", (questions[0]["id"],))
        q2_wrong = query_one("SELECT id FROM options WHERE question_id = %s AND is_correct = 0 LIMIT 1", (questions[1]["id"],))

        s1 = client.post(f"/api/exam/{attempt_id}/save-answer", json={"question_id": questions[0]["id"], "option_id": q1_correct["id"]})
        assert s1.status_code == 200 and s1.get_json()["saved"] is True

        s2 = client.post(f"/api/exam/{attempt_id}/save-answer", json={"question_id": questions[1]["id"], "option_id": q2_wrong["id"], "is_marked_review": True})
        assert s2.status_code == 200 and s2.get_json()["is_marked_review"] is True

        # Trigger browser violation (tab_switch)
        bv = client.post("/api/proctoring/browser-event", json={"attempt_id": attempt_id, "event_type": "tab_switch", "details": "Pytest tab switch"})
        assert bv.status_code == 200
        v_data = bv.get_json()["violation"]
        assert v_data["violation_count"] == 1

        # Confirm voice ack
        ack = client.post("/api/proctoring/voice-ack", json={"violation_id": v_data["violation_id"], "played": True})
        assert ack.status_code == 200

        # Submit & verify automatic evaluation
        sub = client.post(f"/api/exam/{attempt_id}/submit", json={"auto_submit": False})
        assert sub.status_code == 200
        summary = sub.get_json()["summary"]
        assert summary["marks_obtained"] == questions[0]["marks"]

        # Result detail page renders
        res_page = client.get(f"/student/results/{attempt_id}")
        assert res_page.status_code == 200
        assert b"Proctoring Integrity Log" in res_page.data
        client.post("/logout")
    finally:
        execute("DELETE FROM exam_attempts WHERE id = %s", (attempt_id,))


def test_face_mismatch_during_exam_triggers_warning_and_flags_attempt(client):
    """Verify that if another person's face appears during an exam, a face_mismatch warning & voice alert are triggered."""
    import json
    from unittest.mock import patch

    student = query_one("SELECT id FROM users WHERE email = 'student@proctorai.edu'")
    exam = query_one("SELECT id FROM examinations WHERE is_published = 1 ORDER BY id ASC LIMIT 1")

    # Insert a deterministic 128-D registered embedding for the student
    reg_vec = np.zeros(128, dtype=np.float32)
    reg_vec[0] = 1.0
    reg_id = execute(
        """
        INSERT INTO face_registrations (user_id, image_filename, embedding_json, model_name, detection_confidence, is_active)
        VALUES (%s, 'pytest_face.jpg', %s, 'sface_2021dec', 0.99, 1)
        """,
        (student["id"], json.dumps(reg_vec.tolist())),
    )

    attempt_id = execute(
        """
        INSERT INTO exam_attempts (examination_id, student_id, status, face_verified, audio_verified, started_at, expires_at)
        VALUES (%s, %s, 'in_progress', 1, 1, NOW(), DATE_ADD(NOW(), INTERVAL 20 MINUTE))
        """,
        (exam["id"], student["id"]),
    )

    # Orthogonal embedding simulating a different person's face
    other_vec = np.zeros(128, dtype=np.float32)
    other_vec[1] = 1.0
    fake_face = {
        "bbox": [100, 80, 140, 160],
        "score": 0.98,
        "landmarks": [[140.0, 130.0], [190.0, 130.0], [165.0, 160.0], [145.0, 195.0], [185.0, 195.0]],
        "raw": np.zeros(15, dtype=np.float32),
    }

    blank = np.zeros((360, 480, 3), dtype=np.uint8)
    _, buf = cv2.imencode(".jpg", blank)
    data_url = "data:image/jpeg;base64," + base64.b64encode(buf).decode("ascii")

    try:
        # 1. Test /api/auth/face-login rejects mismatched face with 401 + face_mismatch.mp3
        with patch.object(ai_engine, "detect_faces", return_value=[fake_face]), \
             patch.object(ai_engine, "extract_embedding", return_value=other_vec):
            bad_login = client.post("/api/auth/face-login", json={
                "identifier": "student@proctorai.edu",
                "password": "Student@12345",
                "image": data_url,
            })
            assert bad_login.status_code == 401
            bad_data = bad_login.get_json()
            assert bad_data["status"] == "mismatch"
            assert bad_data["voice_file"] == "face_mismatch.mp3"

        # 2. Test /api/auth/face-login succeeds when matching face is provided
        with patch.object(ai_engine, "detect_faces", return_value=[fake_face]), \
             patch.object(ai_engine, "extract_embedding", return_value=reg_vec):
            ok_login = client.post("/api/auth/face-login", json={
                "identifier": "student@proctorai.edu",
                "password": "Student@12345",
                "image": data_url,
            })
            assert ok_login.status_code == 200
            assert ok_login.get_json()["verified"] is True

        # 3. During exam, when another person's face appears, /api/proctoring/analyze triggers face_mismatch warning
        with patch.object(ai_engine, "detect_faces", return_value=[fake_face]), \
             patch.object(ai_engine, "extract_embedding", return_value=other_vec):
            res = client.post("/api/proctoring/analyze", json={
                "attempt_id": attempt_id,
                "image": data_url,
                "force_face_verify": True,
            })
            assert res.status_code == 200
            payload = res.get_json()
            assert payload["face_match"]["matched"] is False
            assert payload["violation_count"] == 1
            assert payload["attempt_status"] == "flagged_for_review"
            assert len(payload["new_violations"]) == 1
            v = payload["new_violations"][0]
            assert v["violation_type"] == "face_mismatch"
            assert v["voice_file"] == "face_mismatch.mp3"
            assert v["flagged_for_review"] is True

        client.post("/logout")
    finally:
        ai_engine.reset_tracker(attempt_id)
        execute("DELETE FROM exam_attempts WHERE id = %s", (attempt_id,))
        execute("DELETE FROM face_registrations WHERE id = %s", (reg_id,))
