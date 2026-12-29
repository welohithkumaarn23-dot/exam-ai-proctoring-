from flask_login import UserMixin
from database.db import query_one


class User(UserMixin):
    def __init__(self, row: dict):
        self.id = row["id"]
        self.email = row["email"]
        self.role = row["role"]
        self.full_name = row["full_name"]
        self.phone = row.get("phone")
        self._is_active = bool(row.get("is_active", 1))
        self.student_code = row.get("student_code")
        self.department = row.get("department")
        self.semester = row.get("semester")
        self.institution = row.get("institution")
        self.audio_enabled = True if row.get("audio_enabled") is None else bool(row.get("audio_enabled"))
        self.voice_speed = float(row["voice_speed"]) if row.get("voice_speed") is not None else 1.0
        self.voice_volume = float(row["voice_volume"]) if row.get("voice_volume") is not None else 0.9
        self.has_face_registered = bool(row.get("has_face_registered", 0))

    @property
    def is_active(self):
        return self._is_active

    def get_id(self):
        return str(self.id)

    @staticmethod
    def get_by_id(user_id):
        row = query_one(
            """
            SELECT u.*,
                   sp.student_code, sp.department, sp.semester, sp.institution,
                   sp.audio_enabled, sp.voice_speed, sp.voice_volume,
                   EXISTS(
                     SELECT 1 FROM face_registrations fr
                     WHERE fr.user_id = u.id AND fr.is_active = 1
                   ) AS has_face_registered
            FROM users u
            LEFT JOIN student_profiles sp ON sp.user_id = u.id
            WHERE u.id = %s
            """,
            (user_id,),
        )
        return User(row) if row else None

    @staticmethod
    def get_by_identifier(identifier: str):
        ident = (identifier or "").strip()
        if not ident:
            return None
        row = query_one(
            """
            SELECT u.*,
                   sp.student_code, sp.department, sp.semester, sp.institution,
                   sp.audio_enabled, sp.voice_speed, sp.voice_volume,
                   EXISTS(
                     SELECT 1 FROM face_registrations fr
                     WHERE fr.user_id = u.id AND fr.is_active = 1
                   ) AS has_face_registered
            FROM users u
            LEFT JOIN student_profiles sp ON sp.user_id = u.id
            WHERE LOWER(u.email) = LOWER(%s) OR UPPER(sp.student_code) = UPPER(%s)
            LIMIT 1
            """,
            (ident, ident),
        )
        return User(row) if row else None
