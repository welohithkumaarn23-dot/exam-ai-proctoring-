from datetime import datetime
from flask import (
    Blueprint,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)
from flask_login import current_user
from werkzeug.security import check_password_hash, generate_password_hash

from config import Config
from database.db import execute, query_all, query_one, get_system_settings
from routes.proctoring_routes import evaluate_and_finalize_attempt
from services.ai_proctor import ai_engine
from services.security import is_valid_phone, role_required, sanitize_text, validate_password_strength
from services.voice_alerts import get_audio_inventory

student_bp = Blueprint("student", __name__)


def _student_stats(user_id: int) -> dict:
    available = query_one(
        """
        SELECT COUNT(*) AS cnt FROM examinations e
        WHERE e.is_published = 1
          AND NOT EXISTS (
            SELECT 1 FROM exam_attempts ea
            WHERE ea.examination_id = e.id AND ea.student_id = %s
              AND ea.status IN ('submitted', 'auto_submitted', 'terminated')
          )
        """,
        (user_id,),
    )["cnt"]
    completed = query_one(
        "SELECT COUNT(*) AS cnt FROM exam_results WHERE student_id = %s",
        (user_id,),
    )["cnt"]
    upcoming = query_one(
        """
        SELECT COUNT(*) AS cnt FROM examinations e
        WHERE e.is_published = 1 AND e.exam_date > NOW()
        """,
    )["cnt"]
    avg_row = query_one(
        "SELECT COALESCE(AVG(percentage), 0) AS avg_score FROM exam_results WHERE student_id = %s",
        (user_id,),
    )
    avg_score = round(float(avg_row["avg_score"] or 0.0), 1)
    return {
        "available": available,
        "completed": completed,
        "upcoming": upcoming,
        "average_score": avg_score,
    }


@student_bp.route("/student/dashboard")
@role_required("student")
def dashboard():
    stats = _student_stats(current_user.id)
    exams = query_all(
        """
        SELECT e.*, s.name AS subject_name, s.code AS subject_code,
               (SELECT COUNT(*) FROM questions q WHERE q.examination_id = e.id) AS question_count,
               (SELECT ea.id FROM exam_attempts ea
                WHERE ea.examination_id = e.id AND ea.student_id = %s
                ORDER BY ea.id DESC LIMIT 1) AS latest_attempt_id,
               (SELECT ea.status FROM exam_attempts ea
                WHERE ea.examination_id = e.id AND ea.student_id = %s
                ORDER BY ea.id DESC LIMIT 1) AS latest_attempt_status
        FROM examinations e
        JOIN subjects s ON s.id = e.subject_id
        WHERE e.is_published = 1
        ORDER BY e.exam_date ASC
        LIMIT 6
        """,
        (current_user.id, current_user.id),
    )
    recent_activity = query_all(
        """
        SELECT ea.id, ea.status, ea.violation_count, ea.started_at, ea.submitted_at, ea.updated_at,
               e.title AS exam_title, s.name AS subject_name,
               er.percentage, er.result_status
        FROM exam_attempts ea
        JOIN examinations e ON e.id = ea.examination_id
        JOIN subjects s ON s.id = e.subject_id
        LEFT JOIN exam_results er ON er.attempt_id = ea.id
        WHERE ea.student_id = %s
        ORDER BY ea.updated_at DESC
        LIMIT 6
        """,
        (current_user.id,),
    )
    perf_rows = query_all(
        """
        SELECT e.title AS exam_title, er.percentage, er.evaluated_at
        FROM exam_results er
        JOIN examinations e ON e.id = er.examination_id
        WHERE er.student_id = %s
        ORDER BY er.evaluated_at ASC
        LIMIT 10
        """,
        (current_user.id,),
    )
    notifications = query_all(
        """
        SELECT pv.violation_type, pv.severity, pv.description, pv.occurred_at, e.title AS exam_title
        FROM proctoring_violations pv
        JOIN examinations e ON e.id = pv.examination_id
        WHERE pv.student_id = %s
        ORDER BY pv.occurred_at DESC
        LIMIT 5
        """,
        (current_user.id,),
    )
    face_reg = query_one(
        "SELECT id, detection_confidence, registered_at FROM face_registrations WHERE user_id = %s AND is_active = 1 ORDER BY id DESC LIMIT 1",
        (current_user.id,),
    )
    return render_template(
        "student/dashboard.html",
        stats=stats,
        exams=exams,
        recent_activity=recent_activity,
        perf_labels=[r["exam_title"][:22] for r in perf_rows],
        perf_scores=[float(r["percentage"]) for r in perf_rows],
        notifications=notifications,
        face_reg=face_reg,
    )


