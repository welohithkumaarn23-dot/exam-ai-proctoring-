import os
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


class Config:
    """Centralized configuration for AI-Based Online Exam Proctoring System."""

    SECRET_KEY = os.getenv("SECRET_KEY", "proctorai-change-me-in-production")
    FLASK_ENV = os.getenv("FLASK_ENV", "development")
    DEBUG = FLASK_ENV == "development"

    # Security / Session Cookies
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.getenv("SESSION_COOKIE_SECURE", "false").lower() == "true"
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)
    REMEMBER_COOKIE_DURATION = timedelta(days=14)
    REMEMBER_COOKIE_HTTPONLY = True
    WTF_CSRF_ENABLED = True
    WTF_CSRF_TIME_LIMIT = 3600 * 8
    MAX_CONTENT_LENGTH = 8 * 1024 * 1024  # 8 MB max request payload

    # MySQL Connection Settings
    DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
    DB_PORT = int(os.getenv("DB_PORT", "3306"))
    DB_USER = os.getenv("DB_USER", "root")
    DB_PASSWORD = os.getenv("DB_PASSWORD", "")
    DB_NAME = os.getenv("DB_NAME", "ai_exam_proctoring")

    # Secure Private Storage (outside static/ so unauthorized users cannot access images)
    STORAGE_DIR = BASE_DIR / "storage"
    FACES_DIR = STORAGE_DIR / "faces"
    EVIDENCE_DIR = STORAGE_DIR / "evidence"
    MODELS_DIR = BASE_DIR / "models"
    AUDIO_DIR = BASE_DIR / "static" / "audio"

    # AI Model Files
    YUNET_MODEL_PATH = MODELS_DIR / "face_detection_yunet_2023mar.onnx"
    SFACE_MODEL_PATH = MODELS_DIR / "face_recognition_sface_2021dec.onnx"
    LBF_MODEL_PATH = MODELS_DIR / "lbfmodel.yaml"
    YOLO_ONNX_MODEL_PATH = MODELS_DIR / "yolov8n.onnx"

    # Default AI Thresholds (overridden by system_settings table in MySQL)
    DEFAULT_SETTINGS = {
        "face_match_threshold": (
            os.getenv("FACE_MATCH_THRESHOLD", "0.363"),
            "Minimum SFace cosine similarity (0.0-1.0) required to verify identity",
        ),
        "head_yaw_threshold": (
            os.getenv("HEAD_YAW_THRESHOLD", "22.0"),
            "Maximum horizontal head rotation (degrees) before flagging looking away",
        ),
        "head_pitch_threshold": (
            os.getenv("HEAD_PITCH_THRESHOLD", "18.0"),
            "Maximum vertical head tilt (degrees) before flagging looking away",
        ),
        "look_away_seconds": (
            os.getenv("LOOK_AWAY_SECONDS", "2.5"),
            "Continuous seconds looking away before issuing warning",
        ),
        "phone_confidence_threshold": (
            os.getenv("PHONE_CONFIDENCE_THRESHOLD", "0.42"),
            "Minimum YOLOv8n confidence (0.0-1.0) for mobile phone detection",
        ),
        "phone_confirm_frames": (
            os.getenv("PHONE_CONFIRM_FRAMES", "2"),
            "Consecutive detections required to confirm a mobile phone violation",
        ),
        "warning_cooldown_seconds": (
            os.getenv("WARNING_COOLDOWN_SECONDS", "12"),
            "Minimum seconds between repeated warnings for the same violation type",
        ),
        "max_violations_before_flag": (
            os.getenv("MAX_VIOLATIONS_BEFORE_FLAG", "3"),
            "Number of violations before issuing Final Warning and flagging for review",
        ),
        "face_verify_interval_seconds": (
            "2",
            "Interval (seconds) between continuous face identity re-checks during exam",
        ),
        "save_violation_evidence": (
            "true",
            "Save a single snapshot image ONLY when a violation occurs (no continuous video)",
        ),
    }

    # Voice Alert Audio Catalog
    VOICE_ALERTS = {
        "looking_away": {
            "file": "look_straight.mp3",
            "message": "Attention! Please look straight at the screen. Your activities are being monitored.",
            "severity": "warning",
        },
        "mobile_phone": {
            "file": "mobile_detected.mp3",
            "message": "Warning! Mobile phone detected. Please put your phone aside immediately. Otherwise, your examination may be terminated.",
            "severity": "critical",
        },
        "multiple_persons": {
            "file": "multiple_persons.mp3",
            "message": "Warning! Multiple persons detected. Only the registered candidate is allowed during the examination.",
            "severity": "critical",
        },
        "face_missing": {
            "file": "face_missing.mp3",
            "message": "Attention! Your face is not visible. Please sit properly in front of the camera.",
            "severity": "warning",
        },
        "face_mismatch": {
            "file": "face_mismatch.mp3",
            "message": "Warning! Face verification failed. Please ensure that the registered candidate is attending the examination.",
            "severity": "critical",
        },
        "second_warning": {
            "file": "second_warning.mp3",
            "message": "Warning! A second violation has been detected. Please follow the examination rules strictly.",
            "severity": "repeated",
        },
        "final_warning": {
            "file": "final_warning.mp3",
            "message": "Final warning! Multiple examination violations have been detected. Continued violations may result in termination of your examination.",
            "severity": "critical",
        },
    }

    # Default Admin Seed Credentials
    ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "admin@proctorai.edu")
    ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "Admin@12345")
    ADMIN_NAME = os.getenv("ADMIN_NAME", "Dr. Evelyn Carter")

    HOST = os.getenv("HOST", "127.0.0.1")
    PORT = int(os.getenv("PORT", "5000"))

    @classmethod
    def ensure_directories(cls):
        for path in (cls.STORAGE_DIR, cls.FACES_DIR, cls.EVIDENCE_DIR, cls.MODELS_DIR, cls.AUDIO_DIR):
            path.mkdir(parents=True, exist_ok=True)
