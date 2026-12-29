import json
from datetime import datetime, timedelta

import cv2
from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user

from config import Config
from database.db import (
    db_cursor,
    execute,
    get_setting_bool,
    get_setting_float,
    get_setting_int,
    get_system_settings,
    query_all,
    query_one,
)
from services.ai_proctor import ai_engine
from services.security import (
    decode_base64_image,
    role_required,
    sanitize_text,
    secure_filename_token,
)
from services.voice_alerts import get_audio_inventory, resolve_voice_alert

proctoring_bp = Blueprint("proctoring", __name__)


def _emit_admin(event: str, payload: dict):
    sio = current_app.extensions.get("socketio")
    if sio:
        try:
            sio.emit(event, payload, room="admins")
        except Exception:
            pass


def evaluate_and_finalize_attempt(attempt_id: int, final_status: str = "submitted"):
    """
    Evaluate all MCQ answers for an attempt, persist exam_results, and return result dict.
    Idempotent if already evaluated.
    """
    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            SELECT ea.*, e.total_marks AS exam_total_marks, e.passing_percentage, e.title AS exam_title
            FROM exam_attempts ea
            JOIN examinations e ON e.id = ea.examination_id
            WHERE ea.id = %s
            FOR UPDATE
            """,
            (attempt_id,),
        )
        attempt = cur.fetchone()
        if not attempt:
            return None

        cur.execute("SELECT * FROM exam_results WHERE attempt_id = %s", (attempt_id,))
        existing = cur.fetchone()
        if existing:
            return existing

        # Compute actual marks from questions
        cur.execute(
            """
            SELECT q.id, q.marks,
                   sa.selected_option_id,
                   o_sel.is_correct AS selected_is_correct
            FROM questions q
            LEFT JOIN student_answers sa
              ON sa.question_id = q.id AND sa.attempt_id = %s
            LEFT JOIN options o_sel
              ON o_sel.id = sa.selected_option_id AND o_sel.question_id = q.id
            WHERE q.examination_id = %s
            """,
            (attempt_id, attempt["examination_id"]),
        )
        rows = cur.fetchall()
        total_questions = len(rows)
        total_marks = sum(int(r["marks"]) for r in rows) or int(attempt["exam_total_marks"] or 0)
        answered = 0
        correct = 0
        incorrect = 0
        marks_obtained = 0

        for r in rows:
            if r["selected_option_id"] is None:
                continue
            answered += 1
            if r["selected_is_correct"]:
                correct += 1
                marks_obtained += int(r["marks"])
            else:
                incorrect += 1

        unanswered = max(0, total_questions - answered)
        percentage = round((marks_obtained / total_marks) * 100.0, 2) if total_marks > 0 else 0.0

        # Preserve flagged/terminated review states fairly without auto-disqualifying
        target_status = final_status
        if attempt["status"] == "flagged_for_review":
            target_status = "flagged_for_review"
            result_status = "under_review"
        elif attempt["status"] == "terminated":
            target_status = "terminated"
            result_status = "disqualified"
        else:
            result_status = "pass" if percentage >= float(attempt["passing_percentage"]) else "fail"

        cur.execute(
            """
            UPDATE exam_attempts
            SET status = %s, submitted_at = NOW(), last_event = %s
            WHERE id = %s
            """,
            (target_status, f"Examination {final_status}", attempt_id),
        )
        cur.execute(
            """
            INSERT INTO exam_results
              (attempt_id, examination_id, student_id, total_questions, answered_questions,
               correct_answers, incorrect_answers, unanswered_questions, total_marks,
               marks_obtained, percentage, result_status, evaluated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
            """,
            (
                attempt_id,
                attempt["examination_id"],
                attempt["student_id"],
                total_questions,
                answered,
                correct,
                incorrect,
                unanswered,
                total_marks,
                marks_obtained,
                percentage,
                result_status,
            ),
        )
        cur.execute("SELECT * FROM exam_results WHERE attempt_id = %s", (attempt_id,))
        res = cur.fetchone()

    ai_engine.reset_tracker(attempt_id)
    _emit_admin("attempt_update", {
        "attempt_id": attempt_id,
        "status": target_status,
        "result_status": result_status,
        "percentage": percentage,
    })
    return res


def _record_violation(attempt_id: int, violation_type: str, description: str, confidence=None, frame=None):
    """Persist violation, apply escalation, optionally save single evidence snapshot, notify admin."""
    attempt = query_one(
        """
        SELECT ea.*, e.violation_threshold, e.title AS exam_title,
               u.full_name AS student_name, sp.student_code
        FROM exam_attempts ea
        JOIN examinations e ON e.id = ea.examination_id
        JOIN users u ON u.id = ea.student_id
        LEFT JOIN student_profiles sp ON sp.user_id = u.id
        WHERE ea.id = %s
        """,
        (attempt_id,),
    )
    if not attempt:
        return None

    new_count = int(attempt["violation_count"]) + 1
    max_before_flag = max(
        1,
        min(
            int(attempt["violation_threshold"] or 3),
            get_setting_int("max_violations_before_flag", 3),
        ),
    )
    alert_info = resolve_voice_alert(violation_type, new_count, max_before_flag=max_before_flag)

    # Optionally save single frame snapshot ONLY on violation (never continuous video)
    evidence_filename = None
    if frame is not None and get_setting_bool("save_violation_evidence", True):
        try:
            Config.EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
            evidence_filename = secure_filename_token(f"v_a{attempt_id}_{violation_type}", ".jpg")
            out_path = Config.EVIDENCE_DIR / evidence_filename
            cv2.imwrite(str(out_path), frame, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
        except Exception:
            evidence_filename = None

    with db_cursor(commit=True) as cur:
        cur.execute(
            """
            INSERT INTO proctoring_violations
              (attempt_id, examination_id, student_id, violation_type, severity,
               description, confidence_score, voice_alert_played, voice_alert_file,
               voice_message, evidence_filename, review_status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 0, %s, %s, %s, 'pending')
            """,
            (
                attempt_id,
                attempt["examination_id"],
                attempt["student_id"],
                violation_type,
                alert_info["severity"],
                sanitize_text(description, 490),
                round(float(confidence), 4) if confidence is not None else None,
                alert_info["primary_file"],
                alert_info["primary_message"],
                evidence_filename,
            ),
        )
        violation_id = cur.lastrowid

        new_status = attempt["status"]
        review_status = attempt["admin_review_status"]
        if alert_info["should_flag"] and attempt["status"] == "in_progress":
            new_status = "flagged_for_review"
            review_status = "pending"

        cur.execute(
            """
            UPDATE exam_attempts
            SET violation_count = %s,
                warning_level = %s,
                status = %s,
                admin_review_status = %s,
                last_event = %s,
                last_heartbeat_at = NOW()
            WHERE id = %s
            """,
            (
                new_count,
                alert_info["warning_level"],
                new_status,
                review_status,
                f"{violation_type.replace('_', ' ').title()}: {alert_info['severity'].title()}",
                attempt_id,
            ),
        )

    payload = {
        "violation_id": violation_id,
        "attempt_id": attempt_id,
        "exam_id": attempt["examination_id"],
        "exam_title": attempt["exam_title"],
        "student_id": attempt["student_id"],
        "student_name": attempt["student_name"],
        "student_code": attempt["student_code"] or "",
        "violation_type": violation_type,
        "severity": alert_info["severity"],
        "warning_level": alert_info["warning_level"],
        "violation_count": new_count,
        "max_before_flag": max_before_flag,
        "description": description,
        "voice_file": alert_info["primary_file"],
        "voice_message": alert_info["primary_message"],
        "voice_queue": alert_info["queue"],
        "flagged_for_review": alert_info["should_flag"],
        "attempt_status": new_status,
        "has_evidence": bool(evidence_filename),
        "occurred_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    _emit_admin("violation_alert", payload)
    return payload


@proctoring_bp.route("/api/ai/status")
@role_required("student", json_response=True)
def ai_status():
    return jsonify({
        "ok": True,
        "engine": ai_engine.status(),
        "audio": get_audio_inventory(),
    })


@proctoring_bp.route("/api/audio/inventory")
def audio_inventory():
    return jsonify({"ok": True, "files": get_audio_inventory()})


@proctoring_bp.route("/api/face/detect-preview", methods=["POST"])
@role_required("student", json_response=True)
def face_detect_preview():
    """Real-time face detection preview for registration guidance."""
    data = request.get_json(silent=True) or {}
    try:
        frame = decode_base64_image(data.get("image"))
        faces = ai_engine.detect_faces(frame)
        pose = None
        if len(faces) == 1:
            pose = ai_engine.estimate_head_pose(faces[0]["landmarks"], frame.shape)
        return jsonify({
            "ok": True,
            "frame_size": {"width": frame.shape[1], "height": frame.shape[0]},
            "face_count": len(faces),
            "faces": [{"bbox": f["bbox"], "score": f["score"], "landmarks": f["landmarks"]} for f in faces],
            "head_pose": pose,
        })
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc), "model_unavailable": True}), 503


@proctoring_bp.route("/api/face/register", methods=["POST"])
@role_required("student", json_response=True)
def api_face_register():
    """Capture, validate single face, save securely outside static/, and store SFace embedding."""
    data = request.get_json(silent=True) or {}
    try:
        frame = decode_base64_image(data.get("image"))
        res = ai_engine.register_face(frame)
    except ValueError as exc:
        return jsonify({"ok": False, "status": "invalid_image", "message": str(exc)}), 400
    except RuntimeError as exc:
        return jsonify({"ok": False, "status": "model_unavailable", "message": str(exc)}), 503

    if not res.get("ok"):
        return jsonify(res), 400

    Config.FACES_DIR.mkdir(parents=True, exist_ok=True)
    filename = secure_filename_token(f"face_u{current_user.id}", ".jpg")
    out_path = Config.FACES_DIR / filename
    ok_write = cv2.imwrite(str(out_path), frame, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
    if not ok_write:
        return jsonify({"ok": False, "status": "storage_error", "message": "Failed to save face image securely."}), 500

    embedding_json = json.dumps(res["embedding"])
    with db_cursor(commit=True) as cur:
        cur.execute("UPDATE face_registrations SET is_active = 0 WHERE user_id = %s", (current_user.id,))
        cur.execute(
            """
            INSERT INTO face_registrations
              (user_id, image_filename, embedding_json, model_name, detection_confidence, is_active)
            VALUES (%s, %s, %s, 'sface_2021dec', %s, 1)
            """,
            (current_user.id, filename, embedding_json, res["confidence"]),
        )

    return jsonify({
        "ok": True,
        "status": "registered",
        "message": res["message"],
        "confidence": res["confidence"],
        "head_pose": res["head_pose"],
        "bbox": res["bbox"],
    })


@proctoring_bp.route("/api/face/verify", methods=["POST"])
@role_required("student", json_response=True)
def api_face_verify():
    """Verify student's live webcam frame against registered SFace embedding before exam."""
    data = request.get_json(silent=True) or {}
    exam_id = data.get("exam_id")
    audio_confirmed = bool(data.get("audio_confirmed", False))

    if not exam_id:
        return jsonify({"ok": False, "verified": False, "message": "Missing examination ID."}), 400

    exam = query_one("SELECT * FROM examinations WHERE id = %s AND is_published = 1", (exam_id,))
    if not exam:
        return jsonify({"ok": False, "verified": False, "message": "Examination not found or unavailable."}), 404

    reg = query_one(
        """
        SELECT id, embedding_json
        FROM face_registrations
        WHERE user_id = %s AND is_active = 1
        ORDER BY registered_at DESC
        LIMIT 1
        """,
        (current_user.id,),
    )
    if not reg:
        return jsonify({
            "ok": False,
            "verified": False,
            "status": "not_registered",
            "message": "No registered face found. Please complete face registration first.",
        }), 400

    threshold = get_setting_float("face_match_threshold", 0.363)
    try:
        frame = decode_base64_image(data.get("image"))
        result = ai_engine.verify_face(frame, reg["embedding_json"], threshold=threshold)
    except ValueError as exc:
        return jsonify({"ok": False, "verified": False, "status": "invalid_image", "message": str(exc)}), 400
    except RuntimeError as exc:
        return jsonify({"ok": False, "verified": False, "status": "model_unavailable", "message": str(exc)}), 503

    if result.get("verified"):
        # Create or reuse a verified attempt awaiting Start Exam click
        existing_verified = query_one(
            """
            SELECT id, status FROM exam_attempts
            WHERE examination_id = %s AND student_id = %s AND status IN ('verified', 'in_progress', 'flagged_for_review')
            ORDER BY id DESC LIMIT 1
            """,
            (exam_id, current_user.id),
        )
        if existing_verified and existing_verified["status"] == "verified":
            execute(
                """
                UPDATE exam_attempts
                SET face_verified = 1, face_similarity_score = %s, audio_verified = %s
                WHERE id = %s
                """,
                (result["similarity"], 1 if audio_confirmed else 0, existing_verified["id"]),
            )
            attempt_id = existing_verified["id"]
        elif existing_verified and existing_verified["status"] in ("in_progress", "flagged_for_review"):
            attempt_id = existing_verified["id"]
        else:
            attempt_id = execute(
                """
                INSERT INTO exam_attempts
                  (examination_id, student_id, status, face_verified, face_similarity_score, audio_verified)
                VALUES (%s, %s, 'verified', 1, %s, %s)
                """,
                (exam_id, current_user.id, result["similarity"], 1 if audio_confirmed else 0),
            )
        result["attempt_id"] = attempt_id

    return jsonify(result)


@proctoring_bp.route("/api/exam/<int:exam_id>/start", methods=["POST"])
@role_required("student", json_response=True)
def api_start_exam(exam_id):
    data = request.get_json(silent=True) or {}
    attempt_id = data.get("attempt_id")
    audio_confirmed = bool(data.get("audio_confirmed", True))

    exam = query_one("SELECT * FROM examinations WHERE id = %s AND is_published = 1", (exam_id,))
    if not exam:
        return jsonify({"ok": False, "error": "Examination not found."}), 404

    q_count = query_one("SELECT COUNT(*) AS cnt FROM questions WHERE examination_id = %s", (exam_id,))["cnt"]
    if q_count == 0:
        return jsonify({"ok": False, "error": "This examination has no questions configured yet."}), 400

    attempt = query_one(
        """
        SELECT * FROM exam_attempts
        WHERE id = %s AND examination_id = %s AND student_id = %s
        """,
        (attempt_id, exam_id, current_user.id),
    )
    if not attempt or not attempt["face_verified"]:
        return jsonify({"ok": False, "error": "Face verification is required before starting this examination."}), 403

    if attempt["status"] in ("submitted", "auto_submitted", "terminated"):
        return jsonify({"ok": False, "error": "This examination attempt is already closed."}), 400

    if attempt["status"] == "verified":
        started_at = datetime.now()
        expires_at = started_at + timedelta(minutes=int(exam["duration_minutes"]))
        execute(
            """
            UPDATE exam_attempts
            SET status = 'in_progress',
                audio_verified = %s,
                started_at = %s,
                expires_at = %s,
                last_heartbeat_at = %s,
                last_event = 'Examination started'
            WHERE id = %s
            """,
            (
                1 if audio_confirmed else 0,
                started_at.strftime("%Y-%m-%d %H:%M:%S"),
                expires_at.strftime("%Y-%m-%d %H:%M:%S"),
                started_at.strftime("%Y-%m-%d %H:%M:%S"),
                attempt_id,
            ),
        )
        ai_engine.reset_tracker(attempt_id)
        _emit_admin("attempt_update", {
            "attempt_id": attempt_id,
            "exam_id": exam_id,
            "student_name": current_user.full_name,
            "status": "in_progress",
        })

    return jsonify({
        "ok": True,
        "attempt_id": attempt_id,
        "redirect_url": f"/student/exam/{attempt_id}/take",
    })


@proctoring_bp.route("/api/exam/<int:attempt_id>/save-answer", methods=["POST"])
@role_required("student", json_response=True)
def api_save_answer(attempt_id):
    data = request.get_json(silent=True) or {}
    question_id = data.get("question_id")
    option_id = data.get("option_id")
    is_marked = 1 if data.get("is_marked_review") else 0

    attempt = query_one(
        "SELECT * FROM exam_attempts WHERE id = %s AND student_id = %s",
        (attempt_id, current_user.id),
    )
    if not attempt:
        return jsonify({"ok": False, "error": "Attempt not found."}), 404
    if attempt["status"] not in ("in_progress", "flagged_for_review"):
        return jsonify({"ok": False, "error": "Examination is no longer accepting answers."}), 400

    if attempt["expires_at"] and datetime.now() >= attempt["expires_at"]:
        res = evaluate_and_finalize_attempt(attempt_id, final_status="auto_submitted")
        return jsonify({"ok": False, "expired": True, "error": "Time expired. Examination auto-submitted.", "result_url": f"/student/results/{attempt_id}"}), 409

    # Validate question belongs to this exam
    q = query_one(
        "SELECT id FROM questions WHERE id = %s AND examination_id = %s",
        (question_id, attempt["examination_id"]),
    )
    if not q:
        return jsonify({"ok": False, "error": "Invalid question for this examination."}), 400

    if option_id is not None:
        opt = query_one("SELECT id FROM options WHERE id = %s AND question_id = %s", (option_id, question_id))
        if not opt:
            return jsonify({"ok": False, "error": "Invalid option selected."}), 400

    execute(
        """
        INSERT INTO student_answers (attempt_id, question_id, selected_option_id, is_marked_review, saved_at)
        VALUES (%s, %s, %s, %s, NOW())
        ON DUPLICATE KEY UPDATE
          selected_option_id = VALUES(selected_option_id),
          is_marked_review = VALUES(is_marked_review),
          saved_at = NOW()
        """,
        (attempt_id, question_id, option_id, is_marked),
    )
    return jsonify({"ok": True, "saved": True, "question_id": question_id, "option_id": option_id, "is_marked_review": bool(is_marked)})


@proctoring_bp.route("/api/exam/<int:attempt_id>/submit", methods=["POST"])
@role_required("student", json_response=True)
def api_submit_exam(attempt_id):
    data = request.get_json(silent=True) or {}
    is_auto = bool(data.get("auto_submit", False))

    attempt = query_one(
        "SELECT * FROM exam_attempts WHERE id = %s AND student_id = %s",
        (attempt_id, current_user.id),
    )
    if not attempt:
        return jsonify({"ok": False, "error": "Attempt not found."}), 404

    final_status = "auto_submitted" if is_auto else "submitted"
    res = evaluate_and_finalize_attempt(attempt_id, final_status=final_status)
    return jsonify({
        "ok": True,
        "attempt_id": attempt_id,
        "result_url": f"/student/results/{attempt_id}",
        "summary": {
            "marks_obtained": res["marks_obtained"],
            "total_marks": res["total_marks"],
            "percentage": float(res["percentage"]),
            "result_status": res["result_status"],
        },
    })


@proctoring_bp.route("/api/proctoring/analyze", methods=["POST"])
@role_required("student", json_response=True)
def api_proctoring_analyze():
    """Analyze a single live webcam frame for faces, head pose, identity match, and mobile phones."""
    data = request.get_json(silent=True) or {}
    attempt_id = data.get("attempt_id")
    if not attempt_id:
        return jsonify({"ok": False, "error": "Missing attempt_id."}), 400

    attempt = query_one(
        "SELECT * FROM exam_attempts WHERE id = %s AND student_id = %s",
        (attempt_id, current_user.id),
    )
    if not attempt:
        return jsonify({"ok": False, "error": "Attempt not found."}), 404

    if attempt["status"] not in ("in_progress", "flagged_for_review"):
        return jsonify({"ok": False, "closed": True, "status": attempt["status"], "error": "Examination attempt is closed."}), 409

    # Check server-side expiry
    if attempt["expires_at"] and datetime.now() >= attempt["expires_at"]:
        evaluate_and_finalize_attempt(attempt_id, final_status="auto_submitted")
        return jsonify({"ok": False, "expired": True, "result_url": f"/student/results/{attempt_id}"}), 409

    try:
        frame = decode_base64_image(data.get("image"))
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400

    reg = query_one(
        "SELECT embedding_json FROM face_registrations WHERE user_id = %s AND is_active = 1 ORDER BY id DESC LIMIT 1",
        (current_user.id,),
    )
    settings = get_system_settings()

    try:
        analysis = ai_engine.analyze_exam_frame(
            attempt_id=int(attempt_id),
            frame=frame,
            registered_embedding_json=reg["embedding_json"] if reg else None,
            settings=settings,
            force_face_verify=bool(data.get("force_face_verify", False)),
        )
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc), "model_unavailable": True}), 503

    execute("UPDATE exam_attempts SET last_heartbeat_at = NOW() WHERE id = %s", (attempt_id,))

    new_violations = []
    for ev in analysis["violations_triggered"]:
        rec = _record_violation(
            attempt_id=int(attempt_id),
            violation_type=ev["type"],
            description=ev["description"],
            confidence=ev.get("confidence"),
            frame=frame,
        )
        if rec:
            new_violations.append(rec)

    fresh_attempt = query_one(
        "SELECT violation_count, warning_level, status, last_event FROM exam_attempts WHERE id = %s",
        (attempt_id,),
    )
    analysis["violation_count"] = fresh_attempt["violation_count"]
    analysis["warning_level"] = fresh_attempt["warning_level"]
    analysis["attempt_status"] = fresh_attempt["status"]
    analysis["new_violations"] = new_violations
    return jsonify(analysis)


