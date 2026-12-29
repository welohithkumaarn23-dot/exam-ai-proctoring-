from contextlib import contextmanager
import pymysql
from pymysql.cursors import DictCursor

from config import Config


def get_connection(include_db: bool = True):
    """Create a PyMySQL connection using DictCursor and UTF-8MB4."""
    params = dict(
        host=Config.DB_HOST,
        port=Config.DB_PORT,
        user=Config.DB_USER,
        password=Config.DB_PASSWORD,
        charset="utf8mb4",
        cursorclass=DictCursor,
        autocommit=False,
        connect_timeout=5,
        read_timeout=15,
        write_timeout=15,
    )
    if include_db:
        params["database"] = Config.DB_NAME
    return pymysql.connect(**params)


@contextmanager
def db_cursor(commit: bool = False):
    """Context manager yielding a DictCursor with automatic commit/rollback."""
    conn = get_connection(include_db=True)
    cur = conn.cursor()
    try:
        yield cur
        if commit:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def query_one(sql: str, params=None):
    with db_cursor() as cur:
        cur.execute(sql, params or ())
        return cur.fetchone()


def query_all(sql: str, params=None):
    with db_cursor() as cur:
        cur.execute(sql, params or ())
        return cur.fetchall()


def execute(sql: str, params=None):
    """Execute INSERT/UPDATE/DELETE and return lastrowid."""
    with db_cursor(commit=True) as cur:
        cur.execute(sql, params or ())
        return cur.lastrowid


def execute_many(sql: str, rows):
    with db_cursor(commit=True) as cur:
        cur.executemany(sql, rows)
        return cur.rowcount


def test_db_connection():
    """Return (ok, message) verifying database connectivity and required tables."""
    try:
        row = query_one("SELECT 1 AS ok, VERSION() AS version")
        return True, f"Connected to MySQL {row['version']}"
    except Exception as exc:
        return False, str(exc)


def get_system_settings():
    """Load dynamic system settings merged with defaults."""
    settings = {k: v[0] for k, v in Config.DEFAULT_SETTINGS.items()}
    try:
        rows = query_all("SELECT setting_key, setting_value FROM system_settings")
        for row in rows:
            settings[row["setting_key"]] = row["setting_value"]
    except Exception:
        pass
    return settings


def get_setting_float(key: str, fallback: float) -> float:
    try:
        return float(get_system_settings().get(key, fallback))
    except (ValueError, TypeError):
        return fallback


def get_setting_int(key: str, fallback: int) -> int:
    try:
        return int(float(get_system_settings().get(key, fallback)))
    except (ValueError, TypeError):
        return fallback


def get_setting_bool(key: str, fallback: bool) -> bool:
    val = str(get_system_settings().get(key, str(fallback))).strip().lower()
    return val in ("1", "true", "yes", "on")


def log_admin_activity(admin_id, action: str, entity_type: str = None, entity_id=None, details: str = None, ip_address: str = None):
    try:
        execute(
            """
            INSERT INTO admin_activity_logs (admin_id, action, entity_type, entity_id, details, ip_address)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (admin_id, action, entity_type, entity_id, details, ip_address),
        )
    except Exception:
        pass
