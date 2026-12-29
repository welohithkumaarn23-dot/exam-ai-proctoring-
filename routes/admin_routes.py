import csv
import io
import json
from datetime import datetime

from flask import (
    Blueprint,
    Response,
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
from database.db import (
    db_cursor,
    execute,
    get_system_settings,
    log_admin_activity,
    query_all,
    query_one,
)
from services.ai_proctor import ai_engine
from services.security import role_required, sanitize_text, validate_password_strength

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


@admin_bp.route("/dashboard")
@role_required("admin")
def dashboard():
    stats = {
        "total_students": query_one("SELECT COUNT(*) AS c FROM users WHERE role = 'student'")["c"],
        "active_students": query_one("SELECT COUNT(*) AS c FROM users WHERE role = 'student' AND is_active = 1")["c"],
        "total_exams": query_one("SELECT COUNT(*) AS c FROM examinations")["c"],
        "ongoing_exams": query_one("SELECT COUNT(*) AS c FROM exam_attempts WHERE status IN ('in_progress', 'flagged_for_review')")["c"],
        "completed_exams": query_one("SELECT COUNT(*) AS c FROM exam_attempts WHERE status IN ('submitted', 'auto_submitted', 'terminated')")["c"],
        "total_violations": query_one("SELECT COUNT(*) AS c FROM proctoring_violations")["c"],
    }
    by_type = query_all(
        """
        SELECT violation_type, COUNT(*) AS cnt
        FROM proctoring_violations
        GROUP BY violation_type
        ORDER BY cnt DESC
        """
    )
    by_subject = query_all(
        """
        SELECT s.name AS subject_name,
               COUNT(er.id) AS attempts,
               COALESCE(ROUND(AVG(er.percentage), 1), 0) AS avg_score
        FROM subjects s
        LEFT JOIN examinations e ON e.subject_id = s.id
        LEFT JOIN exam_results er ON er.examination_id = e.id
        GROUP BY s.id, s.name
        ORDER BY s.name ASC
        """
    )
    recent_violations = query_all(
        """
        SELECT pv.*, u.full_name AS student_name, sp.student_code, e.title AS exam_title
        FROM proctoring_violations pv
        JOIN users u ON u.id = pv.student_id
        LEFT JOIN student_profiles sp ON sp.user_id = u.id
        JOIN examinations e ON e.id = pv.examination_id
        ORDER BY pv.occurred_at DESC
        LIMIT 8
        """
    )
    ongoing = query_all(
        """
        SELECT ea.*, u.full_name AS student_name, sp.student_code, e.title AS exam_title
        FROM exam_attempts ea
        JOIN users u ON u.id = ea.student_id
        LEFT JOIN student_profiles sp ON sp.user_id = u.id
        JOIN examinations e ON e.id = ea.examination_id
        WHERE ea.status IN ('in_progress', 'flagged_for_review')
        ORDER BY ea.last_heartbeat_at DESC
        LIMIT 6
        """
    )
    return render_template(
        "admin/dashboard.html",
        stats=stats,
        by_type=by_type,
        by_subject=by_subject,
        recent_violations=recent_violations,
        ongoing=ongoing,
        ai_status=ai_engine.status(),
    )


# ==================== STUDENT MANAGEMENT ====================
@admin_bp.route("/students")
@role_required("admin")
def students():
    q = sanitize_text(request.args.get("q", ""), 100)
    status = request.args.get("status", "all")

    sql = """
        SELECT u.id, u.full_name, u.email, u.phone, u.is_active, u.last_login_at, u.created_at,
               sp.student_code, sp.department, sp.semester, sp.institution,
               EXISTS(SELECT 1 FROM face_registrations fr WHERE fr.user_id = u.id AND fr.is_active = 1) AS has_face,
               (SELECT COUNT(*) FROM exam_attempts ea WHERE ea.student_id = u.id) AS attempt_count,
               (SELECT COUNT(*) FROM proctoring_violations pv WHERE pv.student_id = u.id) AS violation_count
        FROM users u
        LEFT JOIN student_profiles sp ON sp.user_id = u.id
        WHERE u.role = 'student'
    """
    params = []
    if q:
        sql += " AND (u.full_name LIKE %s OR u.email LIKE %s OR sp.student_code LIKE %s)"
        like = f"%{q}%"
        params.extend([like, like, like])
    if status == "active":
        sql += " AND u.is_active = 1"
    elif status == "inactive":
        sql += " AND u.is_active = 0"
    elif status == "no_face":
        sql += " AND NOT EXISTS(SELECT 1 FROM face_registrations fr WHERE fr.user_id = u.id AND fr.is_active = 1)"

    sql += " ORDER BY u.created_at DESC"
    rows = query_all(sql, params)
    return render_template("admin/students.html", students=rows, q=q, status=status)


@admin_bp.route("/students/<int:user_id>")
@role_required("admin")
def student_detail(user_id):
    student = query_one(
        """
        SELECT u.*, sp.student_code, sp.department, sp.semester, sp.institution,
               fr.detection_confidence, fr.registered_at AS face_registered_at
        FROM users u
        LEFT JOIN student_profiles sp ON sp.user_id = u.id
        LEFT JOIN face_registrations fr ON fr.user_id = u.id AND fr.is_active = 1
        WHERE u.id = %s AND u.role = 'student'
        ORDER BY fr.id DESC LIMIT 1
        """,
        (user_id,),
    )
    if not student:
        abort(404)
    attempts = query_all(
        """
        SELECT ea.*, e.title AS exam_title, er.percentage, er.marks_obtained, er.total_marks, er.result_status
        FROM exam_attempts ea
        JOIN examinations e ON e.id = ea.examination_id
        LEFT JOIN exam_results er ON er.attempt_id = ea.id
        WHERE ea.student_id = %s
        ORDER BY ea.created_at DESC
        """,
        (user_id,),
    )
    violations = query_all(
        """
        SELECT pv.*, e.title AS exam_title
        FROM proctoring_violations pv
        JOIN examinations e ON e.id = pv.examination_id
        WHERE pv.student_id = %s
        ORDER BY pv.occurred_at DESC
        """,
        (user_id,),
    )
    return render_template("admin/student_detail.html", student=student, attempts=attempts, violations=violations)


@admin_bp.route("/students/<int:user_id>/toggle", methods=["POST"])
@role_required("admin")
def toggle_student(user_id):
    st = query_one("SELECT id, full_name, is_active FROM users WHERE id = %s AND role = 'student'", (user_id,))
    if not st:
        abort(404)
    new_val = 0 if st["is_active"] else 1
    execute("UPDATE users SET is_active = %s WHERE id = %s", (new_val, user_id))
    log_admin_activity(
        current_user.id,
        "STUDENT_STATUS_TOGGLED",
        "users",
        user_id,
        f"Set {st['full_name']} active={bool(new_val)}",
        request.remote_addr,
    )
    flash(f"Student account {'activated' if new_val else 'deactivated'}.", "success")
    return redirect(request.referrer or url_for("admin.students"))


# ==================== SUBJECT MANAGEMENT ====================
@admin_bp.route("/subjects", methods=["GET", "POST"])
@role_required("admin")
def subjects():
    if request.method == "POST":
        action = request.form.get("action", "create")
        if action == "create":
            name = sanitize_text(request.form.get("name"), 120)
            code = sanitize_text(request.form.get("code"), 30).upper()
            description = sanitize_text(request.form.get("description"), 500)
            if not name or not code:
                flash("Subject name and code are required.", "danger")
            else:
                try:
                    sid = execute(
                        "INSERT INTO subjects (name, code, description, created_by) VALUES (%s, %s, %s, %s)",
                        (name, code, description, current_user.id),
                    )
                    log_admin_activity(current_user.id, "SUBJECT_CREATED", "subjects", sid, f"Created {code} - {name}", request.remote_addr)
                    flash("Subject added successfully.", "success")
                except Exception as exc:
                    flash(f"Could not create subject (duplicate name or code?): {exc}", "danger")
        elif action == "edit":
            sid = request.form.get("id")
            name = sanitize_text(request.form.get("name"), 120)
            code = sanitize_text(request.form.get("code"), 30).upper()
            description = sanitize_text(request.form.get("description"), 500)
            if sid and name and code:
                execute("UPDATE subjects SET name = %s, code = %s, description = %s WHERE id = %s", (name, code, description, sid))
                log_admin_activity(current_user.id, "SUBJECT_UPDATED", "subjects", sid, f"Updated {code} - {name}", request.remote_addr)
                flash("Subject updated.", "success")
        elif action == "delete":
            sid = request.form.get("id")
            exam_cnt = query_one("SELECT COUNT(*) AS c FROM examinations WHERE subject_id = %s", (sid,))["c"]
            if exam_cnt > 0:
                flash("Cannot delete a subject that still has examinations assigned.", "warning")
            else:
                execute("DELETE FROM subjects WHERE id = %s", (sid,))
                log_admin_activity(current_user.id, "SUBJECT_DELETED", "subjects", sid, "Deleted subject", request.remote_addr)
                flash("Subject deleted.", "info")
        return redirect(url_for("admin.subjects"))

    rows = query_all(
        """
        SELECT s.*, (SELECT COUNT(*) FROM examinations e WHERE e.subject_id = s.id) AS exam_count
        FROM subjects s
        ORDER BY s.name ASC
        """
    )
    return render_template("admin/subjects.html", subjects=rows)


# ==================== EXAMINATION MANAGEMENT ====================
@admin_bp.route("/exams", methods=["GET", "POST"])
@role_required("admin")
def exams():
    if request.method == "POST":
        action = request.form.get("action", "create")
        if action == "create":
            subject_id = request.form.get("subject_id")
            title = sanitize_text(request.form.get("title"), 180)
            description = sanitize_text(request.form.get("description"), 800)
            exam_date = request.form.get("exam_date", "").replace("T", " ")
            if len(exam_date) == 16:
                exam_date += ":00"
            duration = max(1, int(request.form.get("duration_minutes") or 30))
            total_marks = max(1, int(request.form.get("total_marks") or 100))
            passing_pct = max(1.0, min(100.0, float(request.form.get("passing_percentage") or 40)))
            threshold = max(1, int(request.form.get("violation_threshold") or 3))
            is_pub = 1 if request.form.get("is_published") == "on" else 0
            if not subject_id or not title or not exam_date:
                flash("Subject, title, and examination date are required.", "danger")
            else:
                eid = execute(
                    """
                    INSERT INTO examinations
                      (subject_id, title, description, exam_date, duration_minutes, total_marks,
                       passing_percentage, violation_threshold, is_published, created_by)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (subject_id, title, description, exam_date, duration, total_marks, passing_pct, threshold, is_pub, current_user.id),
                )
                log_admin_activity(current_user.id, "EXAM_CREATED", "examinations", eid, f"Created exam '{title}'", request.remote_addr)
                flash("Examination created successfully.", "success")
        elif action == "edit":
            eid = request.form.get("id")
            subject_id = request.form.get("subject_id")
            title = sanitize_text(request.form.get("title"), 180)
            description = sanitize_text(request.form.get("description"), 800)
            exam_date = request.form.get("exam_date", "").replace("T", " ")
            if len(exam_date) == 16:
                exam_date += ":00"
            duration = max(1, int(request.form.get("duration_minutes") or 30))
            total_marks = max(1, int(request.form.get("total_marks") or 100))
            passing_pct = max(1.0, min(100.0, float(request.form.get("passing_percentage") or 40)))
            threshold = max(1, int(request.form.get("violation_threshold") or 3))
            execute(
                """
                UPDATE examinations
                SET subject_id=%s, title=%s, description=%s, exam_date=%s,
                    duration_minutes=%s, total_marks=%s, passing_percentage=%s, violation_threshold=%s
                WHERE id=%s
                """,
                (subject_id, title, description, exam_date, duration, total_marks, passing_pct, threshold, eid),
            )
            log_admin_activity(current_user.id, "EXAM_UPDATED", "examinations", eid, f"Updated exam '{title}'", request.remote_addr)
            flash("Examination updated.", "success")
        elif action == "toggle_publish":
            eid = request.form.get("id")
            ex = query_one("SELECT title, is_published FROM examinations WHERE id = %s", (eid,))
            if ex:
                nv = 0 if ex["is_published"] else 1
                execute("UPDATE examinations SET is_published = %s WHERE id = %s", (nv, eid))
                log_admin_activity(current_user.id, "EXAM_PUBLISH_TOGGLED", "examinations", eid, f"{ex['title']} published={bool(nv)}", request.remote_addr)
                flash(f"Examination {'published' if nv else 'unpublished'}.", "success")
        elif action == "delete":
            eid = request.form.get("id")
            execute("DELETE FROM examinations WHERE id = %s", (eid,))
            log_admin_activity(current_user.id, "EXAM_DELETED", "examinations", eid, "Deleted examination", request.remote_addr)
            flash("Examination deleted.", "info")
        return redirect(url_for("admin.exams"))

    exam_rows = query_all(
        """
        SELECT e.*, s.name AS subject_name, s.code AS subject_code,
               (SELECT COUNT(*) FROM questions q WHERE q.examination_id = e.id) AS question_count,
               (SELECT COUNT(*) FROM exam_attempts ea WHERE ea.examination_id = e.id) AS attempt_count
        FROM examinations e
        JOIN subjects s ON s.id = e.subject_id
        ORDER BY e.created_at DESC
        """
    )
    subjects_list = query_all("SELECT id, name, code FROM subjects ORDER BY name ASC")
    return render_template("admin/exams.html", exams=exam_rows, subjects=subjects_list)


# ==================== QUESTION MANAGEMENT ====================
@admin_bp.route("/questions", methods=["GET", "POST"])
@role_required("admin")
def questions():
    exams_list = query_all("SELECT e.id, e.title, s.code AS subject_code FROM examinations e JOIN subjects s ON s.id = e.subject_id ORDER BY e.created_at DESC")
    selected_exam_id = request.args.get("exam_id") or (str(exams_list[0]["id"]) if exams_list else "")

    if request.method == "POST":
        action = request.form.get("action", "create")
        exam_id = request.form.get("examination_id") or selected_exam_id

        if action == "create":
            q_text = sanitize_text(request.form.get("question_text"), 1500)
            marks = max(1, int(request.form.get("marks") or 1))
            correct_label = request.form.get("correct_option", "A")
            opts = {lbl: sanitize_text(request.form.get(f"option_{lbl}"), 500) for lbl in ("A", "B", "C", "D")}
            if not q_text or not all(opts.values()):
                flash("Question text and all four options (A-D) are required.", "danger")
            else:
                with db_cursor(commit=True) as cur:
                    cur.execute("SELECT COALESCE(MAX(order_index), 0) + 1 AS next_idx FROM questions WHERE examination_id = %s", (exam_id,))
                    next_idx = cur.fetchone()["next_idx"]
                    cur.execute(
                        "INSERT INTO questions (examination_id, question_text, marks, order_index) VALUES (%s, %s, %s, %s)",
                        (exam_id, q_text, marks, next_idx),
                    )
                    qid = cur.lastrowid
                    for lbl in ("A", "B", "C", "D"):
                        cur.execute(
                            "INSERT INTO options (question_id, option_label, option_text, is_correct) VALUES (%s, %s, %s, %s)",
                            (qid, lbl, opts[lbl], 1 if lbl == correct_label else 0),
                        )
                    # Keep exam total_marks aligned
                    cur.execute("UPDATE examinations SET total_marks = (SELECT COALESCE(SUM(marks), 0) FROM questions WHERE examination_id = %s) WHERE id = %s", (exam_id, exam_id))
                log_admin_activity(current_user.id, "QUESTION_CREATED", "questions", qid, f"Added question to exam {exam_id}", request.remote_addr)
                flash("Question added successfully.", "success")
        elif action == "edit":
            qid = request.form.get("id")
            q_text = sanitize_text(request.form.get("question_text"), 1500)
            marks = max(1, int(request.form.get("marks") or 1))
            correct_label = request.form.get("correct_option", "A")
            opts = {lbl: sanitize_text(request.form.get(f"option_{lbl}"), 500) for lbl in ("A", "B", "C", "D")}
            if qid and q_text and all(opts.values()):
                with db_cursor(commit=True) as cur:
                    cur.execute("UPDATE questions SET question_text = %s, marks = %s WHERE id = %s", (q_text, marks, qid))
                    for lbl in ("A", "B", "C", "D"):
                        cur.execute(
                            "UPDATE options SET option_text = %s, is_correct = %s WHERE question_id = %s AND option_label = %s",
                            (opts[lbl], 1 if lbl == correct_label else 0, qid, lbl),
                        )
                    cur.execute("SELECT examination_id FROM questions WHERE id = %s", (qid,))
                    ex_row = cur.fetchone()
                    if ex_row:
                        exam_id = ex_row["examination_id"]
                        cur.execute("UPDATE examinations SET total_marks = (SELECT COALESCE(SUM(marks), 0) FROM questions WHERE examination_id = %s) WHERE id = %s", (exam_id, exam_id))
                flash("Question updated.", "success")
        elif action == "delete":
            qid = request.form.get("id")
            q_row = query_one("SELECT examination_id FROM questions WHERE id = %s", (qid,))
            if q_row:
                exam_id = q_row["examination_id"]
                execute("DELETE FROM questions WHERE id = %s", (qid,))
                execute("UPDATE examinations SET total_marks = (SELECT COALESCE(SUM(marks), 0) FROM questions WHERE examination_id = %s) WHERE id = %s", (exam_id, exam_id))
                log_admin_activity(current_user.id, "QUESTION_DELETED", "questions", qid, "Deleted question", request.remote_addr)
                flash("Question deleted.", "info")
        elif action == "import_csv":
            csv_file = request.files.get("csv_file")
            if not csv_file or not csv_file.filename.endswith(".csv"):
                flash("Please upload a valid .csv file.", "danger")
            else:
                try:
                    stream = io.StringIO(csv_file.read().decode("utf-8-sig"))
                    reader = csv.DictReader(stream)
                    added = 0
                    with db_cursor(commit=True) as cur:
                        cur.execute("SELECT COALESCE(MAX(order_index), 0) AS idx FROM questions WHERE examination_id = %s", (exam_id,))
                        idx = cur.fetchone()["idx"]
                        for row in reader:
                            qt = sanitize_text(row.get("question_text", ""), 1500)
                            a = sanitize_text(row.get("option_a", ""), 500)
                            b = sanitize_text(row.get("option_b", ""), 500)
                            c = sanitize_text(row.get("option_c", ""), 500)
                            d = sanitize_text(row.get("option_d", ""), 500)
                            corr = sanitize_text(row.get("correct_option", "A"), 1).upper()
                            marks = max(1, int(row.get("marks") or 1))
                            if not qt or not all([a, b, c, d]) or corr not in ("A", "B", "C", "D"):
                                continue
                            idx += 1
                            cur.execute(
                                "INSERT INTO questions (examination_id, question_text, marks, order_index) VALUES (%s, %s, %s, %s)",
                                (exam_id, qt, marks, idx),
                            )
                            qid = cur.lastrowid
                            for lbl, txt in (("A", a), ("B", b), ("C", c), ("D", d)):
                                cur.execute(
                                    "INSERT INTO options (question_id, option_label, option_text, is_correct) VALUES (%s, %s, %s, %s)",
                                    (qid, lbl, txt, 1 if lbl == corr else 0),
                                )
                            added += 1
                        cur.execute("UPDATE examinations SET total_marks = (SELECT COALESCE(SUM(marks), 0) FROM questions WHERE examination_id = %s) WHERE id = %s", (exam_id, exam_id))
                    log_admin_activity(current_user.id, "QUESTIONS_IMPORTED", "examinations", exam_id, f"Imported {added} questions via CSV", request.remote_addr)
                    flash(f"Successfully imported {added} questions from CSV.", "success")
                except Exception as exc:
                    flash(f"CSV import failed: {exc}", "danger")
        return redirect(url_for("admin.questions", exam_id=exam_id))

    q_list = []
    if selected_exam_id and selected_exam_id.isdigit():
        raw_qs = query_all("SELECT * FROM questions WHERE examination_id = %s ORDER BY order_index ASC, id ASC", (int(selected_exam_id),))
        for q in raw_qs:
            opts = query_all("SELECT option_label, option_text, is_correct FROM options WHERE question_id = %s ORDER BY option_label ASC", (q["id"],))
            q["options"] = opts
            q["correct_label"] = next((o["option_label"] for o in opts if o["is_correct"]), "A")
            q_list.append(q)

    return render_template("admin/questions.html", exams=exams_list, selected_exam_id=selected_exam_id, questions=q_list)


# ==================== LIVE MONITORING ====================
@admin_bp.route("/live-monitoring")
@role_required("admin")
def live_monitoring():
    attempts = query_all(
        """
        SELECT ea.*, u.full_name AS student_name, u.email AS student_email,
               sp.student_code, e.title AS exam_title, e.duration_minutes,
               s.name AS subject_name
        FROM exam_attempts ea
        JOIN users u ON u.id = ea.student_id
        LEFT JOIN student_profiles sp ON sp.user_id = u.id
        JOIN examinations e ON e.id = ea.examination_id
        JOIN subjects s ON s.id = e.subject_id
        WHERE ea.status IN ('verified', 'in_progress', 'flagged_for_review')
        ORDER BY FIELD(ea.status, 'flagged_for_review', 'in_progress', 'verified'), ea.last_heartbeat_at DESC
        """
    )
    recent_violations = query_all(
        """
        SELECT pv.*, u.full_name AS student_name, sp.student_code, e.title AS exam_title
        FROM proctoring_violations pv
        JOIN users u ON u.id = pv.student_id
        LEFT JOIN student_profiles sp ON sp.user_id = u.id
        JOIN examinations e ON e.id = pv.examination_id
        ORDER BY pv.occurred_at DESC
        LIMIT 25
        """
    )
    return render_template("admin/live_monitoring.html", attempts=attempts, recent_violations=recent_violations)


@admin_bp.route("/api/attempts/<int:attempt_id>/review", methods=["POST"])
@role_required("admin", json_response=True)
def api_review_attempt(attempt_id):
    data = request.get_json(silent=True) or {}
    decision = sanitize_text(data.get("decision"), 30)
    notes = sanitize_text(data.get("notes", ""), 500)
    if decision not in ("cleared", "flagged", "terminated"):
        return jsonify({"ok": False, "error": "Invalid decision."}), 400

    attempt = query_one("SELECT * FROM exam_attempts WHERE id = %s", (attempt_id,))
    if not attempt:
        return jsonify({"ok": False, "error": "Attempt not found."}), 404

    new_status = attempt["status"]
    if decision == "terminated":
        new_status = "terminated"
        execute("UPDATE exam_results SET result_status = 'disqualified' WHERE attempt_id = %s", (attempt_id,))
    elif decision == "cleared" and attempt["status"] == "flagged_for_review":
        new_status = "in_progress" if attempt["submitted_at"] is None else "submitted"
        ex = query_one("SELECT passing_percentage FROM examinations WHERE id = %s", (attempt["examination_id"],))
        res = query_one("SELECT percentage FROM exam_results WHERE attempt_id = %s", (attempt_id,))
        if res and ex:
            execute(
                "UPDATE exam_results SET result_status = %s WHERE attempt_id = %s",
                ("pass" if float(res["percentage"]) >= float(ex["passing_percentage"]) else "fail", attempt_id),
            )
    elif decision == "flagged":
        new_status = "flagged_for_review"
        execute("UPDATE exam_results SET result_status = 'under_review' WHERE attempt_id = %s", (attempt_id,))

    execute(
        """
        UPDATE exam_attempts
        SET status = %s, admin_review_status = %s, admin_review_notes = %s
        WHERE id = %s
        """,
        (new_status, decision, notes, attempt_id),
    )
    log_admin_activity(current_user.id, "ATTEMPT_REVIEWED", "exam_attempts", attempt_id, f"Decision: {decision} | {notes}", request.remote_addr)
    return jsonify({"ok": True, "attempt_id": attempt_id, "status": new_status, "decision": decision})


# ==================== VIOLATION REPORTS ====================
@admin_bp.route("/violations")
@role_required("admin")
def violations():
    v_type = request.args.get("type", "")
    severity = request.args.get("severity", "")
    review = request.args.get("review", "")
    q = sanitize_text(request.args.get("q", ""), 100)

    sql = """
        SELECT pv.*, u.full_name AS student_name, sp.student_code,
               e.title AS exam_title, ea.status AS attempt_status, ea.violation_count AS attempt_violations
        FROM proctoring_violations pv
        JOIN users u ON u.id = pv.student_id
        LEFT JOIN student_profiles sp ON sp.user_id = u.id
        JOIN examinations e ON e.id = pv.examination_id
        JOIN exam_attempts ea ON ea.id = pv.attempt_id
        WHERE 1=1
    """
    params = []
    if v_type:
        sql += " AND pv.violation_type = %s"
        params.append(v_type)
    if severity:
        sql += " AND pv.severity = %s"
        params.append(severity)
    if review:
        sql += " AND pv.review_status = %s"
        params.append(review)
    if q:
        sql += " AND (u.full_name LIKE %s OR sp.student_code LIKE %s OR e.title LIKE %s)"
        like = f"%{q}%"
        params.extend([like, like, like])
    sql += " ORDER BY pv.occurred_at DESC LIMIT 200"

    rows = query_all(sql, params)
    return render_template("admin/violations.html", violations=rows, v_type=v_type, severity=severity, review=review, q=q)


@admin_bp.route("/violations/<int:violation_id>/review", methods=["POST"])
@role_required("admin")
def review_violation(violation_id):
    status = request.form.get("review_status", "confirmed_warning")
    notes = sanitize_text(request.form.get("review_notes", ""), 500)
    if status not in ("pending", "dismissed", "confirmed_warning", "flagged", "terminated"):
        flash("Invalid review status.", "danger")
        return redirect(url_for("admin.violations"))

    v = query_one("SELECT attempt_id FROM proctoring_violations WHERE id = %s", (violation_id,))
    if not v:
        abort(404)

    execute(
        """
        UPDATE proctoring_violations
        SET review_status = %s, review_notes = %s, reviewed_by = %s, reviewed_at = NOW()
        WHERE id = %s
        """,
        (status, notes, current_user.id, violation_id),
    )
    if status == "terminated":
        execute("UPDATE exam_attempts SET status = 'terminated', admin_review_status = 'terminated' WHERE id = %s", (v["attempt_id"],))
        execute("UPDATE exam_results SET result_status = 'disqualified' WHERE attempt_id = %s", (v["attempt_id"],))
    log_admin_activity(current_user.id, "VIOLATION_REVIEWED", "proctoring_violations", violation_id, f"Status: {status} | {notes}", request.remote_addr)
    flash("Violation review decision recorded.", "success")
    return redirect(request.referrer or url_for("admin.violations"))


@admin_bp.route("/media/evidence/<int:violation_id>")
@role_required("admin")
def serve_evidence(violation_id):
    v = query_one("SELECT evidence_filename FROM proctoring_violations WHERE id = %s", (violation_id,))
    if not v or not v["evidence_filename"]:
        abort(404)
    path = Config.EVIDENCE_DIR / v["evidence_filename"]
    if not path.exists():
        abort(404)
    return send_from_directory(Config.EVIDENCE_DIR, v["evidence_filename"])


# ==================== RESULTS & CSV EXPORT ====================
@admin_bp.route("/results")
@role_required("admin")
def results():
    q = sanitize_text(request.args.get("q", ""), 100)
    subject_id = request.args.get("subject_id", "")
    subjects_list = query_all("SELECT id, name, code FROM subjects ORDER BY name ASC")

    sql = """
        SELECT er.*, u.full_name AS student_name, u.email AS student_email,
               sp.student_code, e.title AS exam_title, s.name AS subject_name, s.code AS subject_code,
               ea.violation_count, ea.status AS attempt_status
        FROM exam_results er
        JOIN users u ON u.id = er.student_id
        LEFT JOIN student_profiles sp ON sp.user_id = u.id
        JOIN examinations e ON e.id = er.examination_id
        JOIN subjects s ON s.id = e.subject_id
        JOIN exam_attempts ea ON ea.id = er.attempt_id
        WHERE 1=1
    """
    params = []
    if q:
        sql += " AND (u.full_name LIKE %s OR sp.student_code LIKE %s OR e.title LIKE %s)"
        like = f"%{q}%"
        params.extend([like, like, like])
    if subject_id.isdigit():
        sql += " AND e.subject_id = %s"
        params.append(int(subject_id))
    sql += " ORDER BY er.evaluated_at DESC"

    rows = query_all(sql, params)
    return render_template("admin/results.html", results=rows, subjects=subjects_list, q=q, subject_id=subject_id)


@admin_bp.route("/results/export")
@role_required("admin")
def export_results_csv():
    subject_id = request.args.get("subject_id", "")
    sql = """
        SELECT sp.student_code, u.full_name, u.email, s.code AS subject_code, s.name AS subject_name,
               e.title AS exam_title, er.total_questions, er.correct_answers, er.incorrect_answers,
               er.marks_obtained, er.total_marks, er.percentage, er.result_status,
               ea.violation_count, ea.status AS attempt_status, er.evaluated_at
        FROM exam_results er
        JOIN users u ON u.id = er.student_id
        LEFT JOIN student_profiles sp ON sp.user_id = u.id
        JOIN examinations e ON e.id = er.examination_id
        JOIN subjects s ON s.id = e.subject_id
        JOIN exam_attempts ea ON ea.id = er.attempt_id
    """
    params = []
    if subject_id.isdigit():
        sql += " WHERE e.subject_id = %s"
        params.append(int(subject_id))
    sql += " ORDER BY er.evaluated_at DESC"
    rows = query_all(sql, params)

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "Student ID", "Student Name", "Email", "Subject Code", "Subject",
        "Examination", "Total Questions", "Correct", "Incorrect",
        "Marks Obtained", "Total Marks", "Percentage", "Result Status",
        "Violations", "Attempt Status", "Evaluated At",
    ])
    for r in rows:
        writer.writerow([
            r["student_code"], r["full_name"], r["email"], r["subject_code"], r["subject_name"],
            r["exam_title"], r["total_questions"], r["correct_answers"], r["incorrect_answers"],
            r["marks_obtained"], r["total_marks"], f"{float(r['percentage']):.2f}%", r["result_status"],
            r["violation_count"], r["attempt_status"], r["evaluated_at"],
        ])
    log_admin_activity(current_user.id, "RESULTS_EXPORTED_CSV", "exam_results", None, f"Exported {len(rows)} result rows", request.remote_addr)
    return Response(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=proctorai_results_report.csv"},
    )


# ==================== ANALYTICS ====================
@admin_bp.route("/analytics")
@role_required("admin")
def analytics():
    severity_dist = query_all("SELECT severity, COUNT(*) AS cnt FROM proctoring_violations GROUP BY severity")
    type_dist = query_all("SELECT violation_type, COUNT(*) AS cnt FROM proctoring_violations GROUP BY violation_type ORDER BY cnt DESC")
    subject_perf = query_all(
        """
        SELECT s.name AS subject_name,
               COUNT(er.id) AS total_results,
               COALESCE(ROUND(AVG(er.percentage), 1), 0) AS avg_score,
               COALESCE(SUM(CASE WHEN er.result_status = 'pass' THEN 1 ELSE 0 END), 0) AS pass_count
        FROM subjects s
        LEFT JOIN examinations e ON e.subject_id = s.id
        LEFT JOIN exam_results er ON er.examination_id = e.id
        GROUP BY s.id, s.name
        """
    )
    exam_flags = query_all(
        """
        SELECT e.title AS exam_title,
               COUNT(pv.id) AS violations
        FROM examinations e
        LEFT JOIN proctoring_violations pv ON pv.examination_id = e.id
        GROUP BY e.id, e.title
        ORDER BY violations DESC
        LIMIT 8
        """
    )
    result_dist = query_all("SELECT result_status, COUNT(*) AS cnt FROM exam_results GROUP BY result_status")
    return render_template(
        "admin/analytics.html",
        severity_dist=severity_dist,
        type_dist=type_dist,
        subject_perf=subject_perf,
        exam_flags=exam_flags,
        result_dist=result_dist,
    )


# ==================== SETTINGS & AUDIT LOGS ====================
@admin_bp.route("/settings", methods=["GET", "POST"])
@role_required("admin")
def settings():
    if request.method == "POST":
        action = request.form.get("action", "ai_settings")
        if action == "ai_settings":
            allowed_keys = list(Config.DEFAULT_SETTINGS.keys())
            for key in allowed_keys:
                if key == "save_violation_evidence":
                    val = "true" if request.form.get(key) == "on" else "false"
                else:
                    val = sanitize_text(request.form.get(key), 50)
                    if not val:
                        continue
                execute(
                    """
                    INSERT INTO system_settings (setting_key, setting_value, description, updated_by)
                    VALUES (%s, %s, %s, %s)
                    ON DUPLICATE KEY UPDATE setting_value = VALUES(setting_value), updated_by = VALUES(updated_by)
                    """,
                    (key, val, Config.DEFAULT_SETTINGS[key][1], current_user.id),
                )
            log_admin_activity(current_user.id, "SETTINGS_UPDATED", "system_settings", None, "Updated AI proctoring thresholds", request.remote_addr)
            flash("AI proctoring thresholds saved successfully.", "success")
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
                    log_admin_activity(current_user.id, "ADMIN_PASSWORD_CHANGED", "users", current_user.id, "Changed administrator password", request.remote_addr)
                    flash("Administrator password changed.", "success")
        return redirect(url_for("admin.settings"))

    current_settings = get_system_settings()
    logs = query_all(
        """
        SELECT l.*, u.full_name AS admin_name
        FROM admin_activity_logs l
        LEFT JOIN users u ON u.id = l.admin_id
        ORDER BY l.created_at DESC
        LIMIT 30
        """
    )
    return render_template(
        "admin/settings.html",
        settings=current_settings,
        setting_meta=Config.DEFAULT_SETTINGS,
        logs=logs,
        ai_status=ai_engine.status(),
    )
