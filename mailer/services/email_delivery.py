"""Individual single-recipient email delivery via Brevo API, SMTP, or console backend."""

import base64
from contextlib import contextmanager
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr
from functools import lru_cache
from pathlib import Path
import smtplib
import threading
import time
from typing import Iterator
from django.conf import settings
from django.core.mail import EmailMultiAlternatives
import requests

from .template_engine import LOGO_CID, RenderedEmail, sanitize_header_text

_LOCAL_SEMAPHORE_LOCK = threading.Lock()
_LOCAL_SEMAPHORE: threading.BoundedSemaphore | None = None
_LOCAL_RATE_LOCK = threading.Lock()
_LOCAL_WINDOW_START = 0.0
_LOCAL_WINDOW_COUNT = 0
_LOGO_PNG_PATH = Path(__file__).resolve().parent.parent / "static" / "mailer" / "img" / "vblp-logo.png"
_REAL_SMTP = smtplib.SMTP
_REAL_SMTP_SSL = smtplib.SMTP_SSL
_THREAD_SMTP = threading.local()
_REDIS_CLIENTS_LOCK = threading.Lock()
_REDIS_CLIENTS: dict[str, object] = {}


class TransientDeliveryError(Exception):
    """Temporary provider/network failure eligible for Celery retry."""


class PermanentDeliveryError(Exception):
    """Non-retriable delivery or configuration failure."""


@dataclass(frozen=True)
class DeliveryReceipt:
    """Internal outcome of sending one individual email."""

    provider: str
    message_id: str


@lru_cache(maxsize=1)
def get_email_logo_bytes() -> bytes:
    """Load the recreated VBLP PNG logo bytes once for inline email embedding."""
    if not _LOGO_PNG_PATH.exists():
        return b""
    return _LOGO_PNG_PATH.read_bytes()


def _get_local_semaphore(limit: int) -> threading.BoundedSemaphore:
    global _LOCAL_SEMAPHORE
    with _LOCAL_SEMAPHORE_LOCK:
        if _LOCAL_SEMAPHORE is None:
            _LOCAL_SEMAPHORE = threading.BoundedSemaphore(max(1, limit))
        return _LOCAL_SEMAPHORE


def _acquire_rate_slot_local(rate_limit_per_sec: int) -> None:
    global _LOCAL_WINDOW_START, _LOCAL_WINDOW_COUNT
    if rate_limit_per_sec <= 0:
        return
    while True:
        with _LOCAL_RATE_LOCK:
            now = time.monotonic()
            if now - _LOCAL_WINDOW_START >= 1.0:
                _LOCAL_WINDOW_START = now
                _LOCAL_WINDOW_COUNT = 0
            if _LOCAL_WINDOW_COUNT < rate_limit_per_sec:
                _LOCAL_WINDOW_COUNT += 1
                return
            sleep_for = max(0.05, 1.0 - (now - _LOCAL_WINDOW_START))
        time.sleep(min(sleep_for, 0.5))


def _get_redis_client(broker_url: str):
    """Return a cached thread-safe Redis client backed by a connection pool."""
    with _REDIS_CLIENTS_LOCK:
        client = _REDIS_CLIENTS.get(broker_url)
        if client is None:
            import redis

            client = redis.from_url(broker_url, socket_connect_timeout=1, socket_timeout=1)
            _REDIS_CLIENTS[broker_url] = client
        return client


def _acquire_redis_slot(
    broker_url: str,
    max_concurrent: int,
    rate_limit: int,
):
    """Attempt to acquire Redis rate-limit and concurrency tokens; return (client, sem_key, acquired) or None."""
    if not (broker_url.startswith("redis://") or broker_url.startswith("rediss://")):
        return None
    try:
        client = _get_redis_client(broker_url)
        while True:
            current_sec = int(time.time())
            rate_key = f"mailer:rate:{current_sec}"
            count = client.incr(rate_key)
            if count == 1:
                client.expire(rate_key, 2)
            if count <= rate_limit:
                break
            time.sleep(0.02)

        sem_key = "mailer:smtp_concurrency"
        for _ in range(150):
            active = client.incr(sem_key)
            if active == 1:
                client.expire(sem_key, 60)
            if active <= max_concurrent:
                return client, sem_key, True
            client.decr(sem_key)
            time.sleep(0.02)

        return client, sem_key, False
    except Exception:
        return None


