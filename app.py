"""
TaskHive - Micro-Task Marketplace (Flask + MySQL)
Single-file application: models, security helpers, Paystack integration and all routes.
"""
import csv
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from functools import wraps
from urllib.parse import urlparse, quote

import requests
from flask import (Flask, render_template, request, redirect, url_for, flash, jsonify,
                   abort, session, g, Response)
from flask_login import (LoginManager, UserMixin, login_user, logout_user, login_required,
                         current_user)
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect, CSRFError, generate_csrf
from markupsafe import Markup, escape
from PIL import Image
from sqlalchemy import func, or_, desc, case
from sqlalchemy.exc import IntegrityError
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import generate_password_hash, check_password_hash

from config import Config
from icons import icon_svg, CATEGORY_ICON_CHOICES

# ----------------------------------------------------------------------------
# App setup
# ----------------------------------------------------------------------------
app = Flask(__name__)
app.config.from_object(Config)
if len(app.config['SECRET_KEY']) < 16:
    raise RuntimeError('SECRET_KEY is missing or too short. Copy .env.example to .env and set a long random value.')
if app.config['TRUST_PROXY']:
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

Image.MAX_IMAGE_PIXELS = 40_000_000  # decompression-bomb guard
for _d in ('proofs', 'deposits', 'avatars', 'examples'):
    os.makedirs(os.path.join(app.config['UPLOAD_ROOT'], _d), exist_ok=True)

db = SQLAlchemy(app)
csrf = CSRFProtect(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'
login_manager.login_message = 'Please log in to continue.'
login_manager.login_message_category = 'error'

# ----------------------------------------------------------------------------
# Constants
# ----------------------------------------------------------------------------
BANKS = ['Access Bank', 'Citibank Nigeria', 'Ecobank Nigeria', 'Fidelity Bank', 'First Bank of Nigeria',
         'First City Monument Bank (FCMB)', 'Globus Bank', 'Guaranty Trust Bank (GTBank)', 'Heritage Bank',
         'Keystone Bank', 'Kuda Microfinance Bank', 'Moniepoint Microfinance Bank', 'OPay', 'PalmPay',
         'Polaris Bank', 'Providus Bank', 'Stanbic IBTC Bank', 'Standard Chartered Bank', 'Sterling Bank',
         'SunTrust Bank', 'Titan Trust Bank', 'Union Bank of Nigeria', 'United Bank for Africa (UBA)',
         'Unity Bank', 'VFD Microfinance Bank', 'Wema Bank', 'Zenith Bank']

CREDIT_TYPES = {'task_earning', 'referral_bonus', 'checkin_bonus', 'deposit', 'refund'}
EARN_TYPES = ('task_earning', 'referral_bonus', 'checkin_bonus')
TX_LABELS = {'task_earning': 'Task earning', 'referral_bonus': 'Referral', 'checkin_bonus': 'Daily check-in',
             'deposit': 'Deposit', 'task_posting': 'Task posting', 'withdrawal': 'Withdrawal',
             'withdrawal_fee': 'Withdrawal fee', 'platform_fee': 'Platform fee', 'refund': 'Refund / credit'}

DEFAULT_SETTINGS = {
    'platform_commission': '20', 'withdrawal_fee': '50', 'min_withdrawal': '1000', 'referral_bonus': '100',
    'referral_commission': '15', 'checkin_bonus': '10', 'min_task_reward': '20', 'max_task_reward': '1000',
    'min_workers': '10', 'max_workers': '10000', 'min_deposit': '1000', 'advertiser_review': '0',
    'bank_name': '', 'account_name': '', 'account_number': '', 'site_name': 'TaskHive',
    'tagline': 'Do Tasks, Earn Instantly. Post Tasks, Grow Faster.', 'contact_email': 'support@taskhive.com',
    'whatsapp': '', 'social_facebook': '', 'social_instagram': '', 'social_twitter': '', 'social_youtube': '',
    'adsense_client_id': '',
}
AD_SLOT_NAMES = ['adsense_top_banner', 'adsense_in_feed', 'adsense_sidebar', 'adsense_task_detail',
                 'adsense_wallet', 'adsense_footer']

NAV = {
    'user': [('user_dashboard', 'Dashboard', 'grid'), ('user_browse', 'Browse Tasks', 'search'),
             ('user_submissions', 'My Submissions', 'inbox'), ('user_wallet', 'Wallet & Earnings', 'wallet'),
             ('user_referrals', 'Referrals', 'gift'), ('user_leaderboard', 'Leaderboard', 'trophy'),
             ('profile', 'Profile', 'user'), ('user_settings', 'Settings', 'settings'), ('user_help', 'Help', 'help')],
    'advertiser': [('advertiser_dashboard', 'Dashboard', 'grid'), ('advertiser_post_task', 'Post New Task', 'plus'),
                   ('advertiser_tasks', 'My Tasks', 'list'), ('advertiser_submissions', 'Submissions Review', 'inbox'),
                   ('advertiser_wallet', 'Wallet & Deposit', 'wallet'), ('advertiser_analytics', 'Analytics', 'bar-chart'),
                   ('profile', 'Profile', 'user')],
    'admin': [('admin_dashboard', 'Dashboard Analytics', 'grid'), ('admin_users', 'Users Management', 'users'),
              ('admin_tasks', 'Tasks Management', 'layers'), ('admin_proofs', 'Proofs Verification Center', 'shield'),
              ('admin_deposits', 'Deposits Verification', 'credit-card'),
              ('admin_withdrawals', 'Withdrawals Management', 'wallet'), ('admin_categories', 'Categories', 'tag'),
              ('admin_referrals', 'Referral Logs', 'gift'), ('admin_logs', 'Admin Logs', 'file'),
              ('admin_reports', 'Reports & Revenue', 'bar-chart'), ('admin_settings', 'Settings', 'settings'),
              ('profile', 'Profile', 'user')],
}

EMAIL_RE = re.compile(r'^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$')
USERNAME_RE = re.compile(r'^[A-Za-z0-9_]{3,20}$')
PHONE_RE = re.compile(r'^\d{10,15}$')
ACCOUNT_RE = re.compile(r'^\d{10}$')
ADS_CLIENT_RE = re.compile(r'^ca-pub-\d{8,24}$')
TAG_RE = re.compile(r'<[^>]*>')
CTRL_RE = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f]')


# ----------------------------------------------------------------------------
# Models
# ----------------------------------------------------------------------------
def utcnow():
    return datetime.utcnow()


class User(UserMixin, db.Model):
    __tablename__ = 'users'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    username = db.Column(db.String(50), unique=True, nullable=False)
    email = db.Column(db.String(100), unique=True, nullable=False)
    phone = db.Column(db.String(20))
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.Enum('user', 'advertiser', 'admin', name='user_role'), default='user')
    referral_code = db.Column(db.String(20), unique=True)
    referred_by = db.Column(db.Integer, db.ForeignKey('users.id'))
    balance = db.Column(db.Numeric(10, 2), default=Decimal('0.00'))
    advertiser_balance = db.Column(db.Numeric(10, 2), default=Decimal('0.00'))
    total_earned = db.Column(db.Numeric(10, 2), default=Decimal('0.00'))
    bank_name = db.Column(db.String(100))
    account_name = db.Column(db.String(100))
    account_number = db.Column(db.String(20))
    profile_image = db.Column(db.String(255))
    theme_preference = db.Column(db.Enum('light', 'dark', name='theme_pref'), default='light', nullable=False)
    is_banned = db.Column(db.Boolean, default=False)
    ban_reason = db.Column(db.String(255))
    notify_tasks = db.Column(db.Boolean, default=True)
    notify_payouts = db.Column(db.Boolean, default=True)
    notify_news = db.Column(db.Boolean, default=False)
    delete_requested = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=utcnow)
    last_login = db.Column(db.DateTime)

    @property
    def first_name(self):
        return (self.name or '').split(' ')[0] or self.username

    @property
    def has_bank(self):
        return bool(self.bank_name and self.account_name and self.account_number)


class Task(db.Model):
    __tablename__ = 'tasks'
    id = db.Column(db.Integer, primary_key=True)
    advertiser_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    category = db.Column(db.String(50), nullable=False)
    description = db.Column(db.Text)
    instructions = db.Column(db.Text)
    task_link = db.Column(db.Text, nullable=False)
    reward_per_user = db.Column(db.Integer, nullable=False)
    total_workers_needed = db.Column(db.Integer, nullable=False)
    completed_count = db.Column(db.Integer, default=0)
    total_cost = db.Column(db.Integer, nullable=False)
    platform_fee = db.Column(db.Integer, nullable=False)
    grand_total = db.Column(db.Integer, nullable=False)
    example_proof_image = db.Column(db.String(255))
    status = db.Column(db.Enum('pending', 'active', 'paused', 'completed', 'rejected', name='task_status'),
                       default='pending')
    rejection_reason = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=utcnow)
    approved_at = db.Column(db.DateTime)
    advertiser = db.relationship('User', foreign_keys=[advertiser_id])
    proofs = db.relationship('TaskProof', backref='task', cascade='all, delete-orphan', passive_deletes=True)


class TaskProof(db.Model):
    __tablename__ = 'task_proofs'
    id = db.Column(db.Integer, primary_key=True)
    task_id = db.Column(db.Integer, db.ForeignKey('tasks.id', ondelete='CASCADE'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    proof_image = db.Column(db.String(255), nullable=False)
    proof_hash = db.Column(db.String(64))
    username_used = db.Column(db.String(100), nullable=False)
    status = db.Column(db.Enum('pending', 'approved', 'rejected', 'flagged', name='proof_status'), default='pending')
    ai_flag_reason = db.Column(db.String(255))
    rejection_reason = db.Column(db.Text)
    submitted_at = db.Column(db.DateTime, default=utcnow)
    reviewed_at = db.Column(db.DateTime)
    reviewed_by = db.Column(db.Integer, db.ForeignKey('users.id'))
    user = db.relationship('User', foreign_keys=[user_id])
    reviewer = db.relationship('User', foreign_keys=[reviewed_by])


class Deposit(db.Model):
    __tablename__ = 'deposits'
    id = db.Column(db.Integer, primary_key=True)
    advertiser_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    amount = db.Column(db.Integer, nullable=False)
    method = db.Column(db.Enum('paystack_auto', 'bank_transfer', name='deposit_method'), nullable=False)
    reference = db.Column(db.String(100), unique=True, nullable=False)
    proof_image = db.Column(db.String(255))
    status = db.Column(db.Enum('pending', 'approved', 'rejected', name='deposit_status'), default='pending')
    paystack_response = db.Column(db.Text)
    rejection_reason = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=utcnow)
    approved_at = db.Column(db.DateTime)
    advertiser = db.relationship('User', foreign_keys=[advertiser_id])


class Withdrawal(db.Model):
    __tablename__ = 'withdrawals'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    amount = db.Column(db.Integer, nullable=False)
    fee = db.Column(db.Integer, default=50)
    net_amount = db.Column(db.Integer, nullable=False)
    bank_name = db.Column(db.String(100), nullable=False)
    account_name = db.Column(db.String(100), nullable=False)
    account_number = db.Column(db.String(20), nullable=False)
    status = db.Column(db.Enum('pending', 'approved', 'paid', 'rejected', name='wd_status'), default='pending')
    rejection_reason = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=utcnow)
    processed_at = db.Column(db.DateTime)
    user = db.relationship('User', foreign_keys=[user_id])


class Referral(db.Model):
    __tablename__ = 'referrals'
    id = db.Column(db.Integer, primary_key=True)
    referrer_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    referred_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, unique=True)
    bonus_amount = db.Column(db.Integer, default=100)
    bonus_paid = db.Column(db.Boolean, default=False)
    lifetime_earnings = db.Column(db.Numeric(10, 2), default=Decimal('0.00'))
    created_at = db.Column(db.DateTime, default=utcnow)
    referrer = db.relationship('User', foreign_keys=[referrer_id])
    referred = db.relationship('User', foreign_keys=[referred_id])


class CheckIn(db.Model):
    __tablename__ = 'check_ins'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    check_in_date = db.Column(db.Date, nullable=False)
    streak = db.Column(db.Integer, default=1)
    bonus_amount = db.Column(db.Integer, default=10)
    __table_args__ = (db.UniqueConstraint('user_id', 'check_in_date', name='uq_checkin'),)


class Transaction(db.Model):
    __tablename__ = 'transactions'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    type = db.Column(db.Enum('task_earning', 'referral_bonus', 'checkin_bonus', 'deposit', 'task_posting',
                             'withdrawal', 'withdrawal_fee', 'platform_fee', 'refund', name='tx_type'), nullable=False)
    amount = db.Column(db.Numeric(10, 2), nullable=False)
    reference = db.Column(db.String(100))
    description = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=utcnow)
    user = db.relationship('User', foreign_keys=[user_id])

    @property
    def is_credit(self):
        return self.type in CREDIT_TYPES


class AdminLog(db.Model):
    __tablename__ = 'admin_logs'
    id = db.Column(db.Integer, primary_key=True)
    admin_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    action = db.Column(db.String(100), nullable=False)
    target_type = db.Column(db.String(50))
    target_id = db.Column(db.Integer)
    details = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=utcnow)
    admin = db.relationship('User', foreign_keys=[admin_id])


class Setting(db.Model):
    __tablename__ = 'settings'
    id = db.Column(db.Integer, primary_key=True)
    key_name = db.Column(db.String(100), unique=True, nullable=False)
    key_value = db.Column(db.Text, nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)


class Category(db.Model):
    __tablename__ = 'categories'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), unique=True, nullable=False)
    icon = db.Column(db.String(50))
    description = db.Column(db.String(200))


class Notification(db.Model):
    __tablename__ = 'notifications'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), nullable=False)
    title = db.Column(db.String(150), nullable=False)
    message = db.Column(db.String(500), nullable=False)
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=utcnow)


@login_manager.user_loader
def load_user(user_id):
    try:
        return db.session.get(User, int(user_id))
    except (ValueError, TypeError):
        return None


