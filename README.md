# TaskHive - Micro-Task Marketplace

**Do Tasks, Earn Instantly. Post Tasks, Grow Faster.**
Flask + MySQL + vanilla JS. Earners complete social tasks and get paid; advertisers fund campaigns (Paystack auto-credit or bank transfer); admins verify proofs, deposits and withdrawals.

---------------------------------------------------------------------

## 1. Quick start (local)

```bash
python -m venv venv && source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                   # then edit .env (see section 2)
mysql -u root -p < database.sql                        # creates taskhive_db + tables + admin + settings
python app.py                                          # http://127.0.0.1:5000
```

**No default admin account is created.** After importing the schema and configuring the database, create the first administrator interactively with `flask --app app create-admin`. To change an existing administrator password, use `flask --app app reset-admin`. Never use a shared/default administrator password.

Use Python 3.9 - 3.11 (the pinned Pillow 10.0.1 has no wheels for 3.12+; on 3.12 use Pillow>=10.1).

## 2. Configure `.env`

| Variable | Purpose |
|---|---|
| `SECRET_KEY` | Long random string (32+ chars). App refuses to start without it. Generate: `python -c "import secrets;print(secrets.token_hex(32))"` |
| `DATABASE_URL` | `mysql+pymysql://USER:PASSWORD@HOST/DBNAME?charset=utf8mb4` |
| `PAYSTACK_SECRET_KEY` / `PAYSTACK_PUBLIC_KEY` | From Paystack Dashboard -> Settings -> API Keys. Use `sk_test_`/`pk_test_` first. |
| `ADSENSE_CLIENT_ID` | Leave empty to keep all ads hidden (see section 6) |
| `ADSENSE_SLOT_*` | Optional slot IDs for the 6 slots |
| `SESSION_COOKIE_SECURE` | Set `1` once the site is on HTTPS |
| `TRUST_PROXY` | `1` behind Nginx/LiteSpeed/Hostinger proxy (so rate limiting sees the real IP) |

Secrets belong only in environment variables or a local `.env` file (never commit `.env`). The distributable project contains `.env.example` with placeholders only. On Render, configure secrets in the service Environment settings.

## 3. Deploy on Hostinger

**Option A - Python app on Hostinger (hPanel -> Websites -> Python / "Setup Python App", where your plan offers it)**
1. hPanel -> **Databases -> MySQL Databases**: create a database + user. Open **phpMyAdmin**, select the new database and **Import `database.sql`**. Before importing, delete the first two statements (`CREATE DATABASE ...` and `USE taskhive_db;`) because Hostinger creates the database for you with its own prefixed name.
2. Upload and extract the ZIP into the app root (e.g. `domains/yourdomain.com/taskhive`).
3. Create the Python app: Python 3.10/3.11, application root = that folder, **startup file `passenger_wsgi.py`**, entry point `application`.
4. Install dependencies from `requirements.txt` (the Python app screen has an "Install" / run-pip button, or use SSH: `pip install -r requirements.txt`).
5. Create `.env` in the app root (copy `.env.example`). `DATABASE_URL` uses the hPanel credentials, host `localhost`:
   `mysql+pymysql://u123_user:PASS@localhost/u123_taskhive?charset=utf8mb4`
6. Set `SESSION_COOKIE_SECURE=1`, enable the free SSL certificate and force HTTPS, then **restart** the app.
7. Make sure `static/uploads/` is writable by the app (permissions 755/775).

**Option B - VPS (Ubuntu + Nginx + Gunicorn)**
```bash
gunicorn -w 3 -b 127.0.0.1:8000 app:app
# Nginx: proxy_pass http://127.0.0.1:8000; and set  client_max_body_size 6M;
# Pass real IP:  proxy_set_header X-Forwarded-For $remote_addr;  proxy_set_header X-Forwarded-Proto $scheme;
```
> Rate limiting is an in-memory dict per process. With several Gunicorn workers each worker keeps its own counters; use `-w 1 --threads 4` if you need strict global limits.

## 4. Paystack setup (auto-credit deposits)
1. Put your keys in `.env`, restart.
2. Paystack Dashboard -> Settings -> **API Keys & Webhooks** -> Webhook URL: `https://yourdomain.com/paystack/webhook`
3. Test with `sk_test_` keys and Paystack test cards before going live.

