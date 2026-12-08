"""TaskHive configuration. All secrets come from the environment / .env file."""
import os
from datetime import timedelta
from dotenv import load_dotenv

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
load_dotenv(os.path.join(BASE_DIR, '.env'))


def _flag(name, default=False):
    v = os.getenv(name)
    return default if v is None else v.strip().lower() in ('1', 'true', 'yes', 'on')


class Config:
    # ---- Core ----
    SECRET_KEY = os.getenv('SECRET_KEY', '')
    SQLALCHEMY_DATABASE_URI = os.getenv(
        'DATABASE_URL', 'mysql+pymysql://root:@127.0.0.1:3306/taskhive_db?charset=utf8mb4')
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {'pool_pre_ping': True, 'pool_recycle': 280}

    # ---- Paystack (never hardcode) ----
    PAYSTACK_SECRET_KEY = os.getenv('PAYSTACK_SECRET_KEY', '')
    PAYSTACK_PUBLIC_KEY = os.getenv('PAYSTACK_PUBLIC_KEY', '')

    # ---- AdSense (slots stay hidden / zero-height while this is empty) ----
    ADSENSE_CLIENT_ID = os.getenv('ADSENSE_CLIENT_ID', '').strip()
    ADSENSE_SLOTS = {
        'adsense_top_banner': os.getenv('ADSENSE_SLOT_TOP_BANNER', ''),
        'adsense_in_feed': os.getenv('ADSENSE_SLOT_IN_FEED', ''),
        'adsense_sidebar': os.getenv('ADSENSE_SLOT_SIDEBAR', ''),
        'adsense_task_detail': os.getenv('ADSENSE_SLOT_TASK_DETAIL', ''),
        'adsense_wallet': os.getenv('ADSENSE_SLOT_WALLET', ''),
        'adsense_footer': os.getenv('ADSENSE_SLOT_FOOTER', ''),
    }

    # ---- Sessions & cookies ----
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    SESSION_COOKIE_SECURE = _flag('SESSION_COOKIE_SECURE', False)   # set True on HTTPS hosting
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = 'Lax'
    REMEMBER_COOKIE_SECURE = _flag('SESSION_COOKIE_SECURE', False)
    REMEMBER_COOKIE_DURATION = timedelta(days=30)
    PERMANENT_SESSION_LIFETIME = timedelta(hours=24)

    # ---- Uploads ----
    MAX_CONTENT_LENGTH = 6 * 1024 * 1024          # hard request cap (files are re-checked at 5MB)
    MAX_IMAGE_BYTES = 5 * 1024 * 1024
    UPLOAD_ROOT = os.path.join(BASE_DIR, 'static', 'uploads')

    # ---- CSRF ----
    WTF_CSRF_TIME_LIMIT = 60 * 60 * 12

    # ---- Reverse proxy (Hostinger / Nginx / LiteSpeed) ----
    TRUST_PROXY = _flag('TRUST_PROXY', True)
