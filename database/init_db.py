"""
Database initialization & realistic seed script for ProctorAI.
Creates the database, executes database/schema.sql, and seeds:
  - System AI proctoring settings
  - Administrator account (configurable via .env)
  - Demo student account (clearly labeled; students can register new accounts)
  - 4 academic subjects
  - 4 published examinations with 24+ real MCQ questions (4 options each)
Run: python database/init_db.py
"""
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

from werkzeug.security import generate_password_hash

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from config import Config
from database.db import get_connection


def split_sql_statements(sql_text: str):
    """Split a SQL script into individual statements, stripping comments."""
    cleaned_lines = []
    for line in sql_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("--") or not stripped:
            continue
        cleaned_lines.append(line)
    full = "\n".join(cleaned_lines)
    return [stmt.strip() for stmt in full.split(";") if stmt.strip()]


def run_schema():
    schema_path = ROOT_DIR / "database" / "schema.sql"
    sql_text = schema_path.read_text(encoding="utf-8")
    # Replace hardcoded DB name with configured Config.DB_NAME safely
    safe_db = re.sub(r"[^a-zA-Z0-9_]", "", Config.DB_NAME) or "ai_exam_proctoring"
    sql_text = sql_text.replace("`ai_exam_proctoring`", f"`{safe_db}`")

    conn = get_connection(include_db=False)
    cur = conn.cursor()
    try:
        for stmt in split_sql_statements(sql_text):
            cur.execute(stmt)
        conn.commit()
        print(f"[OK] Schema applied to database `{safe_db}`.")
    finally:
        cur.close()
        conn.close()