@proctoring_bp.route("/api/proctoring/browser-event", methods=["POST"])
@role_required("student", json_response=True)
def api_proctoring_browser_event():
    """Record tab switching, window focus loss, or restricted keyboard shortcuts."""
    data = request.get_json(silent=True) or {}
    attempt_id = data.get("attempt_id")
    event_type = sanitize_text(data.get("event_type"), 40)
    details = sanitize_text(data.get("details") or f"Browser event: {event_type}", 300)

    allowed = {"tab_switch", "window_focus_loss", "keyboard_restriction"}
    if event_type not in allowed:
        return jsonify({"ok": False, "error": "Unsupported browser event type."}), 400

    attempt = query_one(
        "SELECT * FROM exam_attempts WHERE id = %s AND student_id = %s",
        (attempt_id, current_user.id),
    )
    if not attempt or attempt["status"] not in ("in_progress", "flagged_for_review"):
        return jsonify({"ok": False, "error": "No active attempt found."}), 404

    # Server-side debounce so blur + visibilitychange don't double-count simultaneously
    recent = query_one(
        """
        SELECT id FROM proctoring_violations
        WHERE attempt_id = %s AND violation_type = %s
          AND occurred_at >= DATE_SUB(NOW(), INTERVAL 4 SECOND)
        LIMIT 1
        """,
        (attempt_id, event_type),
    )
    if recent:
        return jsonify({"ok": True, "debounced": True})

    rec = _record_violation(
        attempt_id=int(attempt_id),
        violation_type=event_type,
        description=details,
        confidence=1.0,
        frame=None,
    )
    return jsonify({"ok": True, "violation": rec})


@proctoring_bp.route("/api/proctoring/voice-ack", methods=["POST"])
@role_required("student", json_response=True)
def api_voice_ack():
    """Confirm that the browser actually played the voice warning audio."""
    data = request.get_json(silent=True) or {}
    violation_id = data.get("violation_id")
    played = 1 if data.get("played", True) else 0
    if not violation_id:
        return jsonify({"ok": False}), 400

    execute(
        """
        UPDATE proctoring_violations
        SET voice_alert_played = %s
        WHERE id = %s AND student_id = %s
        """,
        (played, violation_id, current_user.id),
    )
    return jsonify({"ok": True, "violation_id": violation_id, "voice_alert_played": bool(played)})