Flow: advertiser clicks **Pay with Paystack** -> `POST /advertiser/deposit/paystack/initiate` creates a pending deposit (`TASKHIVE-ADV-{user_id}-{timestamp}`) and returns `authorization_url` -> user pays -> Paystack redirects to `/advertiser/deposit/paystack/callback` **and** sends the webhook. Both call the same function, which re-verifies with the Paystack verify API, checks currency + amount + payer, locks the row (`SELECT ... FOR UPDATE`) and credits **exactly once** (`deposits.reference` is UNIQUE and an approved deposit is never credited again).
Webhook: `x-paystack-signature` is verified with HMAC-SHA512 of the raw body using `PAYSTACK_SECRET_KEY` and `hmac.compare_digest`; mismatch -> HTTP 400.

## 5. Theme system (database, no browser storage)
* Column `users.theme_preference ENUM('light','dark') DEFAULT 'light' NOT NULL`.
* Context processor `inject_theme()` exposes `user_theme`; `base.html` renders `<html data-theme="{{ user_theme }}">` and `<body class="theme-{{ user_theme }}">`.
* Every toggle button (`#theme-toggle` in the topbar, plus buttons on Profile/Settings) calls `POST /api/save-theme` with JSON `{theme}` and the `X-CSRFToken` header, then updates the DOM and shows a toast. On failure an error toast is shown.
* **No `localStorage`, `sessionStorage` or cookie is used for the theme anywhere in the code.** The theme follows the account across devices and loads from the DB at login.
* **Migration note (existing installs):**
  ```sql
  ALTER TABLE users ADD COLUMN theme_preference ENUM('light','dark') NOT NULL DEFAULT 'light';
  ```

## 6. Google AdSense (hidden until active)
Six slots (`adsense_top_banner`, `adsense_in_feed`, `adsense_sidebar`, `adsense_task_detail`, `adsense_wallet`, `adsense_footer`) use `templates/components/adsense_slot.html`. Every wrapper is `display:none; height:0; margin:0; padding:0` (inline `!important` + `static/css/adsense.css`), so **with no client ID they take zero space and cause no layout shift**.

**How to activate AdSense:** add `ADSENSE_CLIENT_ID=ca-pub-xxxxxxxxxxxxxxxx` (and the `ADSENSE_SLOT_*` numeric IDs) to `.env`, restart - slots appear automatically. (Admin -> Settings -> AdSense can also set these and overrides `.env`.)
`static/js/adsense.js` only reveals a slot when the client ID matches `ca-pub-<digits>` **and** the slot has a numeric ID, then pushes `adsbygoogle`. A MutationObserver + 4-second check hides the slot again if Google returns no ad, so there is never a blank gap. The AdSense `<script>` in `<head>` is only rendered when a client ID exists.

## 7. Security checklist (implemented)
* Passwords: `pbkdf2:sha256` via Werkzeug, never stored or logged in plain text.
* CSRF: Flask-WTF `CSRFProtect` on **every** POST (forms use hidden token; fetch calls, incl. `/api/save-theme`, send `X-CSRFToken`). Only the Paystack webhook is exempt - it is authenticated by HMAC instead.
* SQL injection: SQLAlchemy ORM only; LIKE searches are escaped.
* XSS: Jinja2 autoescape; user text is stripped of HTML tags and control characters on input; JSON embedded with `tojson`.
* Uploads: jpg/jpeg/png only, extension + MIME check, 5MB limit, Pillow `open()/verify()`, files renamed to `uuid4().hex.ext`, stored in `static/uploads/{proofs,deposits,avatars,examples}`.
* Rate limits (in-memory): login 5 failed attempts / IP / 15 min; proof submission 1 / 5 s / user; plus limits on registration, withdrawals, deposits, Paystack initiation, password changes.
* Sessions: HttpOnly + SameSite=Lax cookies, 24h `PERMANENT_SESSION_LIFETIME`, optional `Secure` flag.
* Admin routes: `@login_required` + `role == 'admin'` else **403**. Every admin action is written to `admin_logs`.
* Race conditions: money moves use `SELECT ... FOR UPDATE` row locks inside one transaction.
* Validation: email regex, phone 10-15 digits, account number exactly 10 digits, username 3-20 `[A-Za-z0-9_]`, password >= 8 with letter + number, https-only task links.
* Fraud checks ("AI flag"): SHA-256 hash of every proof image (duplicate -> `flagged`), same username reused by another worker on the same task, very low resolution, bursts of submissions.
* Headers: `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`, `Cache-Control: no-store` for signed-in pages. CSV exports neutralise formula injection.