def seed_defaults():
    conn = get_connection(include_db=True)
    cur = conn.cursor()
    try:
        # 1. Seed system settings
        for key, (val, desc) in Config.DEFAULT_SETTINGS.items():
            cur.execute(
                """
                INSERT IGNORE INTO system_settings (setting_key, setting_value, description)
                VALUES (%s, %s, %s)
                """,
                (key, str(val), desc),
            )

        # 2. Seed default admin user
        cur.execute("SELECT id FROM users WHERE email = %s", (Config.ADMIN_EMAIL,))
        admin = cur.fetchone()
        if not admin:
            cur.execute(
                """
                INSERT INTO users (email, password_hash, role, full_name, phone, is_active)
                VALUES (%s, %s, 'admin', %s, %s, 1)
                """,
                (
                    Config.ADMIN_EMAIL,
                    generate_password_hash(Config.ADMIN_PASSWORD),
                    Config.ADMIN_NAME,
                    "+1-555-0100",
                ),
            )
            admin_id = cur.lastrowid
            print(f"[OK] Created admin account: {Config.ADMIN_EMAIL}")
        else:
            admin_id = admin["id"]

        # 3. Seed one starter student account (no fake face registration; student registers real face!)
        demo_email = "student@proctorai.edu"
        cur.execute("SELECT id FROM users WHERE email = %s", (demo_email,))
        student = cur.fetchone()
        if not student:
            cur.execute(
                """
                INSERT INTO users (email, password_hash, role, full_name, phone, is_active)
                VALUES (%s, %s, 'student', %s, %s, 1)
                """,
                (
                    demo_email,
                    generate_password_hash("Student@12345"),
                    "Aarav Sharma",
                    "+91-9876543210",
                ),
            )
            student_id = cur.lastrowid
            cur.execute(
                """
                INSERT INTO student_profiles (user_id, student_code, department, semester, institution)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (student_id, "STU-2026-1001", "Computer Science & Engineering", "8th Semester", "National Institute of Technology"),
            )
            print(f"[OK] Created starter student account: {demo_email} (STU-2026-1001)")

        # 4. Seed subjects
        subjects_data = [
            ("Artificial Intelligence", "CS401", "Search algorithms, knowledge representation, machine learning, neural networks, and computer vision."),
            ("Database Management Systems", "CS302", "Relational algebra, SQL, normalization, indexing, ACID transactions, and concurrency control."),
            ("Data Structures & Algorithms", "CS201", "Arrays, trees, graphs, dynamic programming, greedy methods, and algorithmic complexity."),
            ("Computer Networks & Security", "CS305", "OSI/TCP-IP layers, routing, HTTP/TLS, symmetric & asymmetric cryptography, and web security."),
        ]
        subject_ids = {}
        for name, code, desc in subjects_data:
            cur.execute("SELECT id FROM subjects WHERE code = %s", (code,))
            row = cur.fetchone()
            if row:
                subject_ids[code] = row["id"]
            else:
                cur.execute(
                    "INSERT INTO subjects (name, code, description, created_by) VALUES (%s, %s, %s, %s)",
                    (name, code, desc, admin_id),
                )
                subject_ids[code] = cur.lastrowid

        # 5. Seed examinations + real MCQ questions
        now = datetime.now()
        exams_data = [
            {
                "code": "CS401",
                "title": "AI & Computer Vision Midterm Assessment",
                "description": "Comprehensive assessment covering supervised learning, CNNs, object detection, and facial landmark geometry.",
                "exam_date": now - timedelta(hours=1),
                "duration_minutes": 20,
                "total_marks": 12,
                "passing_percentage": 40.0,
                "violation_threshold": 3,
                "questions": [
                    ("Which algorithm is commonly used to estimate 3D head pose from 2D facial landmarks and a 3D face model?", [
                        ("A", "Perspective-n-Point (solvePnP)", True),
                        ("B", "K-Means Clustering", False),
                        ("C", "Principal Component Analysis", False),
                        ("D", "Dijkstra's Shortest Path", False),
                    ], 2),
                    ("What metric is primarily used to compare normalized deep face recognition embeddings in SFace?", [
                        ("A", "Cosine similarity", True),
                        ("B", "Hamming weight of pixel colors", False),
                        ("C", "File size difference", False),
                        ("D", "Frame rate ratio", False),
                    ], 2),
                    ("In YOLO object detection, what does Non-Maximum Suppression (NMS) accomplish?", [
                        ("A", "Increases image brightness before inference", False),
                        ("B", "Removes redundant overlapping bounding boxes for the same object", True),
                        ("C", "Converts RGB frames to grayscale", False),
                        ("D", "Compresses model weights into integers", False),
                    ], 2),
                    ("In the COCO dataset class numbering, which class ID corresponds to 'cell phone'?", [
                        ("A", "0", False),
                        ("B", "15", False),
                        ("C", "67", True),
                        ("D", "99", False),
                    ], 2),
                    ("Which technique helps reduce false positives in real-time webcam object detection?", [
                        ("A", "Checking only every 100th pixel", False),
                        ("B", "Multi-frame confirmation across consecutive frames", True),
                        ("C", "Lowering confidence threshold to 0.01", False),
                        ("D", "Ignoring bounding box aspect ratios", False),
                    ], 2),
                    ("What do the three Euler angles Yaw, Pitch, and Roll represent in head-pose estimation?", [
                        ("A", "Red, Green, and Blue pixel intensities", False),
                        ("B", "Left-right turn, up-down nod, and side tilt of the head", True),
                        ("C", "Width, height, and depth of the webcam sensor", False),
                        ("D", "Training, validation, and test accuracy", False),
                    ], 2),
                ],
            },
            {
                "code": "CS302",
                "title": "DBMS & SQL Normalization Evaluation",
                "description": "Test your knowledge of relational keys, normal forms, indexing, ACID properties, and SQL queries.",
                "exam_date": now - timedelta(hours=2),
                "duration_minutes": 15,
                "total_marks": 10,
                "passing_percentage": 40.0,
                "violation_threshold": 3,
                "questions": [
                    ("A table in 2NF is guaranteed to be in 3NF if it contains no:", [
                        ("A", "Primary keys", False),
                        ("B", "Transitive functional dependencies of non-prime attributes", True),
                        ("C", "Foreign keys", False),
                        ("D", "Unique constraints", False),
                    ], 2),
                    ("Which ACID property ensures that a transaction is treated as an indivisible unit of work?", [
                        ("A", "Atomicity", True),
                        ("B", "Availability", False),
                        ("C", "Asymmetry", False),
                        ("D", "Authenticity", False),
                    ], 2),
                    ("Which technique prevents SQL injection attacks in backend applications?", [
                        ("A", "Concatenating user strings directly into SQL", False),
                        ("B", "Using parameterized queries / prepared statements", True),
                        ("C", "Hiding SQL errors from developers only", False),
                        ("D", "Storing SQL queries in localStorage", False),
                    ], 2),
                    ("What does an InnoDB FOREIGN KEY with ON DELETE CASCADE do?", [
                        ("A", "Blocks deletion of child rows", False),
                        ("B", "Automatically deletes referencing child rows when the parent row is deleted", True),
                        ("C", "Duplicates parent rows into a log table", False),
                        ("D", "Converts the primary key to NULL", False),
                    ], 2),
                    ("Which SQL index structure is most commonly used by MySQL InnoDB for range queries?", [
                        ("A", "B+ Tree", True),
                        ("B", "Stack", False),
                        ("C", "Circular Queue", False),
                        ("D", "Max Heap", False),
                    ], 2),
                ],
            },
            {
                "code": "CS201",
                "title": "Algorithms & Complexity Quiz",
                "description": "Evaluate mastery of time complexity, graph traversal, sorting, and dynamic programming fundamentals.",
                "exam_date": now + timedelta(days=1),
                "duration_minutes": 20,
                "total_marks": 10,
                "passing_percentage": 40.0,
                "violation_threshold": 3,
                "questions": [
                    ("What is the worst-case time complexity of searching for a key in a balanced binary search tree (AVL/Red-Black)?", [
                        ("A", "O(1)", False),
                        ("B", "O(log n)", True),
                        ("C", "O(n)", False),
                        ("D", "O(n log n)", False),
                    ], 2),
                    ("Which graph traversal algorithm uses a Queue (FIFO) data structure?", [
                        ("A", "Depth-First Search (DFS)", False),
                        ("B", "Breadth-First Search (BFS)", True),
                        ("C", "Prim's Algorithm", False),
                        ("D", "Topological Sort via Recursion", False),
                    ], 2),
                    ("Dynamic Programming is most effective when a problem exhibits overlapping subproblems and:", [
                        ("A", "Optimal substructure", True),
                        ("B", "Negative cycles", False),
                        ("C", "Constant auxiliary space", False),
                        ("D", "Unordered input data", False),
                    ], 2),
                    ("What is the average-case time complexity of Merge Sort?", [
                        ("A", "O(n)", False),
                        ("B", "O(n log n)", True),
                        ("C", "O(n^2)", False),
                        ("D", "O(log n)", False),
                    ], 2),
                    ("Which data structure provides O(1) average time complexity for insertion, lookup, and deletion?", [
                        ("A", "Hash Table", True),
                        ("B", "Singly Linked List", False),
                        ("C", "Sorted Array", False),
                        ("D", "Binary Heap", False),
                    ], 2),
                ],
            },
            {
                "code": "CS305",
                "title": "Web Security & Cryptography Assessment",
                "description": "Covers password hashing, CSRF mitigation, session cookie security, and TLS authentication.",
                "exam_date": now + timedelta(hours=3),
                "duration_minutes": 15,
                "total_marks": 10,
                "passing_percentage": 50.0,
                "violation_threshold": 3,
                "questions": [
                    ("Which HTTP cookie attribute prevents client-side JavaScript from reading the session cookie?", [
                        ("A", "Max-Age", False),
                        ("B", "HttpOnly", True),
                        ("C", "Domain", False),
                        ("D", "Priority", False),
                    ], 2),
                    ("What attack does a synchronizer CSRF token primarily protect against?", [
                        ("A", "Cross-Site Request Forgery", True),
                        ("B", "Denial of Service via bandwidth", False),
                        ("C", "Hardware side-channel timing", False),
                        ("D", "DNS cache snooping", False),
                    ], 2),
                    ("Which algorithm family is recommended for securely storing user passwords?", [
                        ("A", "MD5", False),
                        ("B", "Plain SHA-1", False),
                        ("C", "Salted slow KDFs such as scrypt, Argon2, or PBKDF2", True),
                        ("D", "Base64 encoding", False),
                    ], 2),
                    ("What does Role-Based Access Control (RBAC) enforce on backend API endpoints?", [
                        ("A", "Only authenticated users with the permitted role can invoke restricted endpoints", True),
                        ("B", "Faster CSS rendering on mobile devices", False),
                        ("C", "Automatic image resizing", False),
                        ("D", "Database compression ratios", False),
                    ], 2),
                    ("Which cookie SameSite value balances security against CSRF with normal top-level navigation?", [
                        ("A", "None", False),
                        ("B", "Lax", True),
                        ("C", "Public", False),
                        ("D", "Open", False),
                    ], 2),
                ],
            },
        ]

        created_exams = 0
        for ex in exams_data:
            cur.execute("SELECT id FROM examinations WHERE title = %s", (ex["title"],))
            existing_ex = cur.fetchone()
            if existing_ex:
                continue
            cur.execute(
                """
                INSERT INTO examinations
                  (subject_id, title, description, exam_date, duration_minutes, total_marks, passing_percentage, violation_threshold, is_published, created_by)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 1, %s)
                """,
                (
                    subject_ids[ex["code"]],
                    ex["title"],
                    ex["description"],
                    ex["exam_date"].strftime("%Y-%m-%d %H:%M:%S"),
                    ex["duration_minutes"],
                    ex["total_marks"],
                    ex["passing_percentage"],
                    ex["violation_threshold"],
                    admin_id,
                ),
            )
            exam_id = cur.lastrowid
            created_exams += 1
            for idx, (q_text, opts, marks) in enumerate(ex["questions"], start=1):
                cur.execute(
                    """
                    INSERT INTO questions (examination_id, question_text, marks, order_index)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (exam_id, q_text, marks, idx),
                )
                q_id = cur.lastrowid
                for label, o_text, is_correct in opts:
                    cur.execute(
                        """
                        INSERT INTO options (question_id, option_label, option_text, is_correct)
                        VALUES (%s, %s, %s, %s)
                        """,
                        (q_id, label, o_text, 1 if is_correct else 0),
                    )

        # Log seed initialization once
        cur.execute("SELECT COUNT(*) AS cnt FROM admin_activity_logs WHERE action = 'SYSTEM_INITIALIZED'")
        if cur.fetchone()["cnt"] == 0:
            cur.execute(
                """
                INSERT INTO admin_activity_logs (admin_id, action, entity_type, details, ip_address)
                VALUES (%s, 'SYSTEM_INITIALIZED', 'system', 'Database schema applied and starter data seeded.', '127.0.0.1')
                """,
                (admin_id,),
            )

        conn.commit()
        print(f"[OK] Seed complete. Newly added examinations: {created_exams}.")
    finally:
        cur.close()
        conn.close()


if __name__ == "__main__":
    Config.ensure_directories()
    run_schema()
    seed_defaults()