# ----------------------------------------------------------------------------
# Generic helpers
# ----------------------------------------------------------------------------
def D(v):
    try:
        return Decimal(str(v if v not in (None, '') else 0))
    except Exception:
        return Decimal('0')


def q2(v):
    return D(v).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def naira(v):
    v = D(v)
    return f'₦{int(v):,}' if v == v.to_integral_value() else f'₦{v:,.2f}'


def wat(dt):
    return dt + timedelta(hours=1) if dt else None          # Nigeria = UTC+1


def wat_today():
    return wat(utcnow()).date()


def day_start_utc(days_back=0):
    d = wat(utcnow()).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days_back)
    return d - timedelta(hours=1)


def clean_text(s, maxlen=2000):
    s = CTRL_RE.sub('', TAG_RE.sub('', (s or '')))
    return s.strip()[:maxlen]


def safe_next(target):
    if target and target.startswith('/') and not target.startswith('//') and '\\' not in target:
        return target
    return None


def safe_back(default='index'):
    ref = request.referrer
    if ref:
        p = urlparse(ref)
        if p.netloc == request.host:
            return p.path + ('?' + p.query if p.query else '')
    return url_for(default)


def to_int(v, default=None):
    try:
        s = str(v).strip().replace(',', '')
        return int(s) if re.fullmatch(r'-?\d+', s) else default
    except Exception:
        return default


def all_settings():
    if 'settings_cache' not in g:
        try:
            g.settings_cache = {s.key_name: s.key_value for s in Setting.query.all()}
        except Exception:
            db.session.rollback()
            g.settings_cache = {}
    return g.settings_cache


def setting(key, default=''):
    v = all_settings().get(key)
    if v is None:
        v = DEFAULT_SETTINGS.get(key, default)
    return v


def sdec(key):
    return D(setting(key) or 0)


def sint(key):
    return int(D(setting(key) or 0))


def set_setting(key, value):
    row = Setting.query.filter_by(key_name=key).first()
    if row:
        row.key_value = str(value)
    else:
        db.session.add(Setting(key_name=key, key_value=str(value)))
    g.pop('settings_cache', None)


def get_categories():
    if 'cats' not in g:
        g.cats = Category.query.order_by(Category.id).all()
    return g.cats


def cat_icon(name):
    for c in get_categories():
        if c.name == name:
            return c.icon or 'tag'
    return 'tag'


def avatar_url(u):
    if isinstance(u, dict):
        u = type('Anon', (), u)
    img = getattr(u, 'profile_image', None)
    if img:
        return url_for('static', filename=img)
    name = (getattr(u, 'name', None) or getattr(u, 'username', None) or '?').strip()
    parts = name.split()
    initials = (parts[0][0] + (parts[1][0] if len(parts) > 1 else '')).upper()
    hue = int(hashlib.md5(name.encode()).hexdigest()[:4], 16) % 360
    svg = (f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'><rect width='64' height='64' "
           f"fill='hsl({hue},65%,45%)'/><text x='32' y='41' font-family='Arial,sans-serif' font-size='26' "
           f"font-weight='700' fill='white' text-anchor='middle'>{initials}</text></svg>")
    return 'data:image/svg+xml;utf8,' + quote(svg)


def site_info():
    return {'name': setting('site_name'), 'tagline': setting('tagline'), 'email': setting('contact_email'),
            'whatsapp': setting('whatsapp'), 'facebook': setting('social_facebook'),
            'instagram': setting('social_instagram'), 'twitter': setting('social_twitter'),
            'youtube': setting('social_youtube')}


def ads_config():
    cid = (setting('adsense_client_id') or app.config['ADSENSE_CLIENT_ID'] or '').strip()
    if not ADS_CLIENT_RE.match(cid):
        cid = ''
    slots = {n: (setting('adsense_slot_' + n) or app.config['ADSENSE_SLOTS'].get(n, '')).strip() for n in AD_SLOT_NAMES}
    return {'client': cid, 'slots': slots}


def log_admin(action, target_type=None, target_id=None, details=None):
    db.session.add(AdminLog(admin_id=current_user.id, action=action[:100], target_type=target_type,
                            target_id=target_id, details=(details or '')[:2000]))


def notify(user_id, title, message, kind='tasks'):
    u = db.session.get(User, user_id)
    if u and getattr(u, 'notify_' + kind, True):
        db.session.add(Notification(user_id=user_id, title=title[:150], message=message[:500]))


def add_tx(user_id, type_, amount, reference=None, description=None):
    db.session.add(Transaction(user_id=user_id, type=type_, amount=q2(amount), reference=reference,
                               description=description))


def lock_user(uid):
    return User.query.filter_by(id=uid).with_for_update().first()


def referral_code_unique():
    alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
    while True:
        code = 'TH-' + ''.join(secrets.choice(alphabet) for _ in range(6))
        if not User.query.filter_by(referral_code=code).first():
            return code


# ---- simple in-memory rate limiter (per process) ----------------------------
_RATE = {}


def rl_count(key, window):
    now = time.time()
    hits = [t for t in _RATE.get(key, []) if now - t < window]
    if hits:
        _RATE[key] = hits
    else:
        _RATE.pop(key, None)
    if len(_RATE) > 5000:                       # opportunistic cleanup
        for k in list(_RATE.keys())[:2500]:
            _RATE.pop(k, None)
    return len(hits)


def rl_hit(key):
    _RATE.setdefault(key, []).append(time.time())


def rl_reset(key):
    _RATE.pop(key, None)


def client_ip():
    return request.remote_addr or 'unknown'


# ---- image validation & saving ---------------------------------------------
ALLOWED_EXT = {'jpg', 'jpeg', 'png'}
ALLOWED_MIME = {'image/jpeg', 'image/png'}


def save_image(file, folder):
    """Validate (ext, mime, size, Pillow verify) and store under uuid name. Returns (relpath, sha256, (w, h))."""
    if not file or not file.filename:
        raise ValueError('Please choose an image file.')
    ext = file.filename.rsplit('.', 1)[-1].lower() if '.' in file.filename else ''
    if ext not in ALLOWED_EXT:
        raise ValueError('Only JPG, JPEG or PNG images are allowed.')
    if (file.mimetype or '').lower() not in ALLOWED_MIME:
        raise ValueError('Invalid file type. Upload a real JPG or PNG image.')
    data = file.read(app.config['MAX_IMAGE_BYTES'] + 1)
    if len(data) > app.config['MAX_IMAGE_BYTES']:
        raise ValueError('Image is too large. Maximum size is 5MB.')
    if len(data) < 100:
        raise ValueError('The image file is empty or corrupted.')
    try:
        im = Image.open(io.BytesIO(data))
        im.verify()
        im = Image.open(io.BytesIO(data))
        fmt, size = im.format, im.size
    except Exception:
        raise ValueError('The uploaded file is not a valid image.')
    if fmt not in ('JPEG', 'PNG'):
        raise ValueError('Only JPG, JPEG or PNG images are allowed.')
    name = uuid.uuid4().hex + ('.png' if fmt == 'PNG' else '.jpg')
    with open(os.path.join(app.config['UPLOAD_ROOT'], folder, name), 'wb') as fh:
        fh.write(data)
    return f'uploads/{folder}/{name}', hashlib.sha256(data).hexdigest(), size


def remove_upload(rel):
    try:
        if rel and rel.startswith('uploads/'):
            os.remove(os.path.join(app.root_path, 'static', rel))
    except OSError:
        pass


# ---- access control ---------------------------------------------------------
def role_required(*roles):
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            if not current_user.is_authenticated:
                return login_manager.unauthorized()
            if current_user.role not in roles:
                abort(403)
            return fn(*a, **kw)
        return wrapper
    return deco


def admin_required(fn):
    """@login_required + role check (403 otherwise)."""
    @wraps(fn)
    @login_required
    def wrapper(*a, **kw):
        if current_user.role != 'admin':
            abort(403)
        return fn(*a, **kw)
    return wrapper


# ---- pagination helpers -----------------------------------------------------
def page_arg():
    return max(1, to_int(request.args.get('page'), 1) or 1)


def reserved_map(task_ids):
    """Number of pending/flagged proofs per task (these hold a slot until reviewed)."""
    if not task_ids:
        return {}
    rows = (db.session.query(TaskProof.task_id, func.count(TaskProof.id))
            .filter(TaskProof.task_id.in_(task_ids), TaskProof.status.in_(['pending', 'flagged']))
            .group_by(TaskProof.task_id).all())
    return {tid: n for tid, n in rows}


def decorate_tasks(tasks):
    rm = reserved_map([t.id for t in tasks])
    for t in tasks:
        t.reserved = rm.get(t.id, 0)
        t.slots_left = max(0, t.total_workers_needed - (t.completed_count or 0) - t.reserved)
        t.progress = min(100, int(((t.completed_count or 0) + t.reserved) * 100 / max(1, t.total_workers_needed)))
    return tasks


def count_by(model, col, **filters):
    q = db.session.query(col, func.count(model.id))
    for k, v in filters.items():
        q = q.filter(getattr(model, k) == v)
    return dict(q.group_by(col).all())


# ---- wallet / earning logic -------------------------------------------------
def approve_proof(proof, reviewer):
    """Approve a proof, pay the worker, referral bonus + commission. Caller commits. Returns (ok, message)."""
    proof = TaskProof.query.filter_by(id=proof.id).with_for_update().first()
    if not proof or proof.status not in ('pending', 'flagged'):
        return False, 'Proof was already reviewed.'
    task = Task.query.filter_by(id=proof.task_id).with_for_update().first()
    if task.completed_count >= task.total_workers_needed:
        return False, f'Task #{task.id} already has all the workers it needs.'
    worker = lock_user(proof.user_id)
    reward = D(task.reward_per_user)
    worker.balance = D(worker.balance) + reward
    worker.total_earned = D(worker.total_earned) + reward
    add_tx(worker.id, 'task_earning', reward, f'TASK-{task.id}-P{proof.id}', f'Approved: {task.title}')
    proof.status = 'approved'
    proof.reviewed_at = utcnow()
    proof.reviewed_by = reviewer.id
    proof.rejection_reason = None
    task.completed_count = (task.completed_count or 0) + 1
    if task.completed_count >= task.total_workers_needed:
        task.status = 'completed'
    notify(worker.id, 'Proof approved', f'You earned {naira(reward)} for "{task.title}".', 'payouts')
    ref = Referral.query.filter_by(referred_id=worker.id).first()
    if ref:
        referrer = lock_user(ref.referrer_id)
        if referrer and not referrer.is_banned:
            if not ref.bonus_paid:
                bonus = sdec('referral_bonus')
                if bonus > 0:
                    referrer.balance = D(referrer.balance) + bonus
                    referrer.total_earned = D(referrer.total_earned) + bonus
                    add_tx(referrer.id, 'referral_bonus', bonus, f'REFBONUS-{worker.id}',
                           f'Referral bonus: {worker.username} completed their first task')
                    notify(referrer.id, 'Referral bonus', f'{worker.username} completed a first task. You got {naira(bonus)}.', 'payouts')
                ref.bonus_paid = True
                ref.bonus_amount = int(bonus)
            comm = q2(reward * sdec('referral_commission') / 100)
            if comm > 0:
                referrer.balance = D(referrer.balance) + comm
                referrer.total_earned = D(referrer.total_earned) + comm
                ref.lifetime_earnings = D(ref.lifetime_earnings) + comm
                add_tx(referrer.id, 'referral_bonus', comm, f'REFCOMM-{proof.id}',
                       f'Referral commission from {worker.username}')
    return True, 'Approved'


def reject_proof(proof, reviewer, reason):
    proof = TaskProof.query.filter_by(id=proof.id).with_for_update().first()
    if not proof or proof.status not in ('pending', 'flagged'):
        return False, 'Proof was already reviewed.'
    proof.status = 'rejected'
    proof.rejection_reason = clean_text(reason, 500)
    proof.reviewed_at = utcnow()
    proof.reviewed_by = reviewer.id            # the slot is released automatically (pending count drops)
    notify(proof.user_id, 'Proof rejected', f'Your proof for "{proof.task.title}" was rejected: {proof.rejection_reason}')
    return True, 'Rejected'


def earnings_series(user_id, days):
    start = day_start_utc(days - 1)
    rows = Transaction.query.filter(Transaction.user_id == user_id, Transaction.type.in_(EARN_TYPES),
                                    Transaction.created_at >= start).all()
    buckets = {}
    for r in rows:
        k = wat(r.created_at).date()
        buckets[k] = buckets.get(k, Decimal('0')) + D(r.amount)
    labels, values = [], []
    for i in range(days - 1, -1, -1):
        d = wat_today() - timedelta(days=i)
        labels.append(d.strftime('%d %b'))
        values.append(float(buckets.get(d, 0)))
    return {'labels': labels, 'data': values}


def sum_col(col, *conds):
    q = db.session.query(func.coalesce(func.sum(col), 0))
    for c in conds:
        q = q.filter(c)
    return D(q.scalar())


def platform_profit():
    fees = sum_col(Task.platform_fee, Task.status != 'rejected')
    wfees = sum_col(Withdrawal.fee, Withdrawal.status.in_(['approved', 'paid']))
    return fees, wfees, fees + wfees


# ----------------------------------------------------------------------------
# Template globals / filters / hooks
# ----------------------------------------------------------------------------
def qurl(**kw):
    """URL of the current endpoint with query-string changes (used for tabs, filters, pagination)."""
    args = request.args.to_dict()
    if 'page' not in kw:
        args.pop('page', None)
    args.update(kw)
    args = {k: v for k, v in args.items() if v not in (None, '')}
    return url_for(request.endpoint, **{**(request.view_args or {}), **args})


def badge(status, label=None):
    s = str(status)
    return Markup('<span class="badge b-%s">%s</span>' % (escape(s), escape(label or s.replace('_', ' ').title())))


def csrf_field():
    return Markup('<input type="hidden" name="csrf_token" value="%s">' % generate_csrf())


def empty_state(msg, ic='inbox'):
    return Markup('<div class="empty">%s<p>%s</p></div>' % (icon_svg(ic, 40), escape(msg)))