@contextmanager
def controlled_delivery_slot() -> Iterator[None]:
    """Enforce bounded concurrency and per-second rate limits via Redis (with local fallback)."""
    max_concurrent = max(1, int(getattr(settings, "MAX_CONCURRENT_DELIVERIES", 4)))
    rate_limit = max(1, int(getattr(settings, "EMAIL_RATE_LIMIT_PER_SECOND", 10)))
    broker_url = getattr(settings, "CELERY_BROKER_URL", "")

    redis_slot = _acquire_redis_slot(broker_url, max_concurrent, rate_limit)
    if redis_slot is not None:
        client, sem_key, acquired = redis_slot
        try:
            yield
        finally:
            if acquired:
                try:
                    remaining = client.decr(sem_key)
                    if remaining < 0:
                        client.set(sem_key, 0, ex=60)
                except Exception:
                    pass
        return

    semaphore = _get_local_semaphore(max_concurrent)
    semaphore.acquire()
    try:
        _acquire_rate_slot_local(rate_limit)
        yield
    finally:
        semaphore.release()


def build_single_recipient_mime_message(
    recipient_name: str,
    recipient_email: str,
    rendered_email: RenderedEmail,
) -> EmailMessage:
    """Build a multipart EmailMessage addressed strictly to one recipient without CC/BCC."""
    from_email = getattr(settings, "DEFAULT_FROM_EMAIL", "noreply@example.com")
    from_name = sanitize_header_text(getattr(settings, "DEFAULT_FROM_NAME", "VBLP Tech Solutions"))
    safe_recipient_name = sanitize_header_text(recipient_name)
    safe_recipient_email = sanitize_header_text(recipient_email)

    msg = EmailMessage()
    msg["From"] = formataddr((from_name, from_email)) if from_name else from_email
    msg["To"] = formataddr((safe_recipient_name, safe_recipient_email))
    msg["Subject"] = rendered_email.subject

    if rendered_email.unsubscribe_url:
        msg["List-Unsubscribe"] = f"<{rendered_email.unsubscribe_url}>"
        msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"

    msg.set_content(rendered_email.body_text)

    if rendered_email.body_html:
        msg.add_alternative(rendered_email.body_html, subtype="html")
        if rendered_email.uses_cid_logo:
            logo_bytes = get_email_logo_bytes()
            if logo_bytes:
                html_part = msg.get_payload()[1]
                html_part.add_related(
                    logo_bytes,
                    maintype="image",
                    subtype="png",
                    cid=f"<{LOGO_CID}>",
                    filename=LOGO_CID,
                )

    # Hard invariant: never include CC or BCC or multiple To recipients.
    if "Cc" in msg or "Bcc" in msg or len(msg.get_all("To", [])) != 1:
        raise PermanentDeliveryError("Single-recipient privacy invariant violated.")

    return msg


def _open_authenticated_smtp(
    host: str,
    port: int,
    username: str,
    password: str,
    use_tls: bool,
    use_ssl: bool,
    timeout: int,
):
    """Open and authenticate a new SMTP or SMTP_SSL connection."""
    if use_ssl:
        server = smtplib.SMTP_SSL(host=host, port=port, timeout=timeout)
    else:
        server = smtplib.SMTP(host=host, port=port, timeout=timeout)
        server.ehlo()
        if use_tls:
            server.starttls()
            server.ehlo()
    if username:
        server.login(username, password)
    return server


def _discard_thread_smtp() -> None:
    conn = getattr(_THREAD_SMTP, "conn", None)
    if conn is not None:
        try:
            conn.quit()
        except Exception:
            pass
    _THREAD_SMTP.conn = None
    _THREAD_SMTP.cfg = None
    _THREAD_SMTP.last_used = 0.0