@student_bp.route("/student/exams")
@role_required("student")
def exams():
    search = sanitize_text(request.args.get("q", ""), 100)
    subject_id = request.args.get("subject_id", "")
    subjects = query_all("SELECT id, name, code FROM subjects ORDER BY name ASC")

    sql = """
        SELECT e.*, s.name AS subject_name, s.code AS subject_code,
               (SELECT COUNT(*) FROM questions q WHERE q.examination_id = e.id) AS question_count,
               (SELECT ea.id FROM exam_attempts ea
                WHERE ea.examination_id = e.id AND ea.student_id = %s
                ORDER BY ea.id DESC LIMIT 1) AS latest_attempt_id,
               (SELECT ea.status FROM exam_attempts ea
                WHERE ea.examination_id = e.id AND ea.student_id = %s
                ORDER BY ea.id DESC LIMIT 1) AS latest_attempt_status
        FROM examinations e
        JOIN subjects s ON s.id = e.subject_id
        WHERE e.is_published = 1
    """
    params = [current_user.id, current_user.id]
    if search:
        sql += " AND (e.title LIKE %s OR s.name LIKE %s OR s.code LIKE %s)"
        like = f"%{search}%"
        params.extend([like, like, like])
    if subject_id.isdigit():
        sql += " AND e.subject_id = %s"
        params.append(int(subject_id))
    sql += " ORDER BY e.exam_date ASC"

    exam_list = query_all(sql, params)
    return render_template(
        "student/exams.html",
        exams=exam_list,
        subjects=subjects,
        search=search,
        subject_id=subject_id,
    )


@student_bp.route("/student/my-exams")
@role_required("student")
def my_exams():
    attempts = query_all(
        """
        SELECT ea.*, e.title AS exam_title, e.duration_minutes, e.total_marks,
               s.name AS subject_name, s.code AS subject_code,
               er.percentage, er.marks_obtained, er.result_status
        FROM exam_attempts ea
        JOIN examinations e ON e.id = ea.examination_id
        JOIN subjects s ON s.id = e.subject_id
        LEFT JOIN exam_results er ON er.attempt_id = ea.id
        WHERE ea.student_id = %s
        ORDER BY ea.updated_at DESC
        """,
        (current_user.id,),
    )
    return render_template("student/my_exams.html", attempts=attempts)


@student_bp.route("/student/history")
@role_required("student")
def history():
    attempts = query_all(
        """
        SELECT ea.*, e.title AS exam_title, e.duration_minutes, e.total_marks,
               s.name AS subject_name, s.code AS subject_code,
               er.percentage, er.marks_obtained, er.correct_answers, er.incorrect_answers, er.result_status
        FROM exam_attempts ea
        JOIN examinations e ON e.id = ea.examination_id
        JOIN subjects s ON s.id = e.subject_id
        LEFT JOIN exam_results er ON er.attempt_id = ea.id
        WHERE ea.student_id = %s
          AND ea.status IN ('submitted', 'auto_submitted', 'flagged_for_review', 'terminated')
        ORDER BY ea.submitted_at DESC, ea.updated_at DESC
        """,
        (current_user.id,),
    )
    return render_template("student/history.html", attempts=attempts)


@student_bp.route("/student/results")
@role_required("student")
def results():
    rows = query_all(
        """
        SELECT er.*, e.title AS exam_title, s.name AS subject_name, s.code AS subject_code,
               ea.violation_count, ea.status AS attempt_status
        FROM exam_results er
        JOIN examinations e ON e.id = er.examination_id
        JOIN subjects s ON s.id = e.subject_id
        JOIN exam_attempts ea ON ea.id = er.attempt_id
        WHERE er.student_id = %s
        ORDER BY er.evaluated_at DESC
        """,
        (current_user.id,),
    )
    avg_pct = round(sum(float(r["percentage"]) for r in rows) / len(rows), 1) if rows else 0.0
    passed = sum(1 for r in rows if r["result_status"] == "pass")
    return render_template("student/results.html", results=rows, avg_pct=avg_pct, passed=passed)


@student_bp.route("/student/results/<int:attempt_id>")
@role_required("student")
def result_detail(attempt_id):
    result = query_one(
        """
        SELECT er.*, e.title AS exam_title, e.duration_minutes, e.passing_percentage,
               s.name AS subject_name, s.code AS subject_code,
               ea.violation_count, ea.warning_level, ea.status AS attempt_status,
               ea.started_at, ea.submitted_at, ea.face_similarity_score
        FROM exam_results er
        JOIN examinations e ON e.id = er.examination_id
        JOIN subjects s ON s.id = e.subject_id
        JOIN exam_attempts ea ON ea.id = er.attempt_id
        WHERE er.attempt_id = %s AND er.student_id = %s
        """,
        (attempt_id, current_user.id),
    )
    if not result:
        abort(404)

    violations = query_all(
        """
        SELECT violation_type, severity, description, voice_alert_played, occurred_at
        FROM proctoring_violations
        WHERE attempt_id = %s AND student_id = %s
        ORDER BY occurred_at ASC
        """,
        (attempt_id, current_user.id),
    )
    return render_template("student/result_detail.html", result=result, violations=violations)


