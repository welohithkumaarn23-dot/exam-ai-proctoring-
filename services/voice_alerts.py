"""
Voice Alert Service & Escalation Manager for ProctorAI.
Maps AI/browser violation events to exact pre-generated neural English MP3 files
and handles escalation:
  - 1st violation -> event-specific warning
  - 2nd violation -> second_warning.mp3 (or event warning if critical phone/multi/mismatch)
  - 3rd+ violation -> final_warning.mp3 + flags attempt for administrator review
"""
from pathlib import Path
from config import Config


ALERT_MESSAGES = {
    "look_straight.mp3": "Attention! Please look straight at the screen. Your activities are being monitored.",
    "mobile_detected.mp3": "Warning! Mobile phone detected. Please put your phone aside immediately. Otherwise, your examination may be terminated.",
    "multiple_persons.mp3": "Warning! Multiple persons detected. Only the registered candidate is allowed during the examination.",
    "face_missing.mp3": "Attention! Your face is not visible. Please sit properly in front of the camera.",
    "face_mismatch.mp3": "Warning! Face verification failed. Please ensure that the registered candidate is attending the examination.",
    "second_warning.mp3": "Warning! A second violation has been detected. Please follow the examination rules strictly.",
    "final_warning.mp3": "Final warning! Multiple examination violations have been detected. Continued violations may result in termination of your examination.",
}


def get_audio_inventory() -> dict:
    """Inspect static/audio/ to verify real non-empty MP3 files exist."""
    files = {}
    for filename, text in ALERT_MESSAGES.items():
        path = Config.AUDIO_DIR / filename
        exists = path.exists() and path.stat().st_size > 1024
        files[filename] = {
            "exists": exists,
            "size_bytes": path.stat().st_size if path.exists() else 0,
            "url": f"/static/audio/{filename}",
            "message": text,
        }
    return files


def resolve_voice_alert(violation_type: str, new_violation_count: int, max_before_flag: int = 3) -> dict:
    """
    Determine exact voice file, message, severity level, and whether attempt should be flagged.
    """
    base_alert = Config.VOICE_ALERTS.get(violation_type)
    if base_alert:
        primary_file = base_alert["file"]
        primary_msg = base_alert["message"]
        base_severity = base_alert["severity"]
    else:
        # Browser events (tab_switch, window_focus_loss, keyboard_restriction)
        primary_file = "second_warning.mp3" if new_violation_count == 2 else "look_straight.mp3"
        primary_msg = (
            "Attention! Please stay on the examination screen. Your activities are being monitored."
        )
        base_severity = "warning"

    queue = [{"file": primary_file, "url": f"/static/audio/{primary_file}", "message": primary_msg}]
    warning_level = "warning"
    severity = base_severity
    should_flag = False

    if new_violation_count >= max_before_flag:
        warning_level = "critical"
        severity = "critical"
        should_flag = True
        if primary_file != "final_warning.mp3":
            queue.append({
                "file": "final_warning.mp3",
                "url": "/static/audio/final_warning.mp3",
                "message": ALERT_MESSAGES["final_warning.mp3"],
            })
    elif new_violation_count == 2:
        warning_level = "repeated"
        if severity != "critical":
            severity = "repeated"
        if primary_file != "second_warning.mp3":
            queue.append({
                "file": "second_warning.mp3",
                "url": "/static/audio/second_warning.mp3",
                "message": ALERT_MESSAGES["second_warning.mp3"],
            })
    elif severity == "critical":
        warning_level = "critical"
        should_flag = violation_type == "face_mismatch"

    return {
        "primary_file": primary_file,
        "primary_url": f"/static/audio/{primary_file}",
        "primary_message": primary_msg,
        "queue": queue,
        "severity": severity,
        "warning_level": warning_level,
        "should_flag": should_flag,
    }