def pager(p):
    if not p or p.pages <= 1:
        return Markup('')
    out = ['<nav class="pager" aria-label="Pagination">']
    if p.has_prev:
        out.append('<a class="pg" href="%s">&laquo; Prev</a>' % escape(qurl(page=p.prev_num)))
    for n in p.iter_pages(left_edge=1, right_edge=1, left_current=1, right_current=2):
        if n is None:
            out.append('<span class="pg gap">&hellip;</span>')
        elif n == p.page:
            out.append('<span class="pg on">%d</span>' % n)
        else:
            out.append('<a class="pg" href="%s">%d</a>' % (escape(qurl(page=n)), n))
    if p.has_next:
        out.append('<a class="pg" href="%s">Next &raquo;</a>' % escape(qurl(page=p.next_num)))
    out.append('</nav>')
    return Markup(''.join(out))


app.jinja_env.globals.update(badge=badge, csrf_field=csrf_field, empty=empty_state, pager=pager)


@app.context_processor
def inject_theme():
    return dict(user_theme=current_user.theme_preference if current_user.is_authenticated else 'light')


@app.context_processor
def inject_globals():
    def unread():
        return Notification.query.filter_by(user_id=current_user.id, is_read=False).count()

    def recent_notifs():
        return Notification.query.filter_by(user_id=current_user.id).order_by(desc(Notification.id)).limit(8).all()

    nav = NAV.get(current_user.role, []) if current_user.is_authenticated else []
    return dict(icon=icon_svg, site=site_info(), ads=ads_config(), cat_icon=cat_icon, avatar=avatar_url,
                nav_items=nav, unread_count=unread, recent_notifs=recent_notifs, qurl=qurl,
                page_url=lambda n: qurl(page=n), banks=BANKS, categories=get_categories,
                icon_choices=CATEGORY_ICON_CHOICES, tx_label=lambda t: TX_LABELS.get(t, t),
                impersonating=bool(session.get('impersonator_id')), setting=setting, now_year=utcnow().year)


app.jinja_env.filters['naira'] = naira
app.jinja_env.filters['dt'] = lambda v, f='%d %b %Y, %I:%M %p': wat(v).strftime(f) if v else '—'
app.jinja_env.filters['dshort'] = lambda v: wat(v).strftime('%d %b %Y') if v else '—'
app.jinja_env.filters['lines'] = lambda s: [l.strip() for l in (s or '').splitlines() if l.strip()]
app.jinja_env.filters['mask'] = lambda s: ('•' * max(0, len(s or '') - 4)) + (s or '')[-4:]


@app.before_request
def block_banned():
    if current_user.is_authenticated and current_user.is_banned and not session.get('impersonator_id'):
        reason = current_user.ban_reason or 'Violation of platform rules'
        logout_user()
        session.clear()
        flash(f'Your account has been suspended. Reason: {reason}', 'error')
        return redirect(url_for('login'))


@app.after_request
def security_headers(resp):
    resp.headers.setdefault('X-Content-Type-Options', 'nosniff')
    resp.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
    resp.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
    resp.headers.setdefault('Permissions-Policy', 'camera=(), microphone=(), geolocation=()')
    if request.endpoint not in ('static',) and current_user.is_authenticated:
        resp.headers.setdefault('Cache-Control', 'no-store')
    return resp


def wants_json():
    return request.path.startswith('/api/') or request.is_json or 'application/json' in request.headers.get('Accept', '')


@app.errorhandler(CSRFError)
def csrf_error(e):
    if wants_json():
        return jsonify(success=False, message='Your session expired. Please refresh the page.'), 400
    flash('Your session expired. Please try again.', 'error')
    return redirect(safe_back())


@app.errorhandler(413)
def too_large(e):
    if wants_json():
        return jsonify(success=False, message='File too large (max 5MB).'), 413
    flash('That file is too large. Maximum size is 5MB.', 'error')
    return redirect(safe_back())


@app.errorhandler(403)
def err403(e):
    return render_template('error.html', code=403, title='Access denied',
                           message='You do not have permission to view this page.'), 403


@app.errorhandler(404)
def err404(e):
    return render_template('error.html', code=404, title='Page not found',
                           message='The page you are looking for does not exist or was moved.'), 404


@app.errorhandler(500)
def err500(e):
    db.session.rollback()
    return render_template('error.html', code=500, title='Something went wrong',
                           message='An unexpected error occurred. Please try again shortly.'), 500


# ============================================================================
# PUBLIC PAGES
# ============================================================================
ROLE_HOME = {'user': 'user_dashboard', 'advertiser': 'advertiser_dashboard', 'admin': 'admin_dashboard'}


@app.route('/')
def index():
    paid = sum_col(Withdrawal.net_amount, Withdrawal.status == 'paid')
    stats = {
        'users': User.query.filter(User.role != 'admin').count(),
        'paid': int(paid),
        'completed': TaskProof.query.filter_by(status='approved').count(),
        'active': Task.query.filter_by(status='active').count(),
    }
    tasks = decorate_tasks(Task.query.filter_by(status='active').order_by(desc(Task.id)).limit(8).all())
    ticker = (Withdrawal.query.filter(Withdrawal.status.in_(['approved', 'paid']))
              .order_by(desc(Withdrawal.id)).limit(12).all())
    return render_template('index.html', stats=stats, tasks=tasks, ticker=ticker, cats=get_categories())


@app.route('/marketplace')
def marketplace():
    cat = request.args.get('category', '')
    q = Task.query.filter_by(status='active')
    if cat:
        q = q.filter(Task.category == cat)
    p = q.order_by(desc(Task.id)).paginate(page=page_arg(), per_page=12, error_out=False)
    decorate_tasks(p.items)
    return render_template('marketplace.html', p=p, cat=cat)


@app.route('/<any(terms,privacy,contact):page>')
def legal(page):
    return render_template('legal.html', page=page)


@app.route('/dashboard')
@login_required
def dashboard():
    return redirect(url_for(ROLE_HOME[current_user.role]))


# ============================================================================
# AUTH
# ============================================================================
def next_allowed(nxt, role):
    nxt = safe_next(nxt)
    if not nxt:
        return None
    for prefix, r in (('/admin', 'admin'), ('/advertiser', 'advertiser')):
        if nxt.startswith(prefix) and role != r:
            return None
    if nxt.startswith('/user') and role != 'user':
        return None
    return nxt


@app.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    form = {'role': request.args.get('role', 'user'), 'referral_code': (request.args.get('ref') or '').strip().upper()}
    if request.method == 'POST':
        f = request.form
        form = {k: f.get(k, '').strip() for k in ('role', 'name', 'username', 'email', 'phone', 'referral_code')}
        form['referral_code'] = form['referral_code'].upper()
        password, confirm = f.get('password', ''), f.get('confirm_password', '')
        errors = []
        role = form['role'] if form['role'] in ('user', 'advertiser') else 'user'
        form['role'] = role
        name = clean_text(form['name'], 100)
        username = form['username']
        email = form['email'].lower()
        phone = re.sub(r'[\s\-()]', '', form['phone']).lstrip('+')
        if len(name) < 2:
            errors.append('Please enter your full name.')
        if not USERNAME_RE.match(username):
            errors.append('Username must be 3-20 characters: letters, numbers and underscore only.')
        elif User.query.filter(func.lower(User.username) == username.lower()).first():
            errors.append('That username is already taken.')
        if not EMAIL_RE.match(email) or len(email) > 100:
            errors.append('Please enter a valid email address.')
        elif User.query.filter(func.lower(User.email) == email).first():
            errors.append('That email is already registered.')
        if not PHONE_RE.match(phone):
            errors.append('Phone number must be 10-15 digits (e.g. 08012345678).')
        if len(password) < 8 or not re.search(r'[A-Za-z]', password) or not re.search(r'\d', password):
            errors.append('Password must be at least 8 characters and contain a letter and a number.')
        if password != confirm:
            errors.append('Passwords do not match.')
        referrer = None
        if form['referral_code']:
            referrer = User.query.filter_by(referral_code=form['referral_code']).first()
            if not referrer:
                errors.append('That referral code does not exist.')
        if not f.get('terms'):
            errors.append('You must accept the Terms and Privacy Policy.')
        rkey = f'reg:{client_ip()}'
        if rl_count(rkey, 3600) >= 10:
            errors.append('Too many sign-ups from this network. Please try again later.')
        if errors:
            for e in errors:
                flash(e, 'error')
            return render_template('register.html', form=form)
        rl_hit(rkey)
        user = User(name=name, username=username, email=email, phone=phone, role=role,
                    password_hash=generate_password_hash(password, method='pbkdf2:sha256'),
                    referral_code=referral_code_unique(), theme_preference='light')
        try:
            db.session.add(user)
            db.session.flush()
            if referrer:
                user.referred_by = referrer.id
                db.session.add(Referral(referrer_id=referrer.id, referred_id=user.id,
                                        bonus_amount=sint('referral_bonus')))
                notify(referrer.id, 'New referral', f'{user.username} joined with your referral code.')
            notify(user.id, 'Welcome to TaskHive', 'Your account is ready. Complete your profile to get started.')
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            flash('That username or email is already registered.', 'error')
            return render_template('register.html', form=form)
        login_user(user)
        session.permanent = True
        flash('Welcome to TaskHive! Your account has been created.', 'success')
        return redirect(url_for(ROLE_HOME[user.role]))
    return render_template('register.html', form=form)


@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard'))
    ident = ''
    if request.method == 'POST':
        key = f'login:{client_ip()}'
        ident = request.form.get('identifier', '').strip()
        if rl_count(key, 900) >= 5:
            flash('Too many failed attempts. Please wait 15 minutes and try again.', 'error')
            return render_template('login.html', identifier=ident), 429
        pw = request.form.get('password', '')
        user = None
        if ident:
            user = User.query.filter(or_(func.lower(User.email) == ident.lower(),
                                         func.lower(User.username) == ident.lower())).first()
        if not user or not check_password_hash(user.password_hash, pw):
            rl_hit(key)
            left = max(0, 5 - rl_count(key, 900))
            flash(f'Invalid email/username or password. {left} attempt(s) left.', 'error')
            return render_template('login.html', identifier=ident)
        if user.is_banned:
            flash(f'Your account is suspended. Reason: {user.ban_reason or "Violation of platform rules"}.', 'error')
            return render_template('login.html', identifier=ident)
        rl_reset(key)
        login_user(user, remember=bool(request.form.get('remember')))
        session.permanent = True
        user.last_login = utcnow()
        db.session.commit()
        return redirect(next_allowed(request.args.get('next') or request.form.get('next'), user.role)
                        or url_for(ROLE_HOME[user.role]))
    return render_template('login.html', identifier=ident)


@app.route('/logout', methods=['GET', 'POST'])
def logout():
    logout_user()
    session.clear()
    flash('You have been logged out.', 'success')
    return redirect(url_for('login'))


# ----------------------------------------------------------------------------
# Theme (stored in DB: users.theme_preference - no browser storage, no cookies)
# ----------------------------------------------------------------------------
@app.route('/api/save-theme', methods=['POST'])
@login_required
def save_theme():
    data = request.get_json(silent=True) or {}
    theme = data.get('theme')
    if theme not in ['light', 'dark']:
        return jsonify(success=False), 400
    current_user.theme_preference = theme
    db.session.commit()
    return jsonify(success=True, theme=theme)


@app.route('/api/notifications/read', methods=['POST'])
@login_required
def notifications_read():
    Notification.query.filter_by(user_id=current_user.id, is_read=False).update({'is_read': True})
    db.session.commit()
    return jsonify(success=True)


# ============================================================================
# SHARED: PROFILE / PASSWORD / BANK
# ============================================================================
@app.route('/profile')
@login_required
def profile():
    return render_template('user/profile.html')


@app.route('/profile/update', methods=['POST'])
@login_required
def profile_update():
    name = clean_text(request.form.get('name'), 100)
    email = request.form.get('email', '').strip().lower()
    phone = re.sub(r'[\s\-()]', '', request.form.get('phone', '')).lstrip('+')
    if len(name) < 2:
        flash('Please enter your full name.', 'error')
    elif not EMAIL_RE.match(email) or len(email) > 100:
        flash('Please enter a valid email address.', 'error')
    elif not PHONE_RE.match(phone):
        flash('Phone number must be 10-15 digits.', 'error')
    elif User.query.filter(func.lower(User.email) == email, User.id != current_user.id).first():
        flash('That email is already used by another account.', 'error')
    else:
        current_user.name, current_user.email, current_user.phone = name, email, phone
        db.session.commit()
        flash('Profile updated successfully.', 'success')
    return redirect(url_for('profile'))


@app.route('/profile/avatar', methods=['POST'])
@login_required
def profile_avatar():
    try:
        rel, _, _ = save_image(request.files.get('avatar'), 'avatars')
    except ValueError as e:
        flash(str(e), 'error')
        return redirect(url_for('profile'))
    remove_upload(current_user.profile_image)
    current_user.profile_image = rel
    db.session.commit()
    flash('Profile photo updated.', 'success')
    return redirect(url_for('profile'))


@app.route('/profile/password', methods=['POST'])
@login_required
def profile_password():
    cur, new, conf = (request.form.get(k, '') for k in ('current_password', 'new_password', 'confirm_password'))
    key = f'pw:{current_user.id}'
    if rl_count(key, 900) >= 5:
        flash('Too many attempts. Try again in a few minutes.', 'error')
    elif not check_password_hash(current_user.password_hash, cur):
        rl_hit(key)
        flash('Your current password is incorrect.', 'error')
    elif len(new) < 8 or not re.search(r'[A-Za-z]', new) or not re.search(r'\d', new):
        flash('New password must be at least 8 characters with a letter and a number.', 'error')
    elif new != conf:
        flash('New passwords do not match.', 'error')
    else:
        current_user.password_hash = generate_password_hash(new, method='pbkdf2:sha256')
        if current_user.role == 'admin':
            log_admin('change_password', 'user', current_user.id, 'Admin changed own password')
        db.session.commit()
        flash('Password changed successfully.', 'success')
    return redirect(safe_next(request.form.get('next')) or url_for('profile'))