@student_bp.route("/student/face-register")
@role_required("student")
def face_register():
    face_reg = query_one(
        "SELECT id, detection_confidence, registered_at FROM face_registrations WHERE user_id = %s AND is_active = 1 ORDER BY id DESC LIMIT 1",
        (current_user.id,),
    )
    return render_template(
        "student/face_register.html",
        face_reg=face_reg,
        ai_status=ai_engine.status(),
    )


@student_bp.route("/student/exam/<int:exam_id>/verify")
@role_required("student")
def exam_verify(exam_id):
    exam = query_one(
        """
        SELECT e.*, s.name AS subject_name, s.code AS subject_code,
               (SELECT COUNT(*) FROM questions q WHERE q.examination_id = e.id) AS question_count
        FROM examinations e
        JOIN subjects s ON s.id = e.subject_id
        WHERE e.id = %s AND e.is_published = 1
        """,
        (exam_id,),
    )
    if not exam:
        abort(404)

    # Check if student already completed this exam
    completed = query_one(
        """
        SELECT id FROM exam_attempts
        WHERE examination_id = %s AND student_id = %s
          AND status IN ('submitted', 'auto_submitted', 'terminated')
        LIMIT 1
        """,
        (exam_id, current_user.id),
    )
    if completed:
        flash("You have already completed this examination.", "info")
        return redirect(url_for("student.result_detail", attempt_id=completed["id"]))

    if not current_user.has_face_registered:
        flash("Please complete face registration before starting an examination.", "warning")
        return redirect(url_for("student.face_register"))

    # Check if student has an active in-progress attempt to resume
    in_progress = query_one(
        """
        SELECT id FROM exam_attempts
        WHERE examination_id = %s AND student_id = %s AND status IN ('in_progress', 'flagged_for_review')
        LIMIT 1
        """,
        (exam_id, current_user.id),
    )
    if in_progress:
        return redirect(url_for("student.exam_take", attempt_id=in_progress["id"]))

    settings = get_system_settings()
    return render_template(
        "student/exam_verify.html",
        exam=exam,
        ai_status=ai_engine.status(),
        audio_inventory=get_audio_inventory(),
        settings=settings,
    )


@student_bp.route("/student/exam/<int:attempt_id>/take")
@role_required("student")
def exam_take(attempt_id):
    attempt = query_one(
        """
        SELECT ea.*, e.title AS exam_title, e.duration_minutes, e.total_marks,
               e.violation_threshold, s.name AS subject_name, s.code AS subject_code
        FROM exam_attempts ea
        JOIN examinations e ON e.id = ea.examination_id
        JOIN subjects s ON s.id = e.subject_id
        WHERE ea.id = %s AND ea.student_id = %s
        """,
        (attempt_id, current_user.id),
    )
    if not attempt:
        abort(404)

    if not attempt["face_verified"]:
        flash("Identity verification is required before entering the examination.", "danger")
        return redirect(url_for("student.exam_verify", exam_id=attempt["examination_id"]))

    if attempt["status"] in ("submitted", "auto_submitted", "terminated"):
        return redirect(url_for("student.result_detail", attempt_id=attempt_id))

    if attempt["status"] == "verified":
        return redirect(url_for("student.exam_verify", exam_id=attempt["examination_id"]))

    # Auto-submit if time already ran out
    if attempt["expires_at"] and datetime.now() >= attempt["expires_at"]:
        evaluate_and_finalize_attempt(attempt_id, final_status="auto_submitted")
        flash("Your examination time expired and answers were auto-submitted.", "info")
        return redirect(url_for("student.result_detail", attempt_id=attempt_id))

    remaining_seconds = max(0, int((attempt["expires_at"] - datetime.now()).total_seconds())) if attempt["expires_at"] else int(attempt["duration_minutes"]) * 60

    # Fetch questions & options (NEVER send is_correct to student!)
    questions_raw = query_all(
        """
        SELECT id, question_text, marks, order_index
        FROM questions
        WHERE examination_id = %s
        ORDER BY order_index ASC, id ASC
        """,
        (attempt["examination_id"],),
    )
    questions = []
    for q in questions_raw:
        opts = query_all(
            "SELECT id, option_label, option_text FROM options WHERE question_id = %s ORDER BY option_label ASC",
            (q["id"],),
        )
        questions.append({
            "id": q["id"],
            "question_text": q["question_text"],
            "marks": q["marks"],
            "options": opts,
        })

    saved_rows = query_all(
        "SELECT question_id, selected_option_id, is_marked_review FROM student_answers WHERE attempt_id = %s",
        (attempt_id,),
    )
    saved_answers = {
        str(r["question_id"]): {
            "option_id": r["selected_option_id"],
            "marked": bool(r["is_marked_review"]),
        }
        for r in saved_rows
    }

    settings = get_system_settings()
    return render_template(
        "student/exam_take.html",
        attempt=attempt,
        questions=questions,
        saved_answers=saved_answers,
        remaining_seconds=remaining_seconds,
        audio_inventory=get_audio_inventory(),
        ai_status=ai_engine.status(),
        settings=settings,
    )


