import base64
import html
import re
import secrets
from functools import wraps

import cv2
import numpy as np
from flask import abort, jsonify, redirect, request, session, url_for
from flask_login import current_user


EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
PHONE_RE = re.compile(r"^[0-9+\-\s()]{7,20}$")


def sanitize_text(value: str, max_len: int = 500) -> str:
    if value is None:
        return ""
    cleaned = str(value).strip()
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", cleaned)
    return cleaned[:max_len]


def escape_html(value: str) -> str:
    return html.escape(sanitize_text(value))


def is_valid_email(email: str) -> bool:
    return bool(email and len(email) <= 190 and EMAIL_RE.match(email.strip()))


def is_valid_phone(phone: str) -> bool:
    return bool(phone and PHONE_RE.match(phone.strip()))


def validate_password_strength(password: str):
    """Return (ok, message) enforcing reasonable password security."""
    if not password or len(password) < 8:
        return False, "Password must be at least 8 characters long."
    if not re.search(r"[A-Z]", password):
        return False, "Password must include at least one uppercase letter."
    if not re.search(r"[a-z]", password):
        return False, "Password must include at least one lowercase letter."
    if not re.search(r"[0-9]", password):
        return False, "Password must include at least one number."
    return True, "Strong password."


def decode_base64_image(data_url: str):
    """Decode a base64 image data URL into an OpenCV BGR numpy array safely."""
    if not data_url or not isinstance(data_url, str):
        raise ValueError("Image payload is missing.")
    if "," in data_url:
        header, b64_data = data_url.split(",", 1)
        if not header.startswith("data:image/"):
            raise ValueError("Unsupported image format.")
    else:
        b64_data = data_url

    if len(b64_data) > 7 * 1024 * 1024:
        raise ValueError("Image payload exceeds maximum allowed size.")

    try:
        raw_bytes = base64.b64decode(b64_data, validate=True)
    except Exception:
        raise ValueError("Invalid base64 image data.")

    if len(raw_bytes) < 100:
        raise ValueError("Image data is empty or corrupted.")

    np_arr = np.frombuffer(raw_bytes, dtype=np.uint8)
    frame = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)
    if frame is None or frame.size == 0:
        raise ValueError("Unable to decode image frame.")
    return frame


def secure_filename_token(prefix: str, ext: str = ".jpg") -> str:
    safe_prefix = re.sub(r"[^a-zA-Z0-9_-]", "", prefix)
    safe_ext = ext if ext in (".jpg", ".jpeg", ".png") else ".jpg"
    return f"{safe_prefix}_{secrets.token_hex(12)}{safe_ext}"


def role_required(role: str, json_response: bool = False):
    """Enforce authentication + exact RBAC role on routes and APIs."""
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            wants_json = json_response or request.path.startswith("/api/")
            if not current_user.is_authenticated:
                if wants_json:
                    return jsonify({"ok": False, "error": "Authentication required."}), 401
                return redirect(url_for("auth.login", next=request.path))
            if not current_user.is_active:
                if wants_json:
                    return jsonify({"ok": False, "error": "Account is deactivated."}), 403
                session.clear()
                return redirect(url_for("auth.login"))
            if current_user.role != role:
                if wants_json:
                    return jsonify({"ok": False, "error": "Forbidden: insufficient privileges."}), 403
                abort(403)
            return fn(*args, **kwargs)
        return wrapper
    return decorator