@app.route('/user/bank', methods=['POST'])
@role_required('user')
def user_bank():
    bank = request.form.get('bank_name', '')
    acc_name = clean_text(request.form.get('account_name'), 100)
    acc_no = request.form.get('account_number', '').strip()
    if bank not in BANKS:
        flash('Please select your bank from the list.', 'error')
    elif len(acc_name) < 3:
        flash('Enter the account name exactly as it appears on your bank account.', 'error')
    elif not ACCOUNT_RE.match(acc_no):
        flash('Account number must be exactly 10 digits.', 'error')
    else:
        current_user.bank_name, current_user.account_name, current_user.account_number = bank, acc_name, acc_no
        db.session.commit()
        flash('Bank details saved.', 'success')
    return redirect(safe_next(request.form.get('next')) or url_for('user_wallet'))


# ============================================================================
# EARNER (user) AREA
# ============================================================================
def checkin_state(u):
    today = wat_today()
    last = CheckIn.query.filter_by(user_id=u.id).order_by(desc(CheckIn.check_in_date)).first()
    claimed = bool(last and last.check_in_date == today)
    alive = bool(last and last.check_in_date >= today - timedelta(days=1))
    streak = last.streak if alive else 0
    return {'claimed': claimed, 'streak': streak, 'cycle': ((streak - 1) % 7) + 1 if streak else 0,
            'next_streak': (streak + 1) if (alive and not claimed) else (streak if claimed else 1)}


@app.route('/user/dashboard')
@role_required('user')
def user_dashboard():
    u = current_user
    pending = (db.session.query(func.coalesce(func.sum(Task.reward_per_user), 0))
               .join(TaskProof, TaskProof.task_id == Task.id)
               .filter(TaskProof.user_id == u.id, TaskProof.status.in_(['pending', 'flagged'])).scalar())
    ref_earn = sum_col(Transaction.amount, Transaction.user_id == u.id, Transaction.type == 'referral_bonus')
    done = TaskProof.query.filter_by(user_id=u.id, status='approved').count()
    recent = (TaskProof.query.filter_by(user_id=u.id, status='approved')
              .order_by(desc(TaskProof.reviewed_at)).limit(5).all())
    return render_template('user/dashboard.html', pending=pending, ref_earn=ref_earn, done=done, recent=recent,
                           chart=earnings_series(u.id, 7), checkin=checkin_state(u),
                           bonus=sdec('checkin_bonus'),
                           ref_link=url_for('register', ref=u.referral_code, _external=True))


@app.route('/user/checkin', methods=['POST'])
@role_required('user')
def user_checkin():
    u = lock_user(current_user.id)
    st = checkin_state(u)
    if st['claimed']:
        flash('You already claimed today\'s bonus. Come back tomorrow!', 'error')
        return redirect(url_for('user_dashboard'))
    bonus = sdec('checkin_bonus')
    try:
        db.session.add(CheckIn(user_id=u.id, check_in_date=wat_today(), streak=st['next_streak'],
                               bonus_amount=int(bonus)))
        u.balance = D(u.balance) + bonus
        u.total_earned = D(u.total_earned) + bonus
        add_tx(u.id, 'checkin_bonus', bonus, f'CHECKIN-{wat_today()}', f'Daily check-in (day {st["next_streak"]})')
        db.session.commit()
        flash(f'Check-in claimed! {naira(bonus)} added to your balance.', 'success')
    except IntegrityError:
        db.session.rollback()
        flash('You already claimed today\'s bonus.', 'error')
    return redirect(url_for('user_dashboard'))


@app.route('/user/browse')
@role_required('user')
def user_browse():
    cat = request.args.get('category', '')
    kw = request.args.get('q', '').strip()[:60]
    sort = request.args.get('sort', 'newest')
    rmin, rmax = to_int(request.args.get('min')), to_int(request.args.get('max'))
    q = Task.query.filter(Task.status == 'active', Task.completed_count < Task.total_workers_needed)
    if cat:
        q = q.filter(Task.category == cat)
    if rmin is not None:
        q = q.filter(Task.reward_per_user >= rmin)
    if rmax is not None:
        q = q.filter(Task.reward_per_user <= rmax)
    if kw:
        like = '%' + kw.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        q = q.filter(or_(Task.title.ilike(like, escape='\\'), Task.description.ilike(like, escape='\\')))
    order = {'reward': desc(Task.reward_per_user), 'slots': desc(Task.total_workers_needed - Task.completed_count)}
    q = q.order_by(order.get(sort, desc(Task.id)), desc(Task.id))
    p = q.paginate(page=page_arg(), per_page=12, error_out=False)
    decorate_tasks(p.items)
    done_ids = {r[0] for r in db.session.query(TaskProof.task_id).filter(
        TaskProof.user_id == current_user.id, TaskProof.status != 'rejected',
        TaskProof.task_id.in_([t.id for t in p.items] or [0])).all()}
    return render_template('user/browse.html', p=p, cat=cat, kw=kw, sort=sort, rmin=rmin, rmax=rmax, done_ids=done_ids)


@app.route('/user/task/<int:task_id>')
@login_required
def user_task_detail(task_id):
    task = db.get_or_404(Task, task_id)
    if task.status not in ('active', 'completed', 'paused') and not (
            current_user.role == 'admin' or task.advertiser_id == current_user.id):
        abort(404)
    decorate_tasks([task])
    my_proofs = (TaskProof.query.filter_by(task_id=task.id, user_id=current_user.id)
                 .order_by(desc(TaskProof.id)).all() if current_user.role == 'user' else [])
    blocked = any(p.status != 'rejected' for p in my_proofs)
    can_submit = (current_user.role == 'user' and task.status == 'active' and task.slots_left > 0 and not blocked)
    return render_template('user/task_detail.html', task=task, my_proofs=my_proofs, can_submit=can_submit,
                           blocked=blocked)


@app.route('/user/task/<int:task_id>/submit', methods=['POST'])
@role_required('user')
def user_task_submit(task_id):
    back = url_for('user_task_detail', task_id=task_id)
    rkey = f'submit:{current_user.id}'
    if rl_count(rkey, 5) >= 1:
        flash('Please wait a few seconds before submitting again.', 'error')
        return redirect(back)
    rl_hit(rkey)
    uname = clean_text(request.form.get('username_used'), 100).lstrip('@').strip()
    if len(uname) < 2:
        flash('Enter the username/handle you used to complete this task.', 'error')
        return redirect(back)
    if not request.form.get('confirm'):
        flash('Please confirm that your proof is genuine.', 'error')
        return redirect(back)
    task = Task.query.filter_by(id=task_id).with_for_update().first_or_404()
    if task.status != 'active':
        flash('This task is no longer accepting submissions.', 'error')
        return redirect(back)
    decorate_tasks([task])
    if task.slots_left <= 0:
        flash('Sorry, all slots for this task are taken.', 'error')
        return redirect(back)
    if TaskProof.query.filter(TaskProof.task_id == task.id, TaskProof.user_id == current_user.id,
                              TaskProof.status != 'rejected').first():
        flash('You have already submitted proof for this task.', 'error')
        return redirect(back)
    try:
        rel, sha, (w, h) = save_image(request.files.get('proof'), 'proofs')
    except ValueError as e:
        flash(str(e), 'error')
        return redirect(back)
    # ---- AI-assisted fraud checks ----
    flags = []
    dup = TaskProof.query.filter(TaskProof.proof_hash == sha).first()
    if dup:
        flags.append(f'Duplicate image: identical file already submitted (proof #{dup.id})')
    if TaskProof.query.filter(TaskProof.task_id == task.id, TaskProof.user_id != current_user.id,
                              func.lower(TaskProof.username_used) == uname.lower(),
                              TaskProof.status != 'rejected').first():
        flags.append('Same username already used by another worker on this task')
    if w < 300 or h < 300:
        flags.append(f'Very low resolution screenshot ({w}x{h})')
    recent = TaskProof.query.filter(TaskProof.user_id == current_user.id,
                                    TaskProof.submitted_at >= utcnow() - timedelta(minutes=2)).count()
    if recent >= 4:
        flags.append('Unusually fast submission rate')
    proof = TaskProof(task_id=task.id, user_id=current_user.id, proof_image=rel, proof_hash=sha,
                      username_used=uname, status='flagged' if flags else 'pending',
                      ai_flag_reason='; '.join(flags)[:255] if flags else None)
    db.session.add(proof)
    db.session.commit()
    flash('Proof submitted! You will be paid once it is verified.', 'success')
    return redirect(url_for('user_submissions'))


@app.route('/user/submissions')
@role_required('user')
def user_submissions():
    tab = request.args.get('status', 'pending')
    if tab not in ('pending', 'approved', 'rejected', 'flagged'):
        tab = 'pending'
    counts = count_by(TaskProof, TaskProof.status, user_id=current_user.id)
    p = (TaskProof.query.filter_by(user_id=current_user.id, status=tab)
         .order_by(desc(TaskProof.id)).paginate(page=page_arg(), per_page=15, error_out=False))
    return render_template('user/submissions.html', p=p, tab=tab, counts=counts)


def tx_status_map(items):
    ids = [int(t.reference[3:]) for t in items if (t.reference or '').startswith('WD-') and t.reference[3:].isdigit()]
    if not ids:
        return {}
    return {f'WD-{w.id}': w.status for w in Withdrawal.query.filter(Withdrawal.id.in_(ids)).all()}


@app.route('/user/wallet')
@role_required('user')
def user_wallet():
    u = current_user
    withdrawn = sum_col(Withdrawal.amount, Withdrawal.user_id == u.id, Withdrawal.status == 'paid')
    pending_wd = sum_col(Withdrawal.amount, Withdrawal.user_id == u.id, Withdrawal.status.in_(['pending', 'approved']))
    p = (Transaction.query.filter_by(user_id=u.id).order_by(desc(Transaction.id))
         .paginate(page=page_arg(), per_page=15, error_out=False))
    wds = Withdrawal.query.filter_by(user_id=u.id).order_by(desc(Withdrawal.id)).limit(10).all()
    return render_template('user/wallet.html', withdrawn=withdrawn, pending_wd=pending_wd, p=p,
                           wds=wds, wd_status=tx_status_map(p.items), fee=sint('withdrawal_fee'),
                           minw=sint('min_withdrawal'))


@app.route('/user/withdraw', methods=['POST'])
@role_required('user')
def user_withdraw():
    back = url_for('user_wallet')
    rkey = f'wd:{current_user.id}'
    if rl_count(rkey, 60) >= 3:
        flash('Too many requests. Please wait a minute.', 'error')
        return redirect(back)
    rl_hit(rkey)
    amount, fee, minw = to_int(request.form.get('amount')), sint('withdrawal_fee'), sint('min_withdrawal')
    u = lock_user(current_user.id)
    if not u.has_bank:
        flash('Add your bank details before requesting a withdrawal.', 'error')
    elif amount is None or amount < minw:
        flash(f'Minimum withdrawal is {naira(minw)}.', 'error')
    elif amount <= fee:
        flash('Amount must be greater than the withdrawal fee.', 'error')
    elif D(u.balance) < amount:
        flash('Insufficient balance for this withdrawal.', 'error')
    else:
        u.balance = D(u.balance) - amount
        wd = Withdrawal(user_id=u.id, amount=amount, fee=fee, net_amount=amount - fee, bank_name=u.bank_name,
                        account_name=u.account_name, account_number=u.account_number, status='pending')
        db.session.add(wd)
        db.session.flush()
        add_tx(u.id, 'withdrawal', amount - fee, f'WD-{wd.id}', f'Withdrawal to {u.bank_name} ****{u.account_number[-4:]}')
        add_tx(u.id, 'withdrawal_fee', fee, f'WD-{wd.id}', 'Withdrawal processing fee')
        db.session.commit()
        flash(f'Withdrawal of {naira(amount)} requested. You will receive {naira(amount - fee)}.', 'success')
    return redirect(back)


@app.route('/user/referrals')
@role_required('user')
def user_referrals():
    u = current_user
    rows = (db.session.query(Referral, User).join(User, User.id == Referral.referred_id)
            .filter(Referral.referrer_id == u.id).order_by(desc(Referral.id)).all())
    earnings = sum_col(Transaction.amount, Transaction.user_id == u.id, Transaction.type == 'referral_bonus')
    return render_template('user/referrals.html', rows=rows, earnings=earnings,
                           active=sum(1 for r, _ in rows if r.bonus_paid),
                           ref_link=url_for('register', ref=u.referral_code, _external=True),
                           bonus=sdec('referral_bonus'), pct=sdec('referral_commission'))


@app.route('/user/leaderboard')
@role_required('user')
def user_leaderboard():
    period = request.args.get('period', 'today')
    start = {'today': day_start_utc(0), 'week': day_start_utc(6)}.get(period)
    if period not in ('today', 'week', 'all'):
        period = 'today'
    earn_col = func.sum(Transaction.amount).label('earn')
    q = (db.session.query(User.id, User.name, User.username, User.profile_image,
                          earn_col, func.count(Transaction.id).label('tasks'))
         .join(Transaction, Transaction.user_id == User.id).filter(Transaction.type == 'task_earning'))
    if start:
        q = q.filter(Transaction.created_at >= start)
    rows = (q.group_by(User.id, User.name, User.username, User.profile_image)
            .order_by(desc(earn_col)).limit(50).all())
    return render_template('user/leaderboard.html', rows=rows, period=period)


@app.route('/user/help')
@role_required('user')
def user_help():
    return render_template('user/help.html')


@app.route('/settings')
@login_required
def user_settings():
    if current_user.role == 'admin':
        return redirect(url_for('admin_settings'))
    return render_template('user/settings.html')


@app.route('/settings/notifications', methods=['POST'])
@login_required
def settings_notifications():
    current_user.notify_tasks = bool(request.form.get('notify_tasks'))
    current_user.notify_payouts = bool(request.form.get('notify_payouts'))
    current_user.notify_news = bool(request.form.get('notify_news'))
    db.session.commit()
    flash('Notification preferences saved.', 'success')
    return redirect(url_for('user_settings'))


