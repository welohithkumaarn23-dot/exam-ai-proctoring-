-- =====================================================================
-- AI-Based Online Exam Proctoring System (ProctorAI)
-- Normalized MySQL Database Schema (MySQL 8.0+ / MariaDB 10.4+)
-- =====================================================================

CREATE DATABASE IF NOT EXISTS `ai_exam_proctoring`
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

USE `ai_exam_proctoring`;

-- 1. users (Authentication & RBAC)
CREATE TABLE IF NOT EXISTS `users` (
  `id` INT UNSIGNED NOT NULL AUTO_INCREMENT,
  `email` VARCHAR(191) NOT NULL,
  `password_hash` VARCHAR(255) NOT NULL,
  `role` ENUM('student', 'admin') NOT NULL DEFAULT 'student',
  `full_name` VARCHAR(150) NOT NULL,
  `phone` VARCHAR(30) DEFAULT NULL,
  `is_active` TINYINT(1) NOT NULL DEFAULT 1,
  `remember_token` VARCHAR(128) DEFAULT NULL,
  `reset_token` VARCHAR(128) DEFAULT NULL,
  `reset_token_expires_at` DATETIME DEFAULT NULL,
  `last_login_at` DATETIME DEFAULT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_users_email` (`email`),
  KEY `idx_users_role_active` (`role`, `is_active`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 2. student_profiles (Student-specific info & audio preferences)
CREATE TABLE IF NOT EXISTS `student_profiles` (
  `id` INT UNSIGNED NOT NULL AUTO_INCREMENT,
  `user_id` INT UNSIGNED NOT NULL,
  `student_code` VARCHAR(32) NOT NULL,
  `department` VARCHAR(120) DEFAULT 'Computer Science',
  `semester` VARCHAR(40) DEFAULT 'Final Year',
  `institution` VARCHAR(150) DEFAULT 'Engineering College',
  `audio_enabled` TINYINT(1) NOT NULL DEFAULT 1,
  `voice_speed` DECIMAL(3,2) NOT NULL DEFAULT 1.00,
  `voice_volume` DECIMAL(3,2) NOT NULL DEFAULT 0.90,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_student_profiles_user` (`user_id`),
  UNIQUE KEY `uq_student_profiles_code` (`student_code`),
  CONSTRAINT `fk_student_profiles_user`
    FOREIGN KEY (`user_id`) REFERENCES `users` (`id`)
    ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 3. face_registrations (Face image outside static/ + real 128-D SFace embedding)
CREATE TABLE IF NOT EXISTS `face_registrations` (
  `id` INT UNSIGNED NOT NULL AUTO_INCREMENT,
  `user_id` INT UNSIGNED NOT NULL,
  `image_filename` VARCHAR(255) NOT NULL,
  `embedding_json` LONGTEXT NOT NULL,
  `model_name` VARCHAR(80) NOT NULL DEFAULT 'sface_2021dec',
  `detection_confidence` DECIMAL(5,4) DEFAULT NULL,
  `is_active` TINYINT(1) NOT NULL DEFAULT 1,
  `registered_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_face_reg_user_active` (`user_id`, `is_active`),
  CONSTRAINT `fk_face_registrations_user`
    FOREIGN KEY (`user_id`) REFERENCES `users` (`id`)
    ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 4. subjects
CREATE TABLE IF NOT EXISTS `subjects` (
  `id` INT UNSIGNED NOT NULL AUTO_INCREMENT,
  `name` VARCHAR(120) NOT NULL,
  `code` VARCHAR(30) NOT NULL,
  `description` TEXT DEFAULT NULL,
  `created_by` INT UNSIGNED DEFAULT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_subjects_code` (`code`),
  UNIQUE KEY `uq_subjects_name` (`name`),
  KEY `fk_subjects_creator` (`created_by`),
  CONSTRAINT `fk_subjects_creator`
    FOREIGN KEY (`created_by`) REFERENCES `users` (`id`)
    ON DELETE SET NULL ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 5. examinations
CREATE TABLE IF NOT EXISTS `examinations` (
  `id` INT UNSIGNED NOT NULL AUTO_INCREMENT,
  `subject_id` INT UNSIGNED NOT NULL,
  `title` VARCHAR(180) NOT NULL,
  `description` TEXT DEFAULT NULL,
  `exam_date` DATETIME NOT NULL,
  `duration_minutes` INT UNSIGNED NOT NULL DEFAULT 30,
  `total_marks` INT UNSIGNED NOT NULL DEFAULT 100,
  `passing_percentage` DECIMAL(5,2) NOT NULL DEFAULT 40.00,
  `violation_threshold` INT UNSIGNED NOT NULL DEFAULT 3,
  `is_published` TINYINT(1) NOT NULL DEFAULT 0,
  `created_by` INT UNSIGNED DEFAULT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_exams_subject` (`subject_id`),
  KEY `idx_exams_published_date` (`is_published`, `exam_date`),
  CONSTRAINT `fk_examinations_subject`
    FOREIGN KEY (`subject_id`) REFERENCES `subjects` (`id`)
    ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT `fk_examinations_creator`
    FOREIGN KEY (`created_by`) REFERENCES `users` (`id`)
    ON DELETE SET NULL ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 6. questions
CREATE TABLE IF NOT EXISTS `questions` (
  `id` INT UNSIGNED NOT NULL AUTO_INCREMENT,
  `examination_id` INT UNSIGNED NOT NULL,
  `question_text` TEXT NOT NULL,
  `marks` INT UNSIGNED NOT NULL DEFAULT 1,
  `order_index` INT UNSIGNED NOT NULL DEFAULT 0,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_questions_exam` (`examination_id`, `order_index`),
  CONSTRAINT `fk_questions_exam`
    FOREIGN KEY (`examination_id`) REFERENCES `examinations` (`id`)
    ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 7. options (4 MCQ options per question)
CREATE TABLE IF NOT EXISTS `options` (
  `id` INT UNSIGNED NOT NULL AUTO_INCREMENT,
  `question_id` INT UNSIGNED NOT NULL,
  `option_label` ENUM('A', 'B', 'C', 'D') NOT NULL,
  `option_text` VARCHAR(500) NOT NULL,
  `is_correct` TINYINT(1) NOT NULL DEFAULT 0,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_options_question_label` (`question_id`, `option_label`),
  KEY `idx_options_question` (`question_id`),
  CONSTRAINT `fk_options_question`
    FOREIGN KEY (`question_id`) REFERENCES `questions` (`id`)
    ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 8. exam_attempts
CREATE TABLE IF NOT EXISTS `exam_attempts` (
  `id` INT UNSIGNED NOT NULL AUTO_INCREMENT,
  `examination_id` INT UNSIGNED NOT NULL,
  `student_id` INT UNSIGNED NOT NULL,
  `status` ENUM('verified', 'in_progress', 'submitted', 'auto_submitted', 'flagged_for_review', 'terminated') NOT NULL DEFAULT 'verified',
  `face_verified` TINYINT(1) NOT NULL DEFAULT 0,
  `face_similarity_score` DECIMAL(6,4) DEFAULT NULL,
  `audio_verified` TINYINT(1) NOT NULL DEFAULT 0,
  `started_at` DATETIME DEFAULT NULL,
  `expires_at` DATETIME DEFAULT NULL,
  `submitted_at` DATETIME DEFAULT NULL,
  `violation_count` INT UNSIGNED NOT NULL DEFAULT 0,
  `warning_level` ENUM('normal', 'warning', 'repeated', 'critical') NOT NULL DEFAULT 'normal',
  `last_event` VARCHAR(120) DEFAULT NULL,
  `last_heartbeat_at` DATETIME DEFAULT NULL,
  `admin_review_status` ENUM('pending', 'cleared', 'flagged', 'terminated') DEFAULT NULL,
  `admin_review_notes` TEXT DEFAULT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_attempts_exam_student` (`examination_id`, `student_id`),
  KEY `idx_attempts_status` (`status`),
  KEY `idx_attempts_student` (`student_id`),
  CONSTRAINT `fk_attempts_exam`
    FOREIGN KEY (`examination_id`) REFERENCES `examinations` (`id`)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT `fk_attempts_student`
    FOREIGN KEY (`student_id`) REFERENCES `users` (`id`)
    ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 9. student_answers
CREATE TABLE IF NOT EXISTS `student_answers` (
  `id` INT UNSIGNED NOT NULL AUTO_INCREMENT,
  `attempt_id` INT UNSIGNED NOT NULL,
  `question_id` INT UNSIGNED NOT NULL,
  `selected_option_id` INT UNSIGNED DEFAULT NULL,
  `is_marked_review` TINYINT(1) NOT NULL DEFAULT 0,
  `saved_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_student_answers_attempt_q` (`attempt_id`, `question_id`),
  KEY `fk_student_answers_question` (`question_id`),
  KEY `fk_student_answers_option` (`selected_option_id`),
  CONSTRAINT `fk_student_answers_attempt`
    FOREIGN KEY (`attempt_id`) REFERENCES `exam_attempts` (`id`)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT `fk_student_answers_question`
    FOREIGN KEY (`question_id`) REFERENCES `questions` (`id`)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT `fk_student_answers_option`
    FOREIGN KEY (`selected_option_id`) REFERENCES `options` (`id`)
    ON DELETE SET NULL ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 10. exam_results
CREATE TABLE IF NOT EXISTS `exam_results` (
  `id` INT UNSIGNED NOT NULL AUTO_INCREMENT,
  `attempt_id` INT UNSIGNED NOT NULL,
  `examination_id` INT UNSIGNED NOT NULL,
  `student_id` INT UNSIGNED NOT NULL,
  `total_questions` INT UNSIGNED NOT NULL DEFAULT 0,
  `answered_questions` INT UNSIGNED NOT NULL DEFAULT 0,
  `correct_answers` INT UNSIGNED NOT NULL DEFAULT 0,
  `incorrect_answers` INT UNSIGNED NOT NULL DEFAULT 0,
  `unanswered_questions` INT UNSIGNED NOT NULL DEFAULT 0,
  `total_marks` INT UNSIGNED NOT NULL DEFAULT 0,
  `marks_obtained` INT UNSIGNED NOT NULL DEFAULT 0,
  `percentage` DECIMAL(5,2) NOT NULL DEFAULT 0.00,
  `result_status` ENUM('pass', 'fail', 'under_review', 'disqualified') NOT NULL DEFAULT 'pass',
  `evaluated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_results_attempt` (`attempt_id`),
  KEY `idx_results_exam` (`examination_id`),
  KEY `idx_results_student` (`student_id`),
  CONSTRAINT `fk_results_attempt`
    FOREIGN KEY (`attempt_id`) REFERENCES `exam_attempts` (`id`)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT `fk_results_exam`
    FOREIGN KEY (`examination_id`) REFERENCES `examinations` (`id`)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT `fk_results_student`
    FOREIGN KEY (`student_id`) REFERENCES `users` (`id`)
    ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 11. proctoring_violations
CREATE TABLE IF NOT EXISTS `proctoring_violations` (
  `id` INT UNSIGNED NOT NULL AUTO_INCREMENT,
  `attempt_id` INT UNSIGNED NOT NULL,
  `examination_id` INT UNSIGNED NOT NULL,
  `student_id` INT UNSIGNED NOT NULL,
  `violation_type` ENUM(
    'looking_away',
    'mobile_phone',
    'multiple_persons',
    'face_missing',
    'face_mismatch',
    'tab_switch',
    'window_focus_loss',
    'keyboard_restriction',
    'final_warning'
  ) NOT NULL,
  `severity` ENUM('normal', 'warning', 'repeated', 'critical') NOT NULL DEFAULT 'warning',
  `description` VARCHAR(500) NOT NULL,
  `confidence_score` DECIMAL(5,4) DEFAULT NULL,
  `voice_alert_played` TINYINT(1) NOT NULL DEFAULT 0,
  `voice_alert_file` VARCHAR(100) DEFAULT NULL,
  `voice_message` VARCHAR(500) DEFAULT NULL,
  `evidence_filename` VARCHAR(255) DEFAULT NULL,
  `review_status` ENUM('pending', 'dismissed', 'confirmed_warning', 'flagged', 'terminated') NOT NULL DEFAULT 'pending',
  `reviewed_by` INT UNSIGNED DEFAULT NULL,
  `review_notes` TEXT DEFAULT NULL,
  `reviewed_at` DATETIME DEFAULT NULL,
  `occurred_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_violations_attempt` (`attempt_id`, `occurred_at`),
  KEY `idx_violations_student` (`student_id`),
  KEY `idx_violations_exam` (`examination_id`),
  KEY `idx_violations_type_severity` (`violation_type`, `severity`),
  KEY `idx_violations_review` (`review_status`),
  CONSTRAINT `fk_violations_attempt`
    FOREIGN KEY (`attempt_id`) REFERENCES `exam_attempts` (`id`)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT `fk_violations_exam`
    FOREIGN KEY (`examination_id`) REFERENCES `examinations` (`id`)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT `fk_violations_student`
    FOREIGN KEY (`student_id`) REFERENCES `users` (`id`)
    ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT `fk_violations_reviewer`
    FOREIGN KEY (`reviewed_by`) REFERENCES `users` (`id`)
    ON DELETE SET NULL ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 12. admin_activity_logs
CREATE TABLE IF NOT EXISTS `admin_activity_logs` (
  `id` INT UNSIGNED NOT NULL AUTO_INCREMENT,
  `admin_id` INT UNSIGNED DEFAULT NULL,
  `action` VARCHAR(120) NOT NULL,
  `entity_type` VARCHAR(60) DEFAULT NULL,
  `entity_id` INT UNSIGNED DEFAULT NULL,
  `details` TEXT DEFAULT NULL,
  `ip_address` VARCHAR(45) DEFAULT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `idx_admin_logs_admin` (`admin_id`, `created_at`),
  KEY `idx_admin_logs_action` (`action`),
  CONSTRAINT `fk_admin_logs_admin`
    FOREIGN KEY (`admin_id`) REFERENCES `users` (`id`)
    ON DELETE SET NULL ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 13. system_settings (Dynamic AI proctoring thresholds managed from Admin UI)
CREATE TABLE IF NOT EXISTS `system_settings` (
  `setting_key` VARCHAR(80) NOT NULL,
  `setting_value` VARCHAR(500) NOT NULL,
  `description` VARCHAR(255) DEFAULT NULL,
  `updated_by` INT UNSIGNED DEFAULT NULL,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`setting_key`),
  CONSTRAINT `fk_system_settings_user`
    FOREIGN KEY (`updated_by`) REFERENCES `users` (`id`)
    ON DELETE SET NULL ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
