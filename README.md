# Personalized Bulk Email Sender

Django + Celery + Redis + PostgreSQL application for sending strictly individual, personalized emails from uploaded `.csv`, `.xlsx`, `.xls`, and `.txt` recipient lists (`Name` and `Email` fields only).

## Features

- **Multi-format auto-detection & validation**: `.csv`, `.xlsx` (OpenPyXL), `.xls` (xlrd), and `.txt`, strictly enforcing only `Name` and `Email` fields.
- **Explicit two-step workflow**: Uploading validates and stages recipients without sending; delivery starts only when the user clicks **SEND EMAILS**.
- **Strict individual delivery**: One email per recipient (`To: recipient`), never using `CC` or `BCC`, never exposing other recipients' addresses.
- **Dynamic personalization**: Editable or preset Subject and Message supporting `{{Name}}`.
- **Background processing & rate limiting**: Celery + Redis task fan-out with bounded concurrency, per-second rate limiting, transient error retries, and double-click idempotency protection.
- **Privacy & compliance**: Aggregate-only progress reporting, temporary upload file deletion immediately after parsing, consent confirmation, `List-Unsubscribe` headers, and one-click `/unsubscribe/<token>/` suppression.

## Architecture

- `mailer/services/file_upload.py` – File validation, magic-byte/extension format detection, and guaranteed temp-file cleanup.
- `mailer/services/csv_processor.py` – CSV parsing (`Name,Email`).
- `mailer/services/excel_processor.py` – Excel parsing (`.xlsx` via `openpyxl`, `.xls` via `xlrd`).
- `mailer/services/txt_processor.py` – TXT parsing (`Name,Email` lines).
- `mailer/services/template_engine.py` – `{{Name}}` substitution, header-injection guard, and unsubscribe links.
- `mailer/services/email_delivery.py` – Individual email delivery via Brevo API, SMTP, or console backend with bounded concurrency and rate limiting.
- `mailer/services/campaign_manager.py` – Campaign creation, staging, duplicate-send prevention, and Celery fan-out.
- `mailer/services/progress_tracker.py` – Atomic progress counters and privacy-safe aggregate reporting.

## Setup

1. Copy `.env.example` to `.env` and configure PostgreSQL, Redis, and either `EMAIL_PROVIDER=brevo` (`BREVO_API_KEY`) or `EMAIL_PROVIDER=smtp` (`SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`).
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Apply database migrations:
   ```bash
   python manage.py migrate
   ```
4. Start the Celery worker (on Windows, use `python -m celery` and the `threads` pool for controlled concurrency):
   ```bash
   python -m celery -A config worker -l info -P threads -c 8
   ```
5. Start the Django server:
   ```bash
   python manage.py runserver
   ```

## Deploying to Vercel

This project includes [vercel.json](vercel.json), [build_files.sh](build_files.sh), [.vercelignore](.vercelignore), WhiteNoise static asset serving, and `app = application` in [config/wsgi.py](config/wsgi.py).

1. **Database (Required)**: Vercel's filesystem is ephemeral and read-only, so SQLite cannot be used in production. Provision a managed PostgreSQL database (Neon, Supabase, etc.) and set `DATABASE_URL` in Vercel Project Settings → Environment Variables.
2. **Core Environment Variables**:
   - `DJANGO_SECRET_KEY`: Strong random secret key
   - `DJANGO_DEBUG`: `False`
   - `DATABASE_URL`: `postgresql://...`
   - `EMAIL_PROVIDER`: `smtp` or `brevo`
   - `DEFAULT_FROM_EMAIL` & `DEFAULT_FROM_NAME`: Verified sender identity
   - `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_USE_TLS` (for `smtp`) or `BREVO_API_KEY` (for `brevo`)
3. **Background Delivery Options on Vercel**:
   - **Recommended for large campaigns**: Configure external Redis (`CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND`, `CELERY_TASK_ALWAYS_EAGER=False`) and run `python -m celery -A config worker -l info -P threads -c 8` on a persistent worker host (Railway, Render, Fly.io, or VPS) connected to the same `DATABASE_URL` and Redis.
   - **Small-batch serverless-only mode**: If no external Celery worker is attached and `CELERY_BROKER_URL` is left at default, Vercel runs tasks eagerly inline (`CELERY_TASK_ALWAYS_EAGER=True`) within Vercel's serverless function execution timeout.

## Running Tests

```bash
$env:DB_ENGINE="sqlite"
$env:CELERY_TASK_ALWAYS_EAGER="True"
$env:EMAIL_PROVIDER="console"
pytest
```