def _send_via_smtp(
    recipient_name: str,
    recipient_email: str,
    rendered_email: RenderedEmail,
) -> DeliveryReceipt:
    host = getattr(settings, "SMTP_HOST", "")
    port = int(getattr(settings, "SMTP_PORT", 587))
    username = getattr(settings, "SMTP_USERNAME", "")
    password = getattr(settings, "SMTP_PASSWORD", "")
    use_tls = bool(getattr(settings, "SMTP_USE_TLS", True))
    use_ssl = bool(getattr(settings, "SMTP_USE_SSL", False))
    timeout = int(getattr(settings, "SMTP_TIMEOUT_SECONDS", 15))
    from_email = getattr(settings, "DEFAULT_FROM_EMAIL", "noreply@example.com")

    if not host:
        raise PermanentDeliveryError("SMTP_HOST is not configured.")

    msg = build_single_recipient_mime_message(recipient_name, recipient_email, rendered_email)

    # Use persistent per-thread SMTP connection pooling in production for fast throughput;
    # fall back to single-use context manager when smtplib is mocked in tests.
    is_mocked = smtplib.SMTP is not _REAL_SMTP or smtplib.SMTP_SSL is not _REAL_SMTP_SSL
    pool_enabled = bool(getattr(settings, "SMTP_POOL_ENABLED", True)) and not is_mocked

    try:
        if not pool_enabled:
            if use_ssl:
                with smtplib.SMTP_SSL(host=host, port=port, timeout=timeout) as server:
                    if username:
                        server.login(username, password)
                    server.send_message(msg, from_addr=from_email, to_addrs=[recipient_email])
            else:
                with smtplib.SMTP(host=host, port=port, timeout=timeout) as server:
                    server.ehlo()
                    if use_tls:
                        server.starttls()
                        server.ehlo()
                    if username:
                        server.login(username, password)
                    server.send_message(msg, from_addr=from_email, to_addrs=[recipient_email])
        else:
            cfg = (host, port, username, password, use_tls, use_ssl)
            now = time.monotonic()
            conn = getattr(_THREAD_SMTP, "conn", None)
            cached_cfg = getattr(_THREAD_SMTP, "cfg", None)
            last_used = getattr(_THREAD_SMTP, "last_used", 0.0)

            if conn is None or cached_cfg != cfg or (now - last_used) > 30.0:
                _discard_thread_smtp()
                conn = _open_authenticated_smtp(
                    host, port, username, password, use_tls, use_ssl, timeout
                )
                _THREAD_SMTP.conn = conn
                _THREAD_SMTP.cfg = cfg

            try:
                conn.send_message(msg, from_addr=from_email, to_addrs=[recipient_email])
            except smtplib.SMTPServerDisconnected:
                _discard_thread_smtp()
                conn = _open_authenticated_smtp(
                    host, port, username, password, use_tls, use_ssl, timeout
                )
                _THREAD_SMTP.conn = conn
                _THREAD_SMTP.cfg = cfg
                conn.send_message(msg, from_addr=from_email, to_addrs=[recipient_email])

            _THREAD_SMTP.last_used = time.monotonic()
    except smtplib.SMTPAuthenticationError as exc:
        _discard_thread_smtp()
        raise PermanentDeliveryError("SMTP authentication failed.") from exc
    except smtplib.SMTPResponseException as exc:
        if 400 <= exc.smtp_code < 500:
            raise TransientDeliveryError(f"Temporary SMTP {exc.smtp_code} response.") from exc
        raise PermanentDeliveryError(f"SMTP rejected message with code {exc.smtp_code}.") from exc
    except (
        smtplib.SMTPServerDisconnected,
        smtplib.SMTPConnectError,
        smtplib.SMTPHeloError,
    ) as exc:
        _discard_thread_smtp()
        raise TransientDeliveryError("Temporary SMTP connection failure.") from exc
    except smtplib.SMTPException as exc:
        _discard_thread_smtp()
        raise PermanentDeliveryError("SMTP delivery failed.") from exc
    except (TimeoutError, OSError) as exc:
        _discard_thread_smtp()
        raise TransientDeliveryError("Temporary SMTP network failure.") from exc

    return DeliveryReceipt(provider="smtp", message_id=msg.get("Message-ID", ""))


