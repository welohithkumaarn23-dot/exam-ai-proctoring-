# ProctorAI — AI-Based Online Exam Proctoring System

A complete, production-quality, database-connected online examination platform powered by **real ONNX computer vision**, **biometric face verification**, **object detection**, **head-pose estimation**, **automated neural English voice alerts**, and **real-time WebSocket administrator monitoring**.

---

## 1. Key Features

### Student Portal
- **Public Landing Page**: Modern SaaS showcase with live DB statistics, animated AI scanner illustration, features, workflow, and architecture overview.
- **Secure Registration & Auth**: Auto-generated unique Student ID (`STU-YYYY-XXXX`), password strength indicator, show/hide password, scrypt hashing, email/Student ID login, remember me, and password reset flow.
- **Real Face Registration**: Live webcam feed with OpenCV **YuNet** bounding boxes & facial landmarks, positioning guidance, capture/retake, private storage outside `static/`, and **128-D SFace embedding** saved in MySQL.
- **Pre-Exam Identity & Audio Gate**: Requires real SFace face verification AND speaker audio test confirmation before starting any exam.
- **AI Live Proctored Examination Console**:
  - **Looking Away Detection**: Anthropometric 3D head-pose estimation (yaw/pitch/roll) + duration threshold.
  - **Mobile Phone Detection**: **YOLOv8n ONNX** (`class 67: cell phone`) with live bounding boxes and multi-frame confirmation.
  - **Multiple Person Detection**: Cross-checked via YuNet multi-face count AND YOLOv8n person count.
  - **Face Disappearance Detection**: Alerts when candidate leaves the camera frame.
  - **Continuous Face Mismatch Check**: Periodic SFace cosine similarity re-verification during the exam.
  - **Browser Monitoring**: Tab switching (`visibilitychange`), window focus loss (`blur`), and copy/paste/cut/right-click/DevTools shortcut restrictions.
  - **Automated Voice Alert System**: Preloaded non-overlapping FIFO audio queue of **7 neural English MP3 warnings** (`static/audio/*.mp3`) with escalation (1st warning → 2nd warning → Final Warning & flag for admin review).
  - **MCQ Exam Engine**: Countdown timer, auto-submit on expiry, instant DB auto-save, mark for review, question navigator, progress bar, and submission confirmation modal.
- **Automated Result Evaluation**: Instant grading, pass/fail status, Chart.js doughnut & performance charts, and violation log.

### Administrator Portal
- **Overview Dashboard**: 6 real MySQL KPI cards, Chart.js analytics, AI engine diagnostics, and live SocketIO alert feed.
- **Student Management**: Search, filter (active/inactive/missing face ID), view profile & registered face, activate/deactivate accounts.
- **Subject Management**: Full Create, Edit, Delete CRUD.
- **Examination Management**: Create, schedule, assign subject, duration, marks, violation threshold, publish/unpublish, delete.
- **Question Management**: Add/edit/delete 4-option MCQs and **CSV bulk import**.
- **Live Monitoring**: Real-time SocketIO room displaying ongoing attempts, violation counts, severity badges, and review actions (Clear / Flag / Terminate).
- **Violation Reports**: Filter by type, severity, and review status; inspect single violation snapshot evidence (admin-only route); record decisions and notes.
- **Results & CSV Export**: Search, filter by subject, and download CSV reports.
- **Analytics & Settings**: Deep Chart.js visualizations, dynamic AI threshold tuning (saved in MySQL), admin password change, and audit activity logs.

---

## 2. Technology Stack

- **Backend**: Python 3.13, Flask, Flask-Login, Flask-WTF (CSRF), Flask-SocketIO, PyMySQL
- **Database**: MySQL 8.0+ / MariaDB 10.4+ (13 normalized tables)
- **AI / Computer Vision**:
  - `face_detection_yunet_2023mar.onnx` — OpenCV YuNet CNN face detector & 5-point landmarks
  - `face_recognition_sface_2021dec.onnx` — OpenCV SFace 128-D deep face recognition
  - `yolov8n.onnx` — YOLOv8n ONNX Runtime object detector (`cell phone` & `person`)
  - Head-pose estimation via `cv2.solvePnP` + geometric landmark projection
