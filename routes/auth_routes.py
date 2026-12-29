import secrets
from datetime import datetime, timedelta

from flask import (
    Blueprint,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_login import current_user, login_required, login_user, logout_user
from werkzeug.security import check_password_hash, generate_password_hash

from database.db import db_cursor, execute, get_setting_float, query_one, test_db_connection
from models_auth import User
from services.ai_proctor import ai_engine
from services.security import (
    decode_base64_image,
    is_valid_email,
    is_valid_phone,
    sanitize_text,
    validate_password_strength,
)
from services.voice_alerts import get_audio_inventory

auth_bp = Blueprint("auth", __name__)


def _generate_unique_student_code(cur) -> str:
    year = datetime.now().year
    for _ in range(25):
        rand_num = secrets.randbelow(8999) + 1000
        code = f"STU-{year}-{rand_num}"
        cur.execute("SELECT 1 FROM student_profiles WHERE student_code = %s", (code,))
        if not cur.fetchone():
            return code
    return f"STU-{year}-{secrets.token_hex(3).upper()}"


@auth_bp.route("/")
def index():
    stats = {
        "total_students": 0,
        "total_exams": 0,
        "total_attempts": 0,
        "total_subjects": 0,
        "integrity_rate": 100.0,
    }
    try:
        s_row = query_one("SELECT COUNT(*) AS cnt FROM users WHERE role = 'student'")
        e_row = query_one("SELECT COUNT(*) AS cnt FROM examinations WHERE is_published = 1")
        sub_row = query_one("SELECT COUNT(*) AS cnt FROM subjects")
        a_row = query_one("SELECT COUNT(*) AS cnt FROM exam_attempts")
        flagged_row = query_one(
            "SELECT COUNT(*) AS cnt FROM exam_attempts WHERE status IN ('flagged_for_review', 'terminated')"
        )
        total_attempts = a_row["cnt"] if a_row else 0
        flagged = flagged_row["cnt"] if flagged_row else 0
        integrity = 100.0 if total_attempts == 0 else round(((total_attempts - flagged) / total_attempts) * 100.0, 1)
        stats = {
            "total_students": s_row["cnt"] if s_row else 0,
            "total_exams": e_row["cnt"] if e_row else 0,
            "total_attempts": total_attempts,
            "total_subjects": sub_row["cnt"] if sub_row else 0,
            "integrity_rate": integrity,
        }
    except Exception:
        pass
    return render_template("index.html", stats=stats)


@auth_bp.route("/api/health")
def api_health():
    db_ok, db_msg = test_db_connection()
    return jsonify({
        "ok": db_ok,
        "database": {"connected": db_ok, "message": db_msg},
        "ai": ai_engine.status(),
        "audio_files_ready": sum(1 for v in get_audio_inventory().values() if v["exists"]),
        "audio_files_total": 7,
    })


@auth_bp.route("/api/stats/public")
def api_public_stats():
    try:
        students = query_one("SELECT COUNT(*) AS cnt FROM users WHERE role = 'student'")["cnt"]
        exams = query_one("SELECT COUNT(*) AS cnt FROM examinations WHERE is_published = 1")["cnt"]
        subjects = query_one("SELECT COUNT(*) AS cnt FROM subjects")["cnt"]
        attempts = query_one("SELECT COUNT(*) AS cnt FROM exam_attempts")["cnt"]
        return jsonify({
            "ok": True,
            "students": students,
            "exams": exams,
            "subjects": subjects,
            "attempts": attempts,
        })
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("admin.dashboard" if current_user.role == "admin" else "student.dashboard"))

    if request.method == "POST":
        full_name = sanitize_text(request.form.get("full_name"), 150)
        email = sanitize_text(request.form.get("email"), 190).lower()
        phone = sanitize_text(request.form.get("phone"), 30)
        department = sanitize_text(request.form.get("department") or "Computer Science & Engineering", 120)
        semester = sanitize_text(request.form.get("semester") or "Final Year", 40)
        institution = sanitize_text(request.form.get("institution") or "Engineering College", 150)
        password = request.form.get("password") or ""
        confirm_password = request.form.get("confirm_password") or ""

        if len(full_name) < 2:
            flash("Please enter your full name (at least 2 characters).", "danger")
            return render_template("auth/register.html", form=request.form), 400
        if not is_valid_email(email):
            flash("Please provide a valid email address.", "danger")
            return render_template("auth/register.html", form=request.form), 400
        if not is_valid_phone(phone):
            flash("Please provide a valid phone number.", "danger")
            return render_template("auth/register.html", form=request.form), 400
        pw_ok, pw_msg = validate_password_strength(password)
        if not pw_ok:
            flash(pw_msg, "danger")
            return render_template("auth/register.html", form=request.form), 400
        if password != confirm_password:
            flash("Passwords do not match.", "danger")
            return render_template("auth/register.html", form=request.form), 400

        existing = query_one("SELECT id FROM users WHERE LOWER(email) = LOWER(%s)", (email,))
        if existing:
            flash("An account with this email address already exists. Please sign in.", "danger")
            return render_template("auth/register.html", form=request.form), 409

        pw_hash = generate_password_hash(password)
        with db_cursor(commit=True) as cur:
            cur.execute(
                """
                INSERT INTO users (email, password_hash, role, full_name, phone, is_active, last_login_at)
                VALUES (%s, %s, 'student', %s, %s, 1, NOW())
                """,
                (email, pw_hash, full_name, phone),
            )
            user_id = cur.lastrowid
            student_code = _generate_unique_student_code(cur)
            cur.execute(
                """
                INSERT INTO student_profiles (user_id, student_code, department, semester, institution)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (user_id, student_code, department, semester, institution),
            )

        user_obj = User.get_by_id(user_id)
        login_user(user_obj, remember=False)
        session.permanent = True
        flash(f"Account created! Your unique Student ID is {student_code}. Please complete face registration.", "success")
        return redirect(url_for("student.face_register"))

    return render_template("auth/register.html", form={})


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("admin.dashboard" if current_user.role == "admin" else "student.dashboard"))

    if request.method == "POST":
        identifier = sanitize_text(request.form.get("identifier"), 190)
        password = request.form.get("password") or ""
        remember = request.form.get("remember") == "on"

        if not identifier or not password:
            flash("Please enter your email/Student ID and password.", "danger")
            return render_template("auth/login.html", identifier=identifier), 400

        row = query_one(
            """
            SELECT u.*
            FROM users u
            LEFT JOIN student_profiles sp ON sp.user_id = u.id
            WHERE LOWER(u.email) = LOWER(%s) OR UPPER(sp.student_code) = UPPER(%s)
            LIMIT 1
            """,
            (identifier, identifier),
        )
        if not row or not check_password_hash(row["password_hash"], password):
            flash("Invalid email/Student ID or password.", "danger")
            return render_template("auth/login.html", identifier=identifier), 401

        if not row["is_active"]:
            flash("Your account has been deactivated. Please contact the administrator.", "warning")
            return render_template("auth/login.html", identifier=identifier), 403

        # Optional Face ID check if submitted from login Face ID panel
        face_image = (request.form.get("face_image") or "").strip()
        login_face_verified = False
        if row["role"] == "student" and face_image:
            reg = query_one(
                "SELECT embedding_json FROM face_registrations WHERE user_id = %s AND is_active = 1 ORDER BY id DESC LIMIT 1",
                (row["id"],),
            )
            if reg:
                threshold = get_setting_float("face_match_threshold", 0.363)
                try:
                    frame = decode_base64_image(face_image)
                    vres = ai_engine.verify_face(frame, reg["embedding_json"], threshold=threshold)
                except (ValueError, RuntimeError) as exc:
                    flash(f"Face ID check failed: {exc}", "danger")
                    return render_template("auth/login.html", identifier=identifier), 400
                if not vres.get("verified"):
                    flash(f"Face ID mismatch: {vres.get('message', 'Face does not match registered student.')}", "danger")
                    return render_template("auth/login.html", identifier=identifier), 401
                login_face_verified = True

        execute("UPDATE users SET last_login_at = NOW() WHERE id = %s", (row["id"],))
        user_obj = User.get_by_id(row["id"])
        login_user(user_obj, remember=remember)
        session.permanent = True
        session["login_face_verified"] = login_face_verified

        next_url = request.args.get("next") or ""
        if next_url.startswith("/") and not next_url.startswith("//"):
            return redirect(next_url)

        if user_obj.role == "admin":
            flash(f"Welcome back, {user_obj.full_name}.", "success")
            return redirect(url_for("admin.dashboard"))
        flash(f"Welcome back, {user_obj.full_name}!", "success")
        return redirect(url_for("student.dashboard"))

    return render_template("auth/login.html", identifier="")


@auth_bp.route("/api/auth/face-login", methods=["POST"])
def api_face_login():
    """Authenticate student with Email/Student ID + Password + live Face ID verification."""
    data = request.get_json(silent=True) or {}
    identifier = sanitize_text(data.get("identifier"), 190)
    password = data.get("password") or ""
    remember = bool(data.get("remember", False))
    image_data = data.get("image")

    if not identifier or not password:
        return jsonify({"ok": False, "error": "Email/Student ID and password are required."}), 400

    row = query_one(
        """
        SELECT u.*
        FROM users u
        LEFT JOIN student_profiles sp ON sp.user_id = u.id
        WHERE LOWER(u.email) = LOWER(%s) OR UPPER(sp.student_code) = UPPER(%s)
        LIMIT 1
        """,
        (identifier, identifier),
    )
    if not row or not check_password_hash(row["password_hash"], password):
        return jsonify({"ok": False, "error": "Invalid email/Student ID or password."}), 401

    if not row["is_active"]:
        return jsonify({"ok": False, "error": "Your account has been deactivated."}), 403

    login_face_verified = False
    similarity = None

    if row["role"] == "student":
        reg = query_one(
            "SELECT embedding_json FROM face_registrations WHERE user_id = %s AND is_active = 1 ORDER BY id DESC LIMIT 1",
            (row["id"],),
        )
        if reg:
            if not image_data:
                return jsonify({"ok": False, "status": "image_required", "error": "Please capture your Face ID to sign in."}), 400
            threshold = get_setting_float("face_match_threshold", 0.363)
            try:
                frame = decode_base64_image(image_data)
                vres = ai_engine.verify_face(frame, reg["embedding_json"], threshold=threshold)
            except ValueError as exc:
                return jsonify({"ok": False, "status": "invalid_image", "error": str(exc)}), 400
            except RuntimeError as exc:
                return jsonify({"ok": False, "status": "model_unavailable", "error": str(exc)}), 503

            similarity = vres.get("similarity")
            if not vres.get("verified"):
                return jsonify({
                    "ok": False,
                    "verified": False,
                    "status": vres.get("status", "mismatch"),
                    "similarity": similarity,
                    "error": vres.get("message", "Face verification failed."),
                    "voice_file": "face_mismatch.mp3" if vres.get("status") == "mismatch" else "face_missing.mp3",
                }), 401
            login_face_verified = True

    execute("UPDATE users SET last_login_at = NOW() WHERE id = %s", (row["id"],))
    user_obj = User.get_by_id(row["id"])
    login_user(user_obj, remember=remember)
    session.permanent = True
    session["login_face_verified"] = login_face_verified
    if similarity is not None:
        session["login_face_similarity"] = similarity

    if user_obj.role == "admin":
        redirect_url = url_for("admin.dashboard")
    elif not user_obj.has_face_registered:
        redirect_url = url_for("student.face_register")
    else:
        redirect_url = url_for("student.dashboard")

    return jsonify({
        "ok": True,
        "verified": login_face_verified,
        "similarity": similarity,
        "redirect_url": redirect_url,
    })


@auth_bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    reset_link = None
    if request.method == "POST":
        email = sanitize_text(request.form.get("email"), 190).lower()
        if not is_valid_email(email):
            flash("Please enter a valid email address.", "danger")
            return render_template("auth/forgot_password.html", reset_link=None), 400

        user = query_one("SELECT id, full_name FROM users WHERE LOWER(email) = LOWER(%s)", (email,))
        if user:
            token = secrets.token_urlsafe(32)
            expires = (datetime.now() + timedelta(minutes=30)).strftime("%Y-%m-%d %H:%M:%S")
            execute(
                "UPDATE users SET reset_token = %s, reset_token_expires_at = %s WHERE id = %s",
                (token, expires, user["id"]),
            )
            # In local academic demo without SMTP configured, show the single-use reset link cleanly.
            reset_link = url_for("auth.reset_password", token=token, _external=True)
            flash("Password reset link generated (valid for 30 minutes). In production this is emailed to your inbox.", "info")
        else:
            flash("If an account matches that email, a reset link has been generated.", "info")

    return render_template("auth/forgot_password.html", reset_link=reset_link)


@auth_bp.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    user = query_one(
        """
        SELECT id, email, full_name
        FROM users
        WHERE reset_token = %s AND reset_token_expires_at > NOW()
        """,
        (token,),
    )
    if not user:
        flash("This password reset link is invalid or has expired.", "danger")
        return redirect(url_for("auth.forgot_password"))

    if request.method == "POST":
        password = request.form.get("password") or ""
        confirm = request.form.get("confirm_password") or ""
        pw_ok, pw_msg = validate_password_strength(password)
        if not pw_ok:
            flash(pw_msg, "danger")
            return render_template("auth/reset_password.html", token=token, email=user["email"]), 400
        if password != confirm:
            flash("Passwords do not match.", "danger")
            return render_template("auth/reset_password.html", token=token, email=user["email"]), 400

        execute(
            """
            UPDATE users
            SET password_hash = %s, reset_token = NULL, reset_token_expires_at = NULL
            WHERE id = %s
            """,
            (generate_password_hash(password), user["id"]),
        )
        flash("Password updated successfully. You can now sign in.", "success")
        return redirect(url_for("auth.login"))

    return render_template("auth/reset_password.html", token=token, email=user["email"])


@auth_bp.route("/logout", methods=["POST", "GET"])
@login_required
def logout():
    logout_user()
    session.clear()
    flash("You have been signed out securely.", "info")
    return redirect(url_for("auth.login"))