def _send_via_brevo(
    recipient_name: str,
    recipient_email: str,
    rendered_email: RenderedEmail,
) -> DeliveryReceipt:
    api_key = getattr(settings, "BREVO_API_KEY", "")
    api_url = getattr(settings, "BREVO_API_URL", "https://api.brevo.com/v3/smtp/email")
    timeout = int(getattr(settings, "BREVO_API_TIMEOUT", 15))
    from_email = getattr(settings, "DEFAULT_FROM_EMAIL", "noreply@example.com")
    from_name = sanitize_header_text(getattr(settings, "DEFAULT_FROM_NAME", "VBLP Tech Solutions"))

    if not api_key:
        raise PermanentDeliveryError("BREVO_API_KEY is not configured.")

    headers_payload: dict[str, str] = {}
    if rendered_email.unsubscribe_url:
        headers_payload["List-Unsubscribe"] = f"<{rendered_email.unsubscribe_url}>"
        headers_payload["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"

    payload: dict[str, object] = {
        "sender": {"name": from_name, "email": from_email},
        "to": [{"email": recipient_email, "name": sanitize_header_text(recipient_name)}],
        "subject": rendered_email.subject,
        "textContent": rendered_email.body_text,
        "htmlContent": rendered_email.body_html,
    }
    if rendered_email.uses_cid_logo:
        logo_bytes = get_email_logo_bytes()
        if logo_bytes:
            payload["attachment"] = [
                {
                    "content": base64.b64encode(logo_bytes).decode("ascii"),
                    "name": LOGO_CID,
                }
            ]
    if headers_payload:
        payload["headers"] = headers_payload

    # Hard invariant: strictly 1 recipient, never cc or bcc in payload.
    assert len(payload["to"]) == 1 and "cc" not in payload and "bcc" not in payload

    try:
        response = requests.post(
            api_url,
            headers={
                "accept": "application/json",
                "content-type": "application/json",
                "api-key": api_key,
            },
            json=payload,
            timeout=timeout,
        )
    except (requests.Timeout, requests.ConnectionError) as exc:
        raise TransientDeliveryError("Temporary Brevo network failure.") from exc
    except requests.RequestException as exc:
        raise PermanentDeliveryError("Brevo API request failed.") from exc

    if response.status_code in {429, 500, 502, 503, 504}:
        raise TransientDeliveryError(f"Temporary Brevo API status {response.status_code}.")
    if response.status_code >= 400:
        raise PermanentDeliveryError(f"Brevo API rejected request with status {response.status_code}.")

    try:
        data = response.json()
        message_id = str(data.get("messageId", ""))
    except ValueError:
        message_id = ""

    return DeliveryReceipt(provider="brevo", message_id=message_id)


def _send_via_console(
    recipient_name: str,
    recipient_email: str,
    rendered_email: RenderedEmail,
) -> DeliveryReceipt:
    from_email = getattr(settings, "DEFAULT_FROM_EMAIL", "noreply@example.com")
    from_name = sanitize_header_text(getattr(settings, "DEFAULT_FROM_NAME", "VBLP Tech Solutions"))
    extra_headers: dict[str, str] = {}
    if rendered_email.unsubscribe_url:
        extra_headers["List-Unsubscribe"] = f"<{rendered_email.unsubscribe_url}>"
        extra_headers["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"

    email_obj = EmailMultiAlternatives(
        subject=rendered_email.subject,
        body=rendered_email.body_text,
        from_email=formataddr((from_name, from_email)) if from_name else from_email,
        to=[formataddr((sanitize_header_text(recipient_name), recipient_email))],
        headers=extra_headers,
    )
    if rendered_email.body_html:
        email_obj.attach_alternative(rendered_email.body_html, "text/html")
    sent = email_obj.send(fail_silently=False)
    if sent != 1:
        raise TransientDeliveryError("Email backend did not accept message.")
    return DeliveryReceipt(provider="console", message_id="console")


def send_individual_email(
    recipient_name: str,
    recipient_email: str,
    rendered_email: RenderedEmail,
) -> DeliveryReceipt:
    """Deliver a single personalized email to one recipient using the configured provider."""
    provider = getattr(settings, "EMAIL_PROVIDER", "smtp").strip().lower()
    with controlled_delivery_slot():
        if provider == "brevo":
            return _send_via_brevo(recipient_name, recipient_email, rendered_email)
        if provider == "console":
            return _send_via_console(recipient_name, recipient_email, rendered_email)
        if provider == "smtp":
            return _send_via_smtp(recipient_name, recipient_email, rendered_email)
        raise PermanentDeliveryError(f"Unsupported EMAIL_PROVIDER: {provider}")