@app.route('/settings/delete-request', methods=['POST'])
@login_required
def settings_delete_request():
    if current_user.role == 'admin':
        abort(403)
    if not check_password_hash(current_user.password_hash, request.form.get('password', '')):
        flash('Incorrect password. Account deletion request not submitted.', 'error')
    else:
        current_user.delete_requested = True
        db.session.commit()
        flash('Deletion request submitted. Our team will review it and withdraw any remaining balance with you first.', 'success')
    return redirect(url_for('user_settings'))


# ============================================================================
# ADVERTISER AREA
# ============================================================================
def adv_task_ids(uid):
    return [r[0] for r in db.session.query(Task.id).filter(Task.advertiser_id == uid).all()]


@app.route('/advertiser/dashboard')
@role_required('advertiser')
def advertiser_dashboard():
    u = current_user
    ids = adv_task_ids(u.id)
    spent = sum_col(Task.grand_total, Task.advertiser_id == u.id, Task.status != 'rejected')
    active = Task.query.filter_by(advertiser_id=u.id, status='active').count()
    workers = sum_col(Task.completed_count, Task.advertiser_id == u.id)
    reached = (db.session.query(func.count(func.distinct(TaskProof.user_id)))
               .filter(TaskProof.task_id.in_(ids or [0])).scalar()) or 0
    start = day_start_utc(13)
    spend, results = {}, {}
    for t in Task.query.filter(Task.advertiser_id == u.id, Task.status != 'rejected', Task.created_at >= start):
        k = wat(t.created_at).date()
        spend[k] = spend.get(k, 0) + t.grand_total
    for p in TaskProof.query.filter(TaskProof.task_id.in_(ids or [0]), TaskProof.status == 'approved',
                                    TaskProof.reviewed_at >= start):
        k = wat(p.reviewed_at).date()
        results[k] = results.get(k, 0) + 1
    days = [wat_today() - timedelta(days=i) for i in range(13, -1, -1)]
    chart = {'labels': [d.strftime('%d %b') for d in days], 'spend': [spend.get(d, 0) for d in days],
             'results': [results.get(d, 0) for d in days]}
    recent = decorate_tasks(Task.query.filter_by(advertiser_id=u.id).order_by(desc(Task.id)).limit(5).all())
    return render_template('advertiser/dashboard.html', spent=spent, active=active, workers=workers,
                           reached=reached, chart=chart, recent=recent)