@student_bp.route("/student/profile", methods=["GET", "POST"])
@role_required("student")
def profile():
    if request.method == "POST":
        full_name = sanitize_text(request.form.get("full_name"), 150)
        phone = sanitize_text(request.form.get("phone"), 30)
        department = sanitize_text(request.form.get("department"), 120)
        semester = sanitize_text(request.form.get("semester"), 40)
        institution = sanitize_text(request.form.get("institution"), 150)

        if len(full_name) < 2:
            flash("Full name must be at least 2 characters.", "danger")
        elif phone and not is_valid_phone(phone):
            flash("Please enter a valid phone number.", "danger")
        else:
            execute("UPDATE users SET full_name = %s, phone = %s WHERE id = %s", (full_name, phone, current_user.id))
            execute(
                """
                UPDATE student_profiles
                SET department = %s, semester = %s, institution = %s
                WHERE user_id = %s
                """,
                (department, semester, institution, current_user.id),
            )
            flash("Profile updated successfully.", "success")
            return redirect(url_for("student.profile"))

    face_reg = query_one(
        "SELECT id, detection_confidence, registered_at FROM face_registrations WHERE user_id = %s AND is_active = 1 ORDER BY id DESC LIMIT 1",
        (current_user.id,),
    )
    return render_template("student/profile.html", face_reg=face_reg)


@student_bp.route("/student/settings", methods=["GET", "POST"])
@role_required("student")
def settings():
    if request.method == "POST":
        action = request.form.get("action")
        if action == "audio":
            audio_enabled = 1 if request.form.get("audio_enabled") == "on" else 0
            try:
                voice_speed = max(0.75, min(1.5, float(request.form.get("voice_speed", 1.0))))
                voice_volume = max(0.1, min(1.0, float(request.form.get("voice_volume", 0.9))))
            except ValueError:
                voice_speed, voice_volume = 1.0, 0.9
            execute(
                """
                UPDATE student_profiles
                SET audio_enabled = %s, voice_speed = %s, voice_volume = %s
                WHERE user_id = %s
                """,
                (audio_enabled, round(voice_speed, 2), round(voice_volume, 2), current_user.id),
            )
            flash("Audio & voice alert preferences saved.", "success")
            return redirect(url_for("student.settings"))
        elif action == "password":
            curr_pw = request.form.get("current_password") or ""
            new_pw = request.form.get("new_password") or ""
            conf_pw = request.form.get("confirm_password") or ""
            user_row = query_one("SELECT password_hash FROM users WHERE id = %s", (current_user.id,))
            if not check_password_hash(user_row["password_hash"], curr_pw):
                flash("Current password is incorrect.", "danger")
            else:
                ok, msg = validate_password_strength(new_pw)
                if not ok:
                    flash(msg, "danger")
                elif new_pw != conf_pw:
                    flash("New passwords do not match.", "danger")
                else:
                    execute("UPDATE users SET password_hash = %s WHERE id = %s", (generate_password_hash(new_pw), current_user.id))
                    flash("Password changed successfully.", "success")
                    return redirect(url_for("student.settings"))

    return render_template("student/settings.html", audio_inventory=get_audio_inventory())


@student_bp.route("/api/media/face/<int:user_id>")
def serve_face_image(user_id):
    """Serve private face image ONLY to the owning student or an authenticated admin."""
    if not current_user.is_authenticated:
        abort(401)
    if current_user.role != "admin" and current_user.id != user_id:
        abort(403)
    reg = query_one(
        "SELECT image_filename FROM face_registrations WHERE user_id = %s AND is_active = 1 ORDER BY id DESC LIMIT 1",
        (user_id,),
    )
    if not reg or not (Config.FACES_DIR / reg["image_filename"]).exists():
        abort(404)
    return send_from_directory(Config.FACES_DIR, reg["image_filename"])