## 8. How the money works
| Event | Effect |
|---|---|
| Advertiser deposit (Paystack/approved bank transfer) | `advertiser_balance += amount`, `deposit` transaction |
| Post task | `advertiser_balance -= reward x workers + fee%`; `task_posting` + `platform_fee` transactions; task = `pending` |
| Admin rejects task | full refund (`refund` transaction) |
| Admin approves proof | worker `balance += reward`, `task_earning` tx, `completed_count += 1`, task -> `completed` when full; first approved task pays referrer the bonus; referrer also gets 15% lifetime commission on every approval |
| Proof rejected | status `rejected` + reason; slot is released automatically (slots left = needed - completed - pending/flagged) |
| Withdrawal request | `balance -= amount`; fee recorded; `net = amount - fee`; admin Approve -> Mark Paid, or Reject -> full refund |
| Daily check-in | once per day (Nigeria time), `+ checkin_bonus`, 7-day streak display |

Platform profit = `SUM(platform_fee of non-rejected tasks) + SUM(fee of approved/paid withdrawals)`.

## 9. Schema additions beyond the original spec
Needed for features the spec asks for (ban reason on login, notification bell, notification preferences, delete-account request, task/deposit rejection reasons). All are in `database.sql`:
`users.ban_reason, notify_tasks, notify_payouts, notify_news, delete_requested`; `tasks.rejection_reason`; `deposits.rejection_reason`; table `notifications`; extra settings keys (`min_workers, max_workers, min_deposit, advertiser_review, adsense_*`).
Admin "Referral Logs", "Admin Logs", "Categories", user "Leaderboard/Help" and advertiser "Analytics" pages exist because the sidebars in the spec link to them.

## 10. Before you go live
* [ ] Change the default admin password; set a real `SECRET_KEY`.
* [ ] Admin -> Settings -> **Bank details**: enter YOUR real account (bank transfer is hidden until set).
* [ ] Admin -> Settings -> **Site**: contact email, WhatsApp and social links (footer icons appear only when filled).
* [ ] Replace the three sample testimonials in `templates/index.html` with real quotes from your users.
* [ ] Switch Paystack to live keys, register the webhook URL, run a small real deposit.
* [ ] HTTPS on + `SESSION_COOKIE_SECURE=1`.
* [ ] Back up the database regularly.

## 11. Smoke-test checklist (do this once after deploying)
1. Register an advertiser + an earner (second one with the first one's referral link).
2. Advertiser: deposit via Paystack test card -> balance credited once (refresh the callback URL: not credited twice).
3. Post a task -> admin approves it -> it appears on Browse Tasks.
4. Earner: submit a proof -> admin approves -> earner balance, referrer bonus (first task) and 15% commission appear.
5. Submit the same screenshot from another account -> proof shows as **Flagged**.
6. Earner: add bank details, withdraw >= minimum -> admin Approve -> Mark Paid.
7. Toggle dark mode, log in on another browser -> dark mode is remembered (comes from the DB).
8. Set `ADSENSE_CLIENT_ID` -> restart -> slots appear; unset -> no gap anywhere.

## 12. Project layout
```
app.py              models, helpers, Paystack, all routes
config.py           .env loading, security + AdSense config
icons.py            inline SVG icon set
passenger_wsgi.py   Hostinger/Passenger entry point
database.sql        schema + default admin + settings + categories
templates/          base.html, components/, layouts/dash.html, user/, advertiser/, admin/
static/css|js|images|uploads
```

## 13. Troubleshooting
* `RuntimeError: 'cryptography' package is required` -> `pip install cryptography` (MySQL 8 auth).
* `Access denied` / `Unknown database` -> check `DATABASE_URL` and that `database.sql` was imported into that DB.
* Uploads fail -> `static/uploads/*` must be writable; reverse proxy must allow bodies of at least 6MB.
* Everyone shares one IP / rate-limit too aggressive -> check `TRUST_PROXY` and your proxy's `X-Forwarded-For`.
* Paystack deposit not credited -> Admin -> Deposits -> tab *Paystack Auto* -> **Re-verify**.


## Security review notes
- `database.sql` is an initial schema for a NEW, EMPTY database only. It no longer drops existing tables, but it is not an upgrade migration. Back up live data and use reviewed migrations for existing installations.
- Create the first administrator with `flask --app app create-admin`; there is no predictable seeded admin password.
- Do not commit `.env`, payment keys, database credentials, or uploaded user documents.
- The current in-memory rate limiter is per process and is not a production-grade distributed limiter; use a shared Redis-backed limiter before a public launch.
- Render's local filesystem is ephemeral unless a persistent disk is configured. Move user uploads to durable object storage or a persistent disk before production.
- Email verification, password-reset workflow, stronger account recovery, and independent financial ledger reconciliation still require implementation and testing before handling real funds.