@app.route('/advertiser/post-task', methods=['GET', 'POST'])
@role_required('advertiser')
def advertiser_post_task():
    cfg = {'min_reward': sint('min_task_reward'), 'max_reward': sint('max_task_reward'),
           'min_workers': sint('min_workers'), 'max_workers': sint('max_workers'),
           'commission': float(sdec('platform_commission'))}
    form = {}
    if request.method == 'POST':
        f = request.form
        form = {k: f.get(k, '').strip() for k in ('category', 'title', 'description', 'instructions',
                                                  'task_link', 'reward', 'workers')}
        errors = []
        if form['category'] not in [c.name for c in get_categories()]:
            errors.append('Please select a valid category.')
        title = clean_text(form['title'], 100)
        desc_ = clean_text(form['description'], 2000)
        instr = clean_text(form['instructions'], 3000)
        link = form['task_link']
        if len(title) < 5:
            errors.append('Title must be 5-100 characters.')
        if len(desc_) < 10:
            errors.append('Please describe the task (at least 10 characters).')
        if len(instr) < 10:
            errors.append('Please write clear step-by-step instructions.')
        pu = urlparse(link)
        if pu.scheme != 'https' or not pu.netloc or len(link) > 1000 or any(c in link for c in ' <>"\''):
            errors.append('Task link must be a valid https:// URL.')
        reward, workers = to_int(form['reward']), to_int(form['workers'])
        if reward is None or not cfg['min_reward'] <= reward <= cfg['max_reward']:
            errors.append(f"Reward per user must be between {naira(cfg['min_reward'])} and {naira(cfg['max_reward'])}.")
        if workers is None or not cfg['min_workers'] <= workers <= cfg['max_workers']:
            errors.append(f"Workers needed must be between {cfg['min_workers']} and {cfg['max_workers']:,}.")
        example = None
        if not errors and request.files.get('example') and request.files['example'].filename:
            try:
                example, _, _ = save_image(request.files['example'], 'examples')
            except ValueError as e:
                errors.append(str(e))
        if errors:
            for e in errors:
                flash(e, 'error')
            return render_template('advertiser/post_task.html', cfg=cfg, form=form)
        total = reward * workers
        fee = int((D(total) * sdec('platform_commission') / 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
        grand = total + fee
        u = lock_user(current_user.id)
        if D(u.advertiser_balance) < grand:
            remove_upload(example)
            flash(f'Insufficient balance. You need {naira(grand)} but have {naira(u.advertiser_balance)}. Please deposit funds.', 'error')
            return redirect(url_for('advertiser_wallet', need=grand))
        u.advertiser_balance = D(u.advertiser_balance) - grand
        task = Task(advertiser_id=u.id, title=title, category=form['category'], description=desc_,
                    instructions=instr, task_link=link, reward_per_user=reward, total_workers_needed=workers,
                    total_cost=total, platform_fee=fee, grand_total=grand, example_proof_image=example,
                    status='pending')
        db.session.add(task)
        db.session.flush()
        add_tx(u.id, 'task_posting', total, f'TASK-{task.id}', f'Task #{task.id}: {title} ({workers} x {naira(reward)})')
        add_tx(u.id, 'platform_fee', fee, f'TASK-{task.id}', f'Platform fee ({sdec("platform_commission")}%) for task #{task.id}')
        db.session.commit()
        flash('Task submitted for admin approval. It goes live as soon as it is approved.', 'success')
        return redirect(url_for('advertiser_tasks'))
    return render_template('advertiser/post_task.html', cfg=cfg, form=form)


@app.route('/advertiser/tasks')
@role_required('advertiser')
def advertiser_tasks():
    status = request.args.get('status', '')
    q = Task.query.filter_by(advertiser_id=current_user.id)
    if status in ('pending', 'active', 'paused', 'completed', 'rejected'):
        q = q.filter_by(status=status)
    p = q.order_by(desc(Task.id)).paginate(page=page_arg(), per_page=15, error_out=False)
    decorate_tasks(p.items)
    return render_template('advertiser/my_tasks.html', p=p, status=status)


def own_task_or_404(task_id):
    t = Task.query.filter_by(id=task_id, advertiser_id=current_user.id).with_for_update().first()
    if not t:
        abort(404)
    return t


@app.route('/advertiser/tasks/<int:task_id>/edit', methods=['POST'])
@role_required('advertiser')
def advertiser_task_edit(task_id):
    t = own_task_or_404(task_id)
    title, desc_ = clean_text(request.form.get('title'), 100), clean_text(request.form.get('description'), 2000)
    instr, link = clean_text(request.form.get('instructions'), 3000), request.form.get('task_link', '').strip()
    pu = urlparse(link)
    if len(title) < 5 or len(desc_) < 10 or len(instr) < 10:
        flash('Title, description and instructions are too short.', 'error')
    elif pu.scheme != 'https' or not pu.netloc or len(link) > 1000 or any(c in link for c in ' <>"\''):
        flash('Task link must be a valid https:// URL.', 'error')
    elif t.status in ('completed', 'rejected'):
        flash('Completed or rejected tasks cannot be edited.', 'error')
    else:
        t.title, t.description, t.instructions, t.task_link = title, desc_, instr, link
        db.session.commit()
        flash('Task updated.', 'success')
    return redirect(url_for('advertiser_tasks'))


@app.route('/advertiser/tasks/<int:task_id>/<any(pause,resume,delete):action>', methods=['POST'])
@role_required('advertiser')
def advertiser_task_action(task_id, action):
    t = own_task_or_404(task_id)
    if action == 'pause' and t.status == 'active':
        t.status = 'paused'
        flash('Task paused. Workers can no longer submit.', 'success')
    elif action == 'resume' and t.status == 'paused':
        t.status = 'active'
        flash('Task resumed.', 'success')
    elif action == 'delete':
        if TaskProof.query.filter_by(task_id=t.id).count():
            flash('This task already has submissions and cannot be deleted. Pause it instead.', 'error')
        elif t.status == 'completed':
            flash('Completed tasks cannot be deleted.', 'error')
        else:
            if t.status != 'rejected':          # rejected tasks were already refunded
                u = lock_user(current_user.id)
                u.advertiser_balance = D(u.advertiser_balance) + t.grand_total
                add_tx(u.id, 'refund', t.grand_total, f'TASK-{t.id}', f'Refund for deleted task #{t.id}')
            remove_upload(t.example_proof_image)
            db.session.delete(t)
            flash('Task deleted and your funds were refunded.', 'success')
    else:
        flash('That action is not available for this task.', 'error')
    db.session.commit()
    return redirect(url_for('advertiser_tasks'))


@app.route('/advertiser/submissions')
@role_required('advertiser')
def advertiser_submissions():
    status = request.args.get('status', 'pending')
    task_id = to_int(request.args.get('task'))
    ids = adv_task_ids(current_user.id)
    q = TaskProof.query.filter(TaskProof.task_id.in_(ids or [0]))
    if status in ('pending', 'approved', 'rejected', 'flagged'):
        q = q.filter_by(status=status)
    if task_id:
        q = q.filter(TaskProof.task_id == task_id)
    p = q.order_by(desc(TaskProof.id)).paginate(page=page_arg(), per_page=15, error_out=False)
    return render_template('advertiser/submissions.html', p=p, status=status, task_id=task_id,
                           can_review=setting('advertiser_review') == '1')


@app.route('/advertiser/proofs/<int:proof_id>/review', methods=['POST'])
@role_required('advertiser')
def advertiser_proof_review(proof_id):
    if setting('advertiser_review') != '1':
        abort(403)
    proof = db.get_or_404(TaskProof, proof_id)
    if proof.task.advertiser_id != current_user.id:
        abort(404)
    if request.form.get('action') == 'approve':
        ok, msg = approve_proof(proof, current_user)
    else:
        reason = clean_text(request.form.get('reason'), 500)
        if len(reason) < 3:
            flash('Please give a short reason for rejecting.', 'error')
            return redirect(safe_back('advertiser_submissions'))
        ok, msg = reject_proof(proof, current_user, reason)
    db.session.commit()
    flash(f'Proof {msg.lower()}.' if ok else msg, 'success' if ok else 'error')
    return redirect(safe_back('advertiser_submissions'))


@app.route('/advertiser/wallet')
@role_required('advertiser')
def advertiser_wallet():
    u = current_user
    p = (Transaction.query.filter(Transaction.user_id == u.id,
                                  Transaction.type.in_(['deposit', 'task_posting', 'platform_fee', 'refund']))
         .order_by(desc(Transaction.id)).paginate(page=page_arg(), per_page=15, error_out=False))
    deposits = Deposit.query.filter_by(advertiser_id=u.id).order_by(desc(Deposit.id)).limit(8).all()
    bank = {'bank': setting('bank_name'), 'name': setting('account_name'), 'number': setting('account_number')}
    return render_template('advertiser/wallet.html', p=p, deposits=deposits, bank=bank,
                           min_deposit=sint('min_deposit'), need=to_int(request.args.get('need')),
                           paystack_ready=bool(app.config['PAYSTACK_SECRET_KEY']))


@app.route('/advertiser/deposit/bank', methods=['POST'])
@role_required('advertiser')
def advertiser_deposit_bank():
    amount, mind = to_int(request.form.get('amount')), sint('min_deposit')
    if rl_count(f'dep:{current_user.id}', 60) >= 3:
        flash('Too many requests. Please wait a minute.', 'error')
        return redirect(url_for('advertiser_wallet'))
    rl_hit(f'dep:{current_user.id}')
    if not (setting('bank_name') and setting('account_number')):
        flash('Bank transfer is not available right now. Please pay with Paystack.', 'error')
    elif amount is None or amount < mind or amount > 10_000_000:
        flash(f'Minimum deposit is {naira(mind)}.', 'error')
    else:
        try:
            rel, _, _ = save_image(request.files.get('proof'), 'deposits')
        except ValueError as e:
            flash(str(e), 'error')
            return redirect(url_for('advertiser_wallet'))
        db.session.add(Deposit(advertiser_id=current_user.id, amount=amount, method='bank_transfer',
                               reference=f'TASK-{current_user.id}-{secrets.token_hex(4).upper()}',
                               proof_image=rel, status='pending'))
        db.session.commit()
        flash('Transfer proof received. Your balance will be credited once an admin verifies it.', 'success')
    return redirect(url_for('advertiser_wallet'))


@app.route('/advertiser/analytics')
@role_required('advertiser')
def advertiser_analytics():
    tasks = decorate_tasks(Task.query.filter_by(advertiser_id=current_user.id).order_by(desc(Task.id)).all())
    ids = [t.id for t in tasks]
    rows = {}
    if ids:
        for tid, st, n in (db.session.query(TaskProof.task_id, TaskProof.status, func.count(TaskProof.id))
                           .filter(TaskProof.task_id.in_(ids)).group_by(TaskProof.task_id, TaskProof.status)):
            rows.setdefault(tid, {})[st] = n
    by_cat = {}
    for t in tasks:
        if t.status != 'rejected':
            by_cat[t.category] = by_cat.get(t.category, 0) + t.grand_total
    totals = {k: sum(r.get(k, 0) for r in rows.values()) for k in ('approved', 'rejected', 'pending', 'flagged')}
    return render_template('advertiser/analytics.html', tasks=tasks, rows=rows, totals=totals,
                           cat_chart={'labels': list(by_cat.keys()), 'data': list(by_cat.values())})


# ============================================================================
# PAYSTACK (auto-credit deposits)
# ============================================================================
PAYSTACK_API = 'https://api.paystack.co'


def paystack_headers():
    return {'Authorization': f"Bearer {app.config['PAYSTACK_SECRET_KEY']}", 'Content-Type': 'application/json'}


def paystack_verify(reference):
    try:
        r = requests.get(f'{PAYSTACK_API}/transaction/verify/{quote(reference, safe="")}',
                         headers=paystack_headers(), timeout=20)
        body = r.json()
        if r.status_code == 200 and body.get('status') and isinstance(body.get('data'), dict):
            return body['data']
    except (requests.RequestException, ValueError):
        pass
    return None


def finalize_paystack(reference):
    """Re-verify a Paystack transaction server-side and credit the advertiser exactly once."""
    d = paystack_verify(reference)
    if not d:
        return False, 'We could not verify this payment with Paystack. If you were debited, contact support.'
    if d.get('status') != 'success':
        return False, f"Payment was not completed (status: {d.get('status', 'unknown')})."
    if (d.get('currency') or 'NGN') != 'NGN':
        return False, 'Unsupported payment currency.'
    paid_kobo = to_int(d.get('amount'), 0)
    meta = d.get('metadata') if isinstance(d.get('metadata'), dict) else {}
    uid = to_int(meta.get('user_id'))
    m = re.match(r'^TASKHIVE-ADV-(\d+)-\d+$', reference)
    if uid is None and m:
        uid = int(m.group(1))
    dep = Deposit.query.filter_by(reference=reference).with_for_update().first()
    if dep is None:
        if uid is None or not db.session.get(User, uid) or paid_kobo < 100:
            return False, 'Unknown payment reference.'
        dep = Deposit(advertiser_id=uid, amount=paid_kobo // 100, method='paystack_auto', reference=reference,
                      status='pending')
        db.session.add(dep)
        try:
            db.session.flush()
        except IntegrityError:
            db.session.rollback()
            dep = Deposit.query.filter_by(reference=reference).with_for_update().first()
    if dep.status == 'approved':
        return True, 'This payment was already credited to your wallet.'
    if paid_kobo != dep.amount * 100 or (uid is not None and uid != dep.advertiser_id):
        return False, 'Payment amount or account mismatch. Please contact support with your reference.'
    user = lock_user(dep.advertiser_id)
    user.advertiser_balance = D(user.advertiser_balance) + dep.amount
    add_tx(user.id, 'deposit', dep.amount, reference, 'Paystack deposit')
    dep.status, dep.approved_at = 'approved', utcnow()
    dep.paystack_response = json.dumps(d)[:60000]
    notify(user.id, 'Deposit successful', f'{naira(dep.amount)} has been added to your advertiser wallet.', 'payouts')
    db.session.commit()
    return True, f'Payment successful! {naira(dep.amount)} was added to your wallet.'


@app.route('/advertiser/deposit/paystack/initiate', methods=['POST'])
@role_required('advertiser')
def paystack_initiate():
    data = request.get_json(silent=True) or request.form
    amount, mind = to_int(data.get('amount')), sint('min_deposit')

    def fail(msg, code=400):
        if wants_json():
            return jsonify(success=False, message=msg), code
        flash(msg, 'error')
        return redirect(url_for('advertiser_wallet'))

    if not app.config['PAYSTACK_SECRET_KEY']:
        return fail('Online payments are not configured yet. Please use bank transfer.', 503)
    if amount is None or amount < mind or amount > 5_000_000:
        return fail(f'Deposit amount must be between {naira(mind)} and {naira(5_000_000)}.')
    if rl_count(f'ps:{current_user.id}', 60) >= 5:
        return fail('Too many attempts. Please wait a minute.', 429)
    rl_hit(f'ps:{current_user.id}')
    reference = f'TASKHIVE-ADV-{current_user.id}-{int(time.time())}'
    dep = Deposit(advertiser_id=current_user.id, amount=amount, method='paystack_auto', reference=reference,
                  status='pending')
    db.session.add(dep)
    db.session.commit()
    try:
        r = requests.post(f'{PAYSTACK_API}/transaction/initialize', headers=paystack_headers(), timeout=20, json={
            'email': current_user.email, 'amount': amount * 100, 'reference': reference, 'currency': 'NGN',
            'callback_url': url_for('paystack_callback', _external=True),
            'metadata': {'user_id': current_user.id, 'purpose': 'deposit'}})
        body = r.json()
        auth_url = (body.get('data') or {}).get('authorization_url')
        if r.status_code != 200 or not body.get('status') or not auth_url:
            raise ValueError(body.get('message', 'Paystack error'))
    except (requests.RequestException, ValueError) as e:
        db.session.delete(dep)
        db.session.commit()
        app.logger.warning('Paystack initialize failed: %s', e)
        return fail('Could not start the payment. Please try again in a moment.', 502)
    if wants_json():
        return jsonify(success=True, authorization_url=auth_url, reference=reference)
    return redirect(auth_url)


@app.route('/advertiser/deposit/paystack/callback')
def paystack_callback():
    ref = (request.args.get('reference') or request.args.get('trxref') or '').strip()
    if not re.fullmatch(r'[A-Za-z0-9_\-]{6,100}', ref):
        flash('Invalid payment reference.', 'error')
    else:
        ok, msg = finalize_paystack(ref)
        flash(msg, 'success' if ok else 'error')
    if current_user.is_authenticated and current_user.role == 'advertiser':
        return redirect(url_for('advertiser_wallet'))
    return redirect(url_for('login'))


@app.route('/paystack/webhook', methods=['POST'])
@csrf.exempt
def paystack_webhook():
    secret = app.config['PAYSTACK_SECRET_KEY']
    raw = request.get_data()
    signature = request.headers.get('x-paystack-signature', '')
    expected = hmac.new(secret.encode(), raw, hashlib.sha512).hexdigest() if secret else ''
    if not secret or not hmac.compare_digest(expected, signature):
        abort(400)
    try:
        payload = json.loads(raw.decode('utf-8'))
    except ValueError:
        abort(400)
    if payload.get('event') == 'charge.success':
        ref = (payload.get('data') or {}).get('reference', '')
        if re.fullmatch(r'[A-Za-z0-9_\-]{6,100}', str(ref)):
            finalize_paystack(ref)
    return 'OK', 200


# ============================================================================
# ADMIN AREA
# ============================================================================
def like_pat(s):
    return '%' + s.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'


def bucket_days(rows, days, value=lambda r: 1):
    b = {}
    for r in rows:
        k = wat(r.created_at).date()
        b[k] = b.get(k, 0) + value(r)
    ds = [wat_today() - timedelta(days=i) for i in range(days - 1, -1, -1)]
    return {'labels': [d.strftime('%d %b') for d in ds], 'data': [float(b.get(d, 0)) for d in ds]}


@app.route('/admin/dashboard')
@admin_required
def admin_dashboard():
    fees, wfees, profit = platform_profit()
    users_by_role = count_by(User, User.role)
    stats = {
        'users': sum(v for k, v in users_by_role.items() if k != 'admin'),
        'earners': users_by_role.get('user', 0), 'advertisers': users_by_role.get('advertiser', 0),
        'tasks': Task.query.count(),
        'pending_proofs': TaskProof.query.filter_by(status='pending').count(),
        'pending_wd': Withdrawal.query.filter_by(status='pending').count(),
        'pending_dep': Deposit.query.filter_by(status='pending', method='bank_transfer').count(),
        'pending_tasks': Task.query.filter_by(status='pending').count(),
        'profit': profit, 'paid_users': sum_col(Transaction.amount, Transaction.type == 'task_earning'),
        'fraud': TaskProof.query.filter_by(status='flagged').count(),
    }
    rev_rows = Transaction.query.filter(Transaction.type.in_(['platform_fee', 'withdrawal_fee']),
                                        Transaction.created_at >= day_start_utc(29)).all()
    revenue = bucket_days(rev_rows, 30, lambda r: D(r.amount))
    cat_rows = db.session.query(Task.category, func.count(Task.id)).group_by(Task.category).all()
    growth = bucket_days(User.query.filter(User.created_at >= day_start_utc(13)).all(), 14)
    feed = []
    for u in User.query.order_by(desc(User.id)).limit(5):
        feed.append((u.created_at, 'users', f'{u.name} (@{u.username}) joined as {u.role}'))
    for t in Task.query.order_by(desc(Task.id)).limit(5):
        feed.append((t.created_at, 'layers', f'New task "{t.title}" posted ({naira(t.grand_total)})'))
    for w in Withdrawal.query.order_by(desc(Withdrawal.id)).limit(5):
        feed.append((w.created_at, 'wallet', f'{w.user.username} requested a withdrawal of {naira(w.amount)}'))
    for d in Deposit.query.order_by(desc(Deposit.id)).limit(5):
        feed.append((d.created_at, 'credit-card', f'{d.advertiser.username} deposit {naira(d.amount)} ({d.status})'))
    feed.sort(key=lambda x: x[0] or utcnow(), reverse=True)
    return render_template('admin/dashboard.html', stats=stats, revenue=revenue, growth=growth, feed=feed[:10],
                           cats={'labels': [c for c, _ in cat_rows], 'data': [n for _, n in cat_rows]})


# ---------------------------- users ----------------------------------------
@app.route('/admin/users')
@admin_required
def admin_users():
    q, role, status = request.args.get('q', '').strip()[:60], request.args.get('role', ''), request.args.get('status', '')
    query = User.query
    if q:
        pat = like_pat(q)
        query = query.filter(or_(User.name.ilike(pat, escape='\\'), User.username.ilike(pat, escape='\\'),
                                 User.email.ilike(pat, escape='\\'), User.referral_code.ilike(pat, escape='\\')))
    if role in ('user', 'advertiser', 'admin'):
        query = query.filter(User.role == role)
    if status == 'banned':
        query = query.filter(User.is_banned.is_(True))
    elif status == 'active':
        query = query.filter(User.is_banned.is_(False))
    p = query.order_by(desc(User.id)).paginate(page=page_arg(), per_page=20, error_out=False)
    ref_ids = {u.referred_by for u in p.items if u.referred_by}
    refs = {u.id: u.username for u in User.query.filter(User.id.in_(ref_ids or [0])).all()}
    return render_template('admin/users.html', p=p, q=q, role=role, status=status, refs=refs)


@app.route('/admin/users/<int:uid>/json')
@admin_required
def admin_user_json(uid):
    u = db.get_or_404(User, uid)
    return jsonify(id=u.id, name=u.name, username=u.username, email=u.email, phone=u.phone, role=u.role,
                   balance=str(u.balance), advertiser_balance=str(u.advertiser_balance),
                   total_earned=str(u.total_earned), referral_code=u.referral_code,
                   bank=f'{u.bank_name} / {u.account_name} / {u.account_number}' if u.has_bank else 'Not added',
                   theme=u.theme_preference, banned=bool(u.is_banned), ban_reason=u.ban_reason,
                   delete_requested=bool(u.delete_requested), created=wat(u.created_at).strftime('%d %b %Y %H:%M'),
                   last_login=wat(u.last_login).strftime('%d %b %Y %H:%M') if u.last_login else 'Never',
                   proofs=TaskProof.query.filter_by(user_id=u.id).count(),
                   approved=TaskProof.query.filter_by(user_id=u.id, status='approved').count(),
                   tasks=Task.query.filter_by(advertiser_id=u.id).count(),
                   withdrawals=Withdrawal.query.filter_by(user_id=u.id).count())


@app.route('/admin/users/<int:uid>/edit', methods=['POST'])
@admin_required
def admin_user_edit(uid):
    u = db.get_or_404(User, uid)
    name = clean_text(request.form.get('name'), 100)
    email = request.form.get('email', '').strip().lower()
    phone = re.sub(r'[\s\-()]', '', request.form.get('phone', '')).lstrip('+')
    role = request.form.get('role', u.role)
    if len(name) < 2 or not EMAIL_RE.match(email) or not PHONE_RE.match(phone):
        flash('Please provide a valid name, email and phone number.', 'error')
    elif User.query.filter(func.lower(User.email) == email, User.id != u.id).first():
        flash('That email belongs to another account.', 'error')
    else:
        if u.role != 'admin' and role in ('user', 'advertiser'):
            u.role = role
        u.name, u.email, u.phone = name, email, phone
        log_admin('edit_user', 'user', u.id, f'Edited profile of {u.username} (role={u.role})')
        db.session.commit()
        flash('User updated.', 'success')
    return redirect(safe_back('admin_users'))


@app.route('/admin/users/<int:uid>/balance', methods=['POST'])
@admin_required
def admin_user_balance(uid):
    u = lock_user(uid) or abort(404)
    field = request.form.get('field')
    mode = request.form.get('mode')
    try:
        amount = Decimal(request.form.get('amount', '').strip()).quantize(Decimal('0.01'))
    except Exception:
        amount = Decimal('-1')
    reason = clean_text(request.form.get('reason'), 200)
    if field not in ('balance', 'advertiser_balance') or mode not in ('add', 'subtract', 'set') or amount < 0 or len(reason) < 3:
        flash('Choose a wallet, an operation, a valid amount and give a reason.', 'error')
        return redirect(safe_back('admin_users'))
    old = D(getattr(u, field))
    new = old + amount if mode == 'add' else old - amount if mode == 'subtract' else amount
    if new < 0:
        flash('Balance cannot go below zero.', 'error')
        return redirect(safe_back('admin_users'))
    setattr(u, field, new)
    if new > old:
        add_tx(u.id, 'refund', new - old, f'ADMIN-{current_user.id}', f'Admin credit: {reason}')
    log_admin('edit_balance', 'user', u.id, f'{field}: {old} -> {new} ({mode} {amount}). Reason: {reason}')
    notify(u.id, 'Wallet updated', f'Your wallet was adjusted by support: {reason}', 'payouts')
    db.session.commit()
    flash(f'{u.username} {field.replace("_", " ")} is now {naira(new)}.', 'success')
    return redirect(safe_back('admin_users'))


@app.route('/admin/users/<int:uid>/ban', methods=['POST'])
@admin_required
def admin_user_ban(uid):
    u = db.get_or_404(User, uid)
    if u.role == 'admin':
        flash('Admin accounts cannot be banned.', 'error')
    elif request.form.get('action') == 'unban':
        u.is_banned, u.ban_reason = False, None
        log_admin('unban_user', 'user', u.id, f'Unbanned {u.username}')
        db.session.commit()
        flash(f'{u.username} has been unbanned.', 'success')
    else:
        reason = clean_text(request.form.get('reason'), 255)
        if len(reason) < 3:
            flash('Please give a reason for the ban.', 'error')
        else:
            u.is_banned, u.ban_reason = True, reason
            log_admin('ban_user', 'user', u.id, f'Banned {u.username}: {reason}')
            db.session.commit()
            flash(f'{u.username} has been banned.', 'success')
    return redirect(safe_back('admin_users'))


@app.route('/admin/users/<int:uid>/delete', methods=['POST'])
@admin_required
def admin_user_delete(uid):
    u = db.get_or_404(User, uid)
    busy = (Transaction.query.filter_by(user_id=u.id).count() or TaskProof.query.filter_by(user_id=u.id).count()
            or Task.query.filter_by(advertiser_id=u.id).count() or Withdrawal.query.filter_by(user_id=u.id).count()
            or Deposit.query.filter_by(advertiser_id=u.id).count()
            or Referral.query.filter_by(referrer_id=u.id).count())
    if u.role == 'admin':
        flash('Admin accounts cannot be deleted.', 'error')
    elif busy:
        flash('This user has financial/task history and cannot be deleted. Ban the account instead.', 'error')
    else:
        CheckIn.query.filter_by(user_id=u.id).delete()
        Notification.query.filter_by(user_id=u.id).delete()
        Referral.query.filter_by(referred_id=u.id).delete()
        log_admin('delete_user', 'user', u.id, f'Deleted {u.username} ({u.email})')
        remove_upload(u.profile_image)
        db.session.delete(u)
        db.session.commit()
        flash('User deleted.', 'success')
    return redirect(safe_back('admin_users'))


@app.route('/admin/users/<int:uid>/impersonate', methods=['POST'])
@admin_required
def admin_user_impersonate(uid):
    u = db.get_or_404(User, uid)
    if u.role == 'admin' or u.is_banned:
        flash('You can only log in as active, non-admin users.', 'error')
        return redirect(safe_back('admin_users'))
    admin_id = current_user.id
    log_admin('impersonate_user', 'user', u.id, f'Logged in as {u.username}')
    db.session.commit()
    login_user(u)
    session['impersonator_id'] = admin_id
    flash(f'You are now viewing TaskHive as {u.username}.', 'success')
    return redirect(url_for(ROLE_HOME[u.role]))


@app.route('/admin/stop-impersonation', methods=['POST'])
@login_required
def stop_impersonation():
    aid = session.pop('impersonator_id', None)
    admin = db.session.get(User, aid) if aid else None
    if not admin or admin.role != 'admin':
        abort(403)
    login_user(admin)
    flash('Returned to your admin account.', 'success')
    return redirect(url_for('admin_users'))


# ---------------------------- tasks ----------------------------------------
@app.route('/admin/tasks')
@admin_required
def admin_tasks():
    status, cat, adv = request.args.get('status', ''), request.args.get('category', ''), request.args.get('advertiser', '').strip()[:60]
    q = Task.query
    if status in ('pending', 'active', 'paused', 'completed', 'rejected'):
        q = q.filter(Task.status == status)
    if cat:
        q = q.filter(Task.category == cat)
    if adv:
        pat = like_pat(adv)
        ids = [u.id for u in User.query.filter(or_(User.username.ilike(pat, escape='\\'), User.email.ilike(pat, escape='\\'))).limit(50)]
        q = q.filter(Task.advertiser_id.in_(ids or [0]))
    p = q.order_by(desc(Task.id)).paginate(page=page_arg(), per_page=20, error_out=False)
    decorate_tasks(p.items)
    return render_template('admin/tasks.html', p=p, status=status, cat=cat, adv=adv)


@app.route('/admin/tasks/<int:task_id>/edit', methods=['POST'])
@admin_required
def admin_task_edit(task_id):
    t = db.get_or_404(Task, task_id)
    title, desc_ = clean_text(request.form.get('title'), 100), clean_text(request.form.get('description'), 2000)
    instr, link = clean_text(request.form.get('instructions'), 3000), request.form.get('task_link', '').strip()
    pu = urlparse(link)
    if len(title) < 5 or len(desc_) < 10 or len(instr) < 10 or pu.scheme != 'https' or not pu.netloc:
        flash('Please provide a valid title, description, instructions and https link.', 'error')
    else:
        t.title, t.description, t.instructions, t.task_link = title, desc_, instr, link
        log_admin('edit_task', 'task', t.id, f'Edited task "{title}"')
        db.session.commit()
        flash('Task updated.', 'success')
    return redirect(safe_back('admin_tasks'))


@app.route('/admin/tasks/<int:task_id>/<any(approve,reject,pause,resume,delete):action>', methods=['POST'])
@admin_required
def admin_task_action(task_id, action):
    t = Task.query.filter_by(id=task_id).with_for_update().first_or_404()
    if action == 'approve' and t.status == 'pending':
        t.status, t.approved_at = 'active', utcnow()
        notify(t.advertiser_id, 'Task approved', f'Your task "{t.title}" is now live.')
        msg = 'Task approved and is now live.'
    elif action == 'reject' and t.status == 'pending':
        reason = clean_text(request.form.get('reason'), 500)
        if len(reason) < 3:
            flash('Please give a reason for rejecting the task.', 'error')
            return redirect(safe_back('admin_tasks'))
        adv = lock_user(t.advertiser_id)
        adv.advertiser_balance = D(adv.advertiser_balance) + t.grand_total
        add_tx(adv.id, 'refund', t.grand_total, f'TASK-{t.id}', f'Refund: task #{t.id} rejected')
        t.status, t.rejection_reason = 'rejected', reason
        notify(adv.id, 'Task rejected', f'"{t.title}" was rejected ({reason}). {naira(t.grand_total)} was refunded.', 'payouts')
        msg = f'Task rejected and {naira(t.grand_total)} refunded to the advertiser.'
    elif action == 'pause' and t.status == 'active':
        t.status, msg = 'paused', 'Task paused.'
    elif action == 'resume' and t.status == 'paused':
        t.status, msg = 'active', 'Task resumed.'
    elif action == 'delete':
        if TaskProof.query.filter_by(task_id=t.id).count():
            flash('This task has submissions and cannot be deleted. Pause it instead.', 'error')
            return redirect(safe_back('admin_tasks'))
        if t.status != 'rejected':
            adv = lock_user(t.advertiser_id)
            adv.advertiser_balance = D(adv.advertiser_balance) + t.grand_total
            add_tx(adv.id, 'refund', t.grand_total, f'TASK-{t.id}', f'Refund: task #{t.id} deleted by admin')
        remove_upload(t.example_proof_image)
        db.session.delete(t)
        msg = 'Task deleted (any unspent funds were refunded).'
    else:
        flash('That action is not available for this task status.', 'error')
        return redirect(safe_back('admin_tasks'))
    log_admin(f'{action}_task', 'task', task_id, msg)
    db.session.commit()
    flash(msg, 'success')
    return redirect(safe_back('admin_tasks'))


# ---------------------------- proofs ---------------------------------------
@app.route('/admin/proofs')
@admin_required
def admin_proofs():
    tab = request.args.get('status', 'pending')
    if tab not in ('pending', 'approved', 'rejected', 'flagged'):
        tab = 'pending'
    task_id = to_int(request.args.get('task'))
    q = TaskProof.query.filter_by(status=tab)
    if task_id:
        q = q.filter_by(task_id=task_id)
    p = q.order_by(desc(TaskProof.id)).paginate(page=page_arg(), per_page=20, error_out=False)
    return render_template('admin/proofs.html', p=p, tab=tab, counts=count_by(TaskProof, TaskProof.status), task_id=task_id)


def _review(proof_id, action, reason):
    proof = db.session.get(TaskProof, proof_id)
    if not proof:
        return False, 'Proof not found.'
    ok, msg = approve_proof(proof, current_user) if action == 'approve' else reject_proof(proof, current_user, reason)
    if ok:
        log_admin(f'{action}_proof', 'proof', proof_id, f'Task #{proof.task_id}, user #{proof.user_id}'
                  + (f', reason: {reason}' if action == 'reject' else ''))
    return ok, msg


@app.route('/admin/proofs/<int:proof_id>/<any(approve,reject):action>', methods=['POST'])
@admin_required
def admin_proof_action(proof_id, action):
    reason = clean_text(request.form.get('reason'), 500)
    if action == 'reject' and len(reason) < 3:
        flash('Please give a reason for rejecting this proof.', 'error')
        return redirect(safe_back('admin_proofs'))
    ok, msg = _review(proof_id, action, reason)
    db.session.commit()
    flash(f'Proof {msg.lower()}.' if ok else msg, 'success' if ok else 'error')
    return redirect(safe_back('admin_proofs'))


@app.route('/admin/proofs/bulk', methods=['POST'])
@admin_required
def admin_proofs_bulk():
    action = request.form.get('action')
    ids = [i for i in (to_int(x) for x in request.form.getlist('ids')) if i][:200]
    reason = clean_text(request.form.get('reason'), 500)
    if action not in ('approve', 'reject') or not ids:
        flash('Select at least one proof first.', 'error')
    elif action == 'reject' and len(reason) < 3:
        flash('Please give a reason for rejecting.', 'error')
    else:
        done = sum(1 for i in ids if _review(i, action, reason)[0])
        db.session.commit()
        flash(f'{done} of {len(ids)} proof(s) {action}d.', 'success' if done else 'error')
    return redirect(safe_back('admin_proofs'))


# ---------------------------- deposits -------------------------------------
@app.route('/admin/deposits')
@admin_required
def admin_deposits():
    tab = request.args.get('tab', 'pending')
    q = Deposit.query
    if tab == 'approved':
        q = q.filter(Deposit.status == 'approved')
    elif tab == 'auto':
        q = q.filter(Deposit.method == 'paystack_auto')
    elif tab == 'rejected':
        q = q.filter(Deposit.status == 'rejected')
    else:
        tab = 'pending'
        q = q.filter(Deposit.status == 'pending', Deposit.method == 'bank_transfer')
    p = q.order_by(desc(Deposit.id)).paginate(page=page_arg(), per_page=20, error_out=False)
    return render_template('admin/deposits.html', p=p, tab=tab,
                           pending_manual=Deposit.query.filter_by(status='pending', method='bank_transfer').count())


@app.route('/admin/deposits/<int:dep_id>/<any(approve,reject,verify):action>', methods=['POST'])
@admin_required
def admin_deposit_action(dep_id, action):
    dep = Deposit.query.filter_by(id=dep_id).with_for_update().first_or_404()
    if dep.status != 'pending':
        flash('This deposit was already processed.', 'error')
    elif action == 'verify' and dep.method == 'paystack_auto':
        ok, msg = finalize_paystack(dep.reference)
        log_admin('verify_deposit', 'deposit', dep.id, msg)
        db.session.commit()
        flash(msg, 'success' if ok else 'error')
    elif action == 'approve' and dep.method == 'bank_transfer':
        u = lock_user(dep.advertiser_id)
        u.advertiser_balance = D(u.advertiser_balance) + dep.amount
        add_tx(u.id, 'deposit', dep.amount, dep.reference, 'Bank transfer deposit (verified by admin)')
        dep.status, dep.approved_at = 'approved', utcnow()
        notify(u.id, 'Deposit approved', f'{naira(dep.amount)} has been added to your wallet.', 'payouts')
        log_admin('approve_deposit', 'deposit', dep.id, f'{naira(dep.amount)} for user #{u.id}')
        db.session.commit()
        flash(f'Deposit approved. {naira(dep.amount)} credited.', 'success')
    elif action == 'reject':
        reason = clean_text(request.form.get('reason'), 300)
        if len(reason) < 3:
            flash('Please give a reason for rejecting.', 'error')
        else:
            dep.status, dep.rejection_reason = 'rejected', reason
            notify(dep.advertiser_id, 'Deposit rejected', f'Your {naira(dep.amount)} deposit was rejected: {reason}', 'payouts')
            log_admin('reject_deposit', 'deposit', dep.id, reason)
            db.session.commit()
            flash('Deposit rejected.', 'success')
    else:
        flash('That action is not valid for this deposit.', 'error')
    return redirect(safe_back('admin_deposits'))


# ---------------------------- withdrawals ----------------------------------
@app.route('/admin/withdrawals')
@admin_required
def admin_withdrawals():
    tab = request.args.get('status', 'pending')
    if tab not in ('pending', 'approved', 'paid', 'rejected'):
        tab = 'pending'
    p = (Withdrawal.query.filter_by(status=tab).order_by(desc(Withdrawal.id))
         .paginate(page=page_arg(), per_page=20, error_out=False))
    return render_template('admin/withdrawals.html', p=p, tab=tab, counts=count_by(Withdrawal, Withdrawal.status))


@app.route('/admin/withdrawals/<int:wd_id>/<any(approve,paid,reject):action>', methods=['POST'])
@admin_required
def admin_withdrawal_action(wd_id, action):
    wd = Withdrawal.query.filter_by(id=wd_id).with_for_update().first_or_404()
    if action == 'approve' and wd.status == 'pending':
        wd.status, wd.processed_at = 'approved', utcnow()
        notify(wd.user_id, 'Withdrawal approved', f'Your {naira(wd.amount)} withdrawal was approved and is being paid.', 'payouts')
        msg = 'Withdrawal approved.'
    elif action == 'paid' and wd.status in ('pending', 'approved'):
        wd.status, wd.processed_at = 'paid', utcnow()
        notify(wd.user_id, 'Withdrawal paid', f'{naira(wd.net_amount)} was sent to your {wd.bank_name} account.', 'payouts')
        msg = 'Marked as paid.'
    elif action == 'reject' and wd.status in ('pending', 'approved'):
        reason = clean_text(request.form.get('reason'), 300)
        if len(reason) < 3:
            flash('Please give a reason for rejecting.', 'error')
            return redirect(safe_back('admin_withdrawals'))
        u = lock_user(wd.user_id)
        u.balance = D(u.balance) + wd.amount
        add_tx(u.id, 'refund', wd.amount, f'WD-{wd.id}', f'Refund: withdrawal #{wd.id} rejected')
        wd.status, wd.rejection_reason, wd.processed_at = 'rejected', reason, utcnow()
        notify(u.id, 'Withdrawal rejected', f'{naira(wd.amount)} was returned to your balance. Reason: {reason}', 'payouts')
        msg = 'Withdrawal rejected and balance refunded.'
    else:
        flash('That action is not valid for this withdrawal.', 'error')
        return redirect(safe_back('admin_withdrawals'))
    log_admin(f'{action}_withdrawal', 'withdrawal', wd.id, f'{naira(wd.amount)} for user #{wd.user_id}')
    db.session.commit()
    flash(msg, 'success')
    return redirect(safe_back('admin_withdrawals'))


# ---------------------------- referrals / logs -----------------------------
@app.route('/admin/referrals')
@admin_required
def admin_referrals():
    p = Referral.query.order_by(desc(Referral.id)).paginate(page=page_arg(), per_page=25, error_out=False)
    summary = {'total': Referral.query.count(), 'active': Referral.query.filter_by(bonus_paid=True).count(),
               'bonus': sum_col(Referral.bonus_amount, Referral.bonus_paid.is_(True)),
               'commission': sum_col(Referral.lifetime_earnings)}
    return render_template('admin/referrals.html', p=p, summary=summary)


@app.route('/admin/logs')
@admin_required
def admin_logs():
    p = AdminLog.query.order_by(desc(AdminLog.id)).paginate(page=page_arg(), per_page=30, error_out=False)
    return render_template('admin/logs.html', p=p)


# ---------------------------- categories -----------------------------------
@app.route('/admin/categories')
@admin_required
def admin_categories():
    return render_template('admin/categories.html', task_counts=dict(
        db.session.query(Task.category, func.count(Task.id)).group_by(Task.category).all()))


@app.route('/admin/categories/save', methods=['POST'])
@admin_required
def admin_category_save():
    cid = to_int(request.form.get('id'))
    name = clean_text(request.form.get('name'), 50)
    icon = request.form.get('icon', 'tag')
    desc_ = clean_text(request.form.get('description'), 200)
    clash = Category.query.filter(func.lower(Category.name) == name.lower(), Category.id != (cid or 0)).first()
    if len(name) < 2 or icon not in CATEGORY_ICON_CHOICES:
        flash('Enter a category name and choose an icon.', 'error')
    elif clash:
        flash('A category with that name already exists.', 'error')
    elif cid:
        c = db.get_or_404(Category, cid)
        if c.name != name:
            Task.query.filter_by(category=c.name).update({'category': name})
        c.name, c.icon, c.description = name, icon, desc_
        log_admin('edit_category', 'category', c.id, name)
        db.session.commit()
        flash('Category updated.', 'success')
    else:
        c = Category(name=name, icon=icon, description=desc_)
        db.session.add(c)
        db.session.flush()
        log_admin('add_category', 'category', c.id, name)
        db.session.commit()
        flash('Category added.', 'success')
    return redirect(safe_back('admin_categories'))


@app.route('/admin/categories/<int:cid>/delete', methods=['POST'])
@admin_required
def admin_category_delete(cid):
    c = db.get_or_404(Category, cid)
    if Task.query.filter_by(category=c.name).count():
        flash('Tasks already use this category. Rename it instead of deleting.', 'error')
    else:
        log_admin('delete_category', 'category', c.id, c.name)
        db.session.delete(c)
        db.session.commit()
        flash('Category deleted.', 'success')
    return redirect(safe_back('admin_categories'))


# ---------------------------- reports --------------------------------------
@app.route('/admin/reports')
@admin_required
def admin_reports():
    fees, wfees, profit = platform_profit()
    rows = Transaction.query.filter(Transaction.type.in_(['platform_fee', 'withdrawal_fee']),
                                    Transaction.created_at >= utcnow() - timedelta(days=183)).all()
    monthly = {}
    for r in rows:
        k = wat(r.created_at).strftime('%Y-%m')
        m = monthly.setdefault(k, {'task': Decimal(0), 'wd': Decimal(0)})
        m['task' if r.type == 'platform_fee' else 'wd'] += D(r.amount)
    monthly = sorted(monthly.items(), reverse=True)
    totals = {
        'fees': fees, 'wfees': wfees, 'profit': profit,
        'deposits': sum_col(Deposit.amount, Deposit.status == 'approved'),
        'paid_users': sum_col(Transaction.amount, Transaction.type == 'task_earning'),
        'referral': sum_col(Transaction.amount, Transaction.type == 'referral_bonus'),
        'withdrawn': sum_col(Withdrawal.net_amount, Withdrawal.status == 'paid'),
        'pending_wd': sum_col(Withdrawal.amount, Withdrawal.status.in_(['pending', 'approved'])),
        'user_liability': sum_col(User.balance), 'adv_liability': sum_col(User.advertiser_balance),
    }
    return render_template('admin/reports.html', t=totals, monthly=monthly)


def csv_cell(v):
    s = '' if v is None else str(v)
    return "'" + s if s[:1] in ('=', '+', '-', '@', '\t', '\r') else s


@app.route('/admin/export/<any(users,tasks,withdrawals):kind>.csv')
@admin_required
def admin_export(kind):
    out = io.StringIO()
    w = csv.writer(out)
    if kind == 'users':
        w.writerow(['id', 'name', 'username', 'email', 'phone', 'role', 'balance', 'advertiser_balance',
                    'total_earned', 'referral_code', 'referred_by', 'theme', 'banned', 'created_at'])
        for u in User.query.order_by(User.id):
            w.writerow([csv_cell(x) for x in (u.id, u.name, u.username, u.email, u.phone, u.role, u.balance,
                                              u.advertiser_balance, u.total_earned, u.referral_code, u.referred_by,
                                              u.theme_preference, int(bool(u.is_banned)), u.created_at)])
    elif kind == 'tasks':
        w.writerow(['id', 'advertiser', 'title', 'category', 'reward', 'workers_needed', 'completed', 'total_cost',
                    'platform_fee', 'grand_total', 'status', 'created_at'])
        for t in Task.query.order_by(Task.id):
            w.writerow([csv_cell(x) for x in (t.id, t.advertiser.username, t.title, t.category, t.reward_per_user,
                                              t.total_workers_needed, t.completed_count, t.total_cost,
                                              t.platform_fee, t.grand_total, t.status, t.created_at)])
    else:
        w.writerow(['id', 'user', 'amount', 'fee', 'net', 'bank', 'account_name', 'account_number', 'status',
                    'requested_at', 'processed_at'])
        for x in Withdrawal.query.order_by(Withdrawal.id):
            w.writerow([csv_cell(v) for v in (x.id, x.user.username, x.amount, x.fee, x.net_amount, x.bank_name,
                                              x.account_name, x.account_number, x.status, x.created_at, x.processed_at)])
    log_admin('export_csv', 'report', None, kind)
    db.session.commit()
    return Response(out.getvalue(), mimetype='text/csv',
                    headers={'Content-Disposition': f'attachment; filename=taskhive_{kind}_{wat_today()}.csv'})


# ---------------------------- settings -------------------------------------
def mask_key(k):
    return ('•' * 12 + k[-4:]) if k and len(k) > 8 else ('Not set' if not k else '••••')


@app.route('/admin/settings')
@admin_required
def admin_settings():
    ad = ads_config()
    return render_template('admin/settings.html', paystack_secret=mask_key(app.config['PAYSTACK_SECRET_KEY']),
                           paystack_public=mask_key(app.config['PAYSTACK_PUBLIC_KEY']),
                           ad_slot_names=AD_SLOT_NAMES, ad_active=bool(ad['client']),
                           task_counts=dict(db.session.query(Task.category, func.count(Task.id)).group_by(Task.category).all()),
                           webhook_url=url_for('paystack_webhook', _external=True))


@app.route('/admin/settings/save', methods=['POST'])
@admin_required
def admin_settings_save():
    section, f = request.form.get('section'), request.form
    updates, errors = {}, []

    def num(key, label, lo, hi):
        v = to_int(f.get(key))
        if v is None or not lo <= v <= hi:
            errors.append(f'{label} must be a whole number between {lo:,} and {hi:,}.')
        else:
            updates[key] = str(v)

    if section == 'platform':
        num('platform_commission', 'Commission %', 0, 90)
        num('withdrawal_fee', 'Withdrawal fee', 0, 10000)
        num('min_withdrawal', 'Minimum withdrawal', 100, 1000000)
        num('referral_bonus', 'Referral bonus', 0, 100000)
        num('referral_commission', 'Referral commission %', 0, 100)
        num('checkin_bonus', 'Check-in bonus', 0, 10000)
        num('min_task_reward', 'Minimum task reward', 1, 100000)
        num('max_task_reward', 'Maximum task reward', 1, 1000000)
        num('min_workers', 'Minimum workers', 1, 1000000)
        num('max_workers', 'Maximum workers', 1, 1000000)
        num('min_deposit', 'Minimum deposit', 100, 10000000)
        updates['advertiser_review'] = '1' if f.get('advertiser_review') else '0'
        if not errors and (int(updates['min_task_reward']) > int(updates['max_task_reward'])
                           or int(updates['min_workers']) > int(updates['max_workers'])):
            errors.append('Minimum values cannot be greater than the maximums.')
    elif section == 'bank':
        bank, acc_no = f.get('bank_name', '').strip(), f.get('account_number', '').strip()
        if bank and bank not in BANKS:
            errors.append('Choose a bank from the list.')
        if acc_no and not ACCOUNT_RE.match(acc_no):
            errors.append('Account number must be exactly 10 digits.')
        updates.update(bank_name=bank, account_name=clean_text(f.get('account_name'), 100), account_number=acc_no)
    elif section == 'site':
        email = f.get('contact_email', '').strip()
        if not EMAIL_RE.match(email):
            errors.append('Enter a valid contact email.')
        wa = re.sub(r'[^\d]', '', f.get('whatsapp', ''))
        if wa and not PHONE_RE.match(wa):
            errors.append('WhatsApp number must be 10-15 digits with country code (e.g. 2348012345678).')
        updates.update(site_name=clean_text(f.get('site_name'), 50) or 'TaskHive',
                       tagline=clean_text(f.get('tagline'), 200), contact_email=email, whatsapp=wa)
        for k in ('facebook', 'instagram', 'twitter', 'youtube'):
            v = f.get('social_' + k, '').strip()
            if v and not v.startswith('https://'):
                errors.append(f'{k.title()} link must start with https://')
            updates['social_' + k] = v[:200]
    elif section == 'adsense':
        cid = f.get('adsense_client_id', '').strip()
        if cid and not ADS_CLIENT_RE.match(cid):
            errors.append('AdSense Client ID must look like ca-pub-1234567890123456.')
        updates['adsense_client_id'] = cid
        for n in AD_SLOT_NAMES:
            v = f.get('slot_' + n, '').strip()
            if v and not re.fullmatch(r'\d{6,20}', v):
                errors.append(f'Slot ID for {n.replace("adsense_", "").replace("_", " ")} must be numeric.')
            updates['adsense_slot_' + n] = v
    else:
        abort(400)
    if errors:
        for e in errors:
            flash(e, 'error')
    else:
        changes = []
        for k, v in updates.items():
            if str(setting(k)) != v:
                changes.append(f'{k}: {setting(k)!r} -> {v!r}')
            set_setting(k, v)
        log_admin(f'update_settings_{section}', 'settings', None, '; '.join(changes) or 'no changes')
        db.session.commit()
        flash('Settings saved.', 'success')
    return redirect(url_for('admin_settings') + '#' + (section or ''))


# ----------------------------------------------------------------------------
# CLI helper & entry point
# ----------------------------------------------------------------------------
@app.cli.command('create-admin')
def create_admin():
    """Create the first administrator interactively: flask --app app create-admin"""
    import getpass
    if User.query.filter_by(role='admin').first():
        print('An administrator already exists. Use reset-admin to change its password.')
        return
    name = input('Administrator full name: ').strip()
    username = input('Administrator username: ').strip()
    email = input('Administrator email: ').strip().lower()
    password = getpass.getpass('Strong password (min 12 characters): ')
    confirm = getpass.getpass('Confirm password: ')
    if len(name) < 2 or not USERNAME_RE.fullmatch(username) or not EMAIL_RE.fullmatch(email):
        print('Invalid name, username, or email.')
        return
    if len(password) < 12 or not re.search(r'[A-Za-z]', password) or not re.search(r'\d', password):
        print('Password must be at least 12 characters and contain letters and numbers.')
        return
    if password != confirm:
        print('Passwords do not match.')
        return
    if User.query.filter(or_(func.lower(User.email) == email,
                             func.lower(User.username) == username.lower())).first():
        print('That email or username is already in use.')
        return
    admin = User(name=clean_text(name, 100), username=username, email=email, role='admin',
                 password_hash=generate_password_hash(password, method='pbkdf2:sha256'),
                 referral_code=referral_code_unique(), theme_preference='light')
    db.session.add(admin)
    db.session.commit()
    print(f'Administrator created: {email}')


@app.cli.command('reset-admin')
def reset_admin():
    """Reset the admin password:  flask --app app reset-admin"""
    import getpass
    admin = User.query.filter_by(role='admin').order_by(User.id).first()
    if not admin:
        print('No admin user found. Import database.sql first.')
        return
    pw = getpass.getpass('New admin password (min 8 chars, letter + number): ')
    if len(pw) < 8 or not re.search(r'[A-Za-z]', pw) or not re.search(r'\d', pw):
        print('Password too weak.')
        return
    admin.password_hash = generate_password_hash(pw, method='pbkdf2:sha256')
    db.session.commit()
    print(f'Password updated for {admin.email}')


if __name__ == '__main__':
    app.run(host=os.getenv('HOST', '127.0.0.1'), port=int(os.getenv('PORT', '5000')), debug=False)
