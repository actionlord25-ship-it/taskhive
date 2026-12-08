-- =====================================================================
-- TaskHive database schema  (MySQL 5.7+ / 8.x / MariaDB 10.3+)
-- Import:  mysql -u USER -p < database.sql      (or use phpMyAdmin > Import)
-- On shared hosting (Hostinger) create the database in hPanel first, then
-- comment out the CREATE DATABASE / USE lines below and import into it.
-- =====================================================================
CREATE DATABASE IF NOT EXISTS taskhive_db CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE taskhive_db;

-- SAFETY: This schema file intentionally does not DROP existing tables.
-- Import only into a newly-created empty database. For an existing installation,
-- use a reviewed migration; never re-import this initial schema over live data.

CREATE TABLE users (
  id INT PRIMARY KEY AUTO_INCREMENT,
  name VARCHAR(100) NOT NULL,
  username VARCHAR(50) UNIQUE NOT NULL,
  email VARCHAR(100) UNIQUE NOT NULL,
  phone VARCHAR(20),
  password_hash VARCHAR(255) NOT NULL,
  role ENUM('user','advertiser','admin') DEFAULT 'user',
  referral_code VARCHAR(20) UNIQUE,
  referred_by INT NULL,
  balance DECIMAL(10,2) DEFAULT 0.00,
  advertiser_balance DECIMAL(10,2) DEFAULT 0.00,
  total_earned DECIMAL(10,2) DEFAULT 0.00,
  bank_name VARCHAR(100) NULL,
  account_name VARCHAR(100) NULL,
  account_number VARCHAR(20) NULL,
  profile_image VARCHAR(255) NULL,
  theme_preference ENUM('light','dark') DEFAULT 'light' NOT NULL,
  is_banned BOOLEAN DEFAULT FALSE,
  ban_reason VARCHAR(255) NULL,
  notify_tasks BOOLEAN DEFAULT TRUE,
  notify_payouts BOOLEAN DEFAULT TRUE,
  notify_news BOOLEAN DEFAULT FALSE,
  delete_requested BOOLEAN DEFAULT FALSE,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  last_login TIMESTAMP NULL,
  CONSTRAINT fk_users_referred_by FOREIGN KEY (referred_by) REFERENCES users(id) ON DELETE SET NULL,
  INDEX idx_users_role (role),
  INDEX idx_users_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE tasks (
  id INT PRIMARY KEY AUTO_INCREMENT,
  advertiser_id INT NOT NULL,
  title VARCHAR(200) NOT NULL,
  category VARCHAR(50) NOT NULL,
  description TEXT,
  instructions TEXT,
  task_link TEXT NOT NULL,
  reward_per_user INT NOT NULL,
  total_workers_needed INT NOT NULL,
  completed_count INT DEFAULT 0,
  total_cost INT NOT NULL,
  platform_fee INT NOT NULL,
  grand_total INT NOT NULL,
  example_proof_image VARCHAR(255) NULL,
  status ENUM('pending','active','paused','completed','rejected') DEFAULT 'pending',
  rejection_reason TEXT NULL,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  approved_at TIMESTAMP NULL,
  CONSTRAINT fk_tasks_adv FOREIGN KEY (advertiser_id) REFERENCES users(id),
  INDEX idx_tasks_status (status),
  INDEX idx_tasks_category (category)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE task_proofs (
  id INT PRIMARY KEY AUTO_INCREMENT,
  task_id INT NOT NULL,
  user_id INT NOT NULL,
  proof_image VARCHAR(255) NOT NULL,
  proof_hash VARCHAR(64) NULL,
  username_used VARCHAR(100) NOT NULL,
  status ENUM('pending','approved','rejected','flagged') DEFAULT 'pending',
  ai_flag_reason VARCHAR(255) NULL,
  rejection_reason TEXT NULL,
  submitted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  reviewed_at TIMESTAMP NULL,
  reviewed_by INT NULL,
  CONSTRAINT fk_proofs_task FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE,
  CONSTRAINT fk_proofs_user FOREIGN KEY (user_id) REFERENCES users(id),
  CONSTRAINT fk_proofs_reviewer FOREIGN KEY (reviewed_by) REFERENCES users(id),
  INDEX idx_proofs_status (status),
  INDEX idx_proofs_hash (proof_hash),
  INDEX idx_proofs_task_user (task_id, user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE deposits (
  id INT PRIMARY KEY AUTO_INCREMENT,
  advertiser_id INT NOT NULL,
  amount INT NOT NULL,
  method ENUM('paystack_auto','bank_transfer') NOT NULL,
  reference VARCHAR(100) UNIQUE NOT NULL,
  proof_image VARCHAR(255) NULL,
  status ENUM('pending','approved','rejected') DEFAULT 'pending',
  paystack_response TEXT NULL,
  rejection_reason TEXT NULL,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  approved_at TIMESTAMP NULL,
  CONSTRAINT fk_dep_adv FOREIGN KEY (advertiser_id) REFERENCES users(id),
  INDEX idx_dep_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE withdrawals (
  id INT PRIMARY KEY AUTO_INCREMENT,
  user_id INT NOT NULL,
  amount INT NOT NULL,
  fee INT DEFAULT 50,
  net_amount INT NOT NULL,
  bank_name VARCHAR(100) NOT NULL,
  account_name VARCHAR(100) NOT NULL,
  account_number VARCHAR(20) NOT NULL,
  status ENUM('pending','approved','paid','rejected') DEFAULT 'pending',
  rejection_reason TEXT NULL,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  processed_at TIMESTAMP NULL,
  CONSTRAINT fk_wd_user FOREIGN KEY (user_id) REFERENCES users(id),
  INDEX idx_wd_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE referrals (
  id INT PRIMARY KEY AUTO_INCREMENT,
  referrer_id INT NOT NULL,
  referred_id INT NOT NULL,
  bonus_amount INT DEFAULT 100,
  bonus_paid BOOLEAN DEFAULT FALSE,
  lifetime_earnings DECIMAL(10,2) DEFAULT 0.00,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_ref_referrer FOREIGN KEY (referrer_id) REFERENCES users(id),
  CONSTRAINT fk_ref_referred FOREIGN KEY (referred_id) REFERENCES users(id),
  UNIQUE KEY uq_referred (referred_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE check_ins (
  id INT PRIMARY KEY AUTO_INCREMENT,
  user_id INT NOT NULL,
  check_in_date DATE NOT NULL,
  streak INT DEFAULT 1,
  bonus_amount INT DEFAULT 10,
  CONSTRAINT fk_ci_user FOREIGN KEY (user_id) REFERENCES users(id),
  UNIQUE KEY uq_checkin (user_id, check_in_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE transactions (
  id INT PRIMARY KEY AUTO_INCREMENT,
  user_id INT NOT NULL,
  type ENUM('task_earning','referral_bonus','checkin_bonus','deposit','task_posting','withdrawal','withdrawal_fee','platform_fee','refund') NOT NULL,
  amount DECIMAL(10,2) NOT NULL,
  reference VARCHAR(100) NULL,
  description TEXT NULL,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_tx_user FOREIGN KEY (user_id) REFERENCES users(id),
  INDEX idx_tx_user (user_id, created_at),
  INDEX idx_tx_type (type, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE admin_logs (
  id INT PRIMARY KEY AUTO_INCREMENT,
  admin_id INT NOT NULL,
  action VARCHAR(100) NOT NULL,
  target_type VARCHAR(50),
  target_id INT NULL,
  details TEXT NULL,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_log_admin FOREIGN KEY (admin_id) REFERENCES users(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE settings (
  id INT PRIMARY KEY AUTO_INCREMENT,
  key_name VARCHAR(100) UNIQUE NOT NULL,
  key_value TEXT NOT NULL,
  updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE categories (
  id INT PRIMARY KEY AUTO_INCREMENT,
  name VARCHAR(50) UNIQUE NOT NULL,
  icon VARCHAR(50) NULL,
  description VARCHAR(200) NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE notifications (
  id INT PRIMARY KEY AUTO_INCREMENT,
  user_id INT NOT NULL,
  title VARCHAR(150) NOT NULL,
  message VARCHAR(500) NOT NULL,
  is_read BOOLEAN DEFAULT FALSE,
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_notif_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
  INDEX idx_notif_user (user_id, is_read)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- No default administrator is seeded. Create the first admin securely with:
-- flask --app app create-admin

INSERT INTO settings (key_name, key_value) VALUES
 ('platform_commission', '20'),
 ('withdrawal_fee', '50'),
 ('min_withdrawal', '1000'),
 ('referral_bonus', '100'),
 ('referral_commission', '15'),
 ('checkin_bonus', '10'),
 ('min_task_reward', '20'),
 ('max_task_reward', '1000'),
 ('min_workers', '10'),
 ('max_workers', '10000'),
 ('min_deposit', '1000'),
 ('advertiser_review', '0'),
 ('bank_name', ''),
 ('account_name', ''),
 ('account_number', ''),
 ('site_name', 'TaskHive'),
 ('tagline', 'Do Tasks, Earn Instantly. Post Tasks, Grow Faster.'),
 ('contact_email', 'support@taskhive.com'),
 ('whatsapp', ''),
 ('social_facebook', ''),
 ('social_instagram', ''),
 ('social_twitter', ''),
 ('social_youtube', ''),
 ('adsense_client_id', ''),
 ('adsense_slot_adsense_top_banner', ''),
 ('adsense_slot_adsense_in_feed', ''),
 ('adsense_slot_adsense_sidebar', ''),
 ('adsense_slot_adsense_task_detail', ''),
 ('adsense_slot_adsense_wallet', ''),
 ('adsense_slot_adsense_footer', '');

INSERT INTO categories (name, icon, description) VALUES
 ('Instagram', 'instagram', 'Follow, like, comment and share on Instagram'),
 ('TikTok', 'tiktok', 'Follow, like, comment and share on TikTok'),
 ('Facebook', 'facebook', 'Follow pages, like posts and join groups'),
 ('YouTube', 'youtube', 'Subscribe, watch, like and comment on videos'),
 ('Twitter/X', 'twitter', 'Follow, retweet, like and reply on X'),
 ('Website Visit', 'globe', 'Visit a website and complete a short action'),
 ('App Download', 'download', 'Install and open a mobile app'),
 ('Google Review', 'star', 'Leave an honest review on Google Maps');