- **Voice Alerts**: Pre-generated Microsoft Edge Neural TTS (`edge-tts`, `en-US-AriaNeural`) MP3 files
- **Frontend**: HTML5, CSS3 custom SaaS design system, JavaScript, Bootstrap 5.3, Bootstrap Icons, Chart.js 4, Socket.IO 4

---

## 3. Project Structure

```text
ai-exam-proctoring/
├── app.py                     # Main Flask + SocketIO entrypoint
├── config.py                  # Centralized config & voice alert catalog
├── models_auth.py             # Flask-Login User model
├── generate_audio.py          # Regenerates all 7 neural English MP3 warnings
├── requirements.txt
├── .env.example
├── database/
│   ├── db.py                  # Thread-safe PyMySQL helper & settings loader
│   ├── schema.sql             # 13-table normalized MySQL schema
│   └── init_db.py             # Schema initializer & realistic seed script
├── models/                    # Real ONNX AI models (YuNet, SFace, YOLOv8n)
├── routes/
│   ├── auth_routes.py
│   ├── student_routes.py
│   ├── proctoring_routes.py
│   └── admin_routes.py
├── services/
│   ├── ai_proctor.py          # Computer vision inference engine
│   ├── security.py            # Validation, sanitization, RBAC, base64 decode
│   └── voice_alerts.py        # Escalation & audio alert resolver
├── storage/                   # PRIVATE storage outside static/
│   ├── faces/                 # Registered student face images
│   └── evidence/              # Single violation snapshots (no continuous video)
├── static/
│   ├── audio/                 # 7 real playable MP3 warning files
│   ├── css/app.css
│   └── js/
│       ├── app.js
│       └── voice_alerts.js    # Preloaded FIFO non-overlapping audio queue
├── templates/
│   ├── auth/
│   ├── student/
│   ├── admin/
│   └── errors/
└── tests/
    └── test_app.py            # Automated end-to-end test suite
```

---

## 4. Setup & Running Instructions

### Step 1: Configure MySQL & `.env`
Copy `.env.example` to `.env` and set your MySQL credentials:
```env
DB_HOST=127.0.0.1
DB_PORT=3306
DB_USER=root
DB_PASSWORD=
DB_NAME=ai_exam_proctoring
```

### Step 2: Install Dependencies
```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
```

### Step 3: Initialize Database & Seed Starter Data
```powershell
.\.venv\Scripts\python.exe database\init_db.py
```

### Step 4: Verify AI Models & Audio Files
Confirm `models/` contains:
- `face_detection_yunet_2023mar.onnx`
- `face_recognition_sface_2021dec.onnx`
- `yolov8n.onnx`

To regenerate voice alert MP3s at any time:
```powershell
.\.venv\Scripts\python.exe generate_audio.py
```

### Step 5: Run the Application
```powershell
.\.venv\Scripts\python.exe app.py
```
Open: `http://127.0.0.1:5000`

### Starter Accounts (Created by `init_db.py`)
| Role | Email | Password |
| :--- | :--- | :--- |
| **Administrator** | `admin@proctorai.edu` | `Admin@12345` |
| **Student** | `student@proctorai.edu` (or `STU-2026-1001`) | `Student@12345` |

> **Security Note:** Change starter passwords before deploying to any shared network. Students can also register new accounts at `/register`.

---

## 5. Voice Alert Testing Checklist

1. **Looking Away**: Turn your head past 22° yaw (or 18° pitch) for ≥2.5s → `look_straight.mp3` plays and records violation.
2. **Mobile Phone**: Hold a mobile phone in front of the webcam across 2 frames → red bounding box drawn, `mobile_detected.mp3` plays, violation logged.
3. **Multiple Persons**: Have a second person appear behind/beside you → `multiple_persons.mp3` plays.
4. **Face Disappearance**: Step away from the camera for ≥2s → `face_missing.mp3` plays.
5. **Face Mismatch**: Have another person sit in front of the webcam during periodic verification → `face_mismatch.mp3` plays and flags attempt for review.
6. **Escalation**: Trigger 2nd violation → `second_warning.mp3` queues after the primary alert; 3rd violation → `final_warning.mp3` plays and flags attempt for administrator review.
7. **Automated Tests**: Run `.\.venv\Scripts\pytest.exe tests\test_app.py -v`.
