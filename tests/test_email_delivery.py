"""Tests for individual email delivery (SMTP, Brevo), privacy invariants, and Celery retries."""

import smtplib
from unittest.mock import MagicMock, patch
import pytest
import requests

from mailer.models import Campaign, CampaignRecipient
from mailer.services.email_delivery import (
    PermanentDeliveryError,
    TransientDeliveryError,
    build_single_recipient_mime_message,
    send_individual_email,
)
from mailer.services.template_engine import RenderedEmail
from mailer.tasks import send_single_email_task


def test_mime_message_enforces_single_to_and_never_uses_cc_or_bcc(settings):
    settings.DEFAULT_FROM_EMAIL = "sender@vblp.in"
    settings.DEFAULT_FROM_NAME = "Team VBLP"
    rendered = RenderedEmail(
        subject="Welcome to VBLP",
        body_text="Dear Srinivas,\nWelcome!",
        body_html="<html><body><img src='cid:vblp-logo.png'><p>Dear Srinivas,</p></body></html>",
        unsubscribe_url="http://localhost:8000/unsubscribe/abc/",
        uses_cid_logo=True,
    )

    msg = build_single_recipient_mime_message("Srinivas", "srinivas@gmail.com", rendered)

    assert len(msg.get_all("To", [])) == 1
    assert "srinivas@gmail.com" in msg["To"]
    assert "Cc" not in msg
    assert "Bcc" not in msg
    assert msg["List-Unsubscribe"] == "<http://localhost:8000/unsubscribe/abc/>"
    assert msg["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    raw_mime = msg.as_string()
    assert "text/html" in raw_mime
    assert "vblp-logo.png" in raw_mime


def test_smtp_delivery_sends_single_recipient_without_cc_bcc(settings):
    settings.EMAIL_PROVIDER = "smtp"
    settings.SMTP_HOST = "smtp.example.com"
    settings.SMTP_PORT = 587
    settings.SMTP_USE_TLS = True
    settings.SMTP_USE_SSL = False
    settings.SMTP_USERNAME = "user"
    settings.SMTP_PASSWORD = "secret-password"
    settings.CELERY_BROKER_URL = "memory://"

    mock_smtp_instance = MagicMock()
    mock_smtp_cls = MagicMock()
    mock_smtp_cls.return_value.__enter__.return_value = mock_smtp_instance

    rendered = RenderedEmail(
        subject="Welcome",
        body_text="Dear Rahul, hello!",
        body_html="<p>Dear Rahul, hello!</p>",
        unsubscribe_url="http://localhost:8000/unsubscribe/123/",
        uses_cid_logo=False,
    )

    with patch("mailer.services.email_delivery.smtplib.SMTP", mock_smtp_cls):
        receipt = send_individual_email("Rahul", "rahul@gmail.com", rendered)

    assert receipt.provider == "smtp"
    mock_smtp_instance.starttls.assert_called_once()
    mock_smtp_instance.login.assert_called_once_with("user", "secret-password")
    mock_smtp_instance.send_message.assert_called_once()
    _, kwargs = mock_smtp_instance.send_message.call_args
    assert kwargs["to_addrs"] == ["rahul@gmail.com"]


def test_brevo_delivery_sends_single_recipient_and_retries_transient_errors(settings):
    settings.EMAIL_PROVIDER = "brevo"
    settings.BREVO_API_KEY = "xkeysib-secret"
    settings.BREVO_API_URL = "https://api.brevo.com/v3/smtp/email"
    settings.CELERY_BROKER_URL = "memory://"

    rendered = RenderedEmail(
        subject="Welcome",
        body_text="Dear Karthik, hello!",
        body_html="<p>Dear Karthik, hello!</p><img src='cid:vblp-logo.png'>",
        unsubscribe_url="http://localhost:8000/unsubscribe/456/",
        uses_cid_logo=True,
    )

    ok_response = MagicMock(status_code=201)
    ok_response.json.return_value = {"messageId": "<msg-123>"}

    with patch("mailer.services.email_delivery.requests.post", return_value=ok_response) as post_mock:
        receipt = send_individual_email("Karthik", "karthik@gmail.com", rendered)

    assert receipt.provider == "brevo"
    assert receipt.message_id == "<msg-123>"
    sent_payload = post_mock.call_args.kwargs["json"]
    assert sent_payload["to"] == [{"email": "karthik@gmail.com", "name": "Karthik"}]
    assert "htmlContent" in sent_payload
    assert sent_payload["attachment"][0]["name"] == "vblp-logo.png"
    assert "cc" not in sent_payload
    assert "bcc" not in sent_payload

    rate_limited = MagicMock(status_code=429)
    with patch("mailer.services.email_delivery.requests.post", return_value=rate_limited):
        with pytest.raises(TransientDeliveryError):
            send_individual_email("Karthik", "karthik@gmail.com", rendered)

    bad_auth = MagicMock(status_code=401)
    with patch("mailer.services.email_delivery.requests.post", return_value=bad_auth):
        with pytest.raises(PermanentDeliveryError):
            send_individual_email("Karthik", "karthik@gmail.com", rendered)


@pytest.mark.django_db
def test_celery_task_retries_transient_smtp_error_and_succeeds(settings):
    settings.EMAIL_PROVIDER = "smtp"
    settings.SMTP_HOST = "smtp.example.com"
    settings.CELERY_TASK_ALWAYS_EAGER = True
    settings.CELERY_BROKER_URL = "memory://"
    settings.EMAIL_MAX_RETRIES = 2

    campaign = Campaign.objects.create(
        idempotency_key="retry-test-key",
        session_key="sess-1",
        subject="Welcome to VBLP",
        message_template="Dear {{Name}},\nWelcome!",
        consent_confirmed=True,
        total_recipients=1,
    )
    recipient = CampaignRecipient.objects.create(
        campaign=campaign,
        name="Srinivas",
        email="srinivas@gmail.com",
    )

    call_count = {"n": 0}

    def flaky_send(*args, **kwargs):
        call_count["n"] += 1
        if call_count["n"] == 1:
            raise TransientDeliveryError("Temporary 421 error")
        return MagicMock(provider="smtp", message_id="ok-2")

    with patch("mailer.tasks.send_individual_email", side_effect=flaky_send):
        send_single_email_task.delay(str(recipient.id))

    campaign.refresh_from_db()
    recipient.refresh_from_db()
    assert call_count["n"] == 2
    assert recipient.status == CampaignRecipient.Status.ACCEPTED
    assert campaign.processed_count == 1
    assert campaign.accepted_count == 1
    assert campaign.failed_count == 0
    assert campaign.status == Campaign.Status.COMPLETED


@pytest.mark.django_db
def test_db_lock_after_send_does_not_duplicate_email(settings):
    from django.db import OperationalError

    settings.EMAIL_PROVIDER = "smtp"
    settings.SMTP_HOST = "smtp.example.com"
    settings.CELERY_TASK_ALWAYS_EAGER = True
    settings.CELERY_BROKER_URL = "memory://"
    settings.EMAIL_MAX_RETRIES = 2

    campaign = Campaign.objects.create(
        idempotency_key="no-dup-on-db-lock",
        session_key="sess-2",
        subject="Welcome",
        message_template="Hello {{Name}}",
        consent_confirmed=True,
        total_recipients=1,
    )
    recipient = CampaignRecipient.objects.create(
        campaign=campaign,
        name="Rahul",
        email="rahul@gmail.com",
    )

    send_calls = {"n": 0}
    db_calls = {"n": 0}

    def send_once(*args, **kwargs):
        send_calls["n"] += 1
        return MagicMock(provider="smtp", message_id="msg-once")

    from mailer.services.progress_tracker import record_recipient_outcome as real_record

    def flaky_record(*args, **kwargs):
        db_calls["n"] += 1
        if db_calls["n"] == 1:
            raise OperationalError("database is locked")
        return real_record(*args, **kwargs)

    with (
        patch("mailer.tasks.send_individual_email", side_effect=send_once),
        patch("mailer.tasks.record_recipient_outcome", side_effect=flaky_record),
    ):
        send_single_email_task.delay(str(recipient.id))

    campaign.refresh_from_db()
    recipient.refresh_from_db()
    assert send_calls["n"] == 1
    assert db_calls["n"] == 2
    assert recipient.status == CampaignRecipient.Status.ACCEPTED
    assert campaign.accepted_count == 1


def test_controlled_delivery_slot_propagates_errors_with_redis_url(settings):
    from mailer.services.email_delivery import _REDIS_CLIENTS, controlled_delivery_slot

    _REDIS_CLIENTS.clear()
    settings.CELERY_BROKER_URL = "redis://127.0.0.1:6379/0"
    fake_redis = MagicMock()
    fake_redis.incr.return_value = 1

    with patch("redis.from_url", return_value=fake_redis):
        with pytest.raises(PermanentDeliveryError, match="boom"):
            with controlled_delivery_slot():
                raise PermanentDeliveryError("boom")
    _REDIS_CLIENTS.clear()


def test_smtp_auth_error_is_permanent_not_caught_as_oserror(settings):
    settings.EMAIL_PROVIDER = "smtp"
    settings.SMTP_HOST = "smtp.example.com"
    settings.SMTP_PORT = 587
    settings.SMTP_USE_TLS = True
    settings.SMTP_USE_SSL = False
    settings.SMTP_USERNAME = "user"
    settings.SMTP_PASSWORD = "bad"
    settings.CELERY_BROKER_URL = "memory://"

    mock_smtp_instance = MagicMock()
    mock_smtp_instance.login.side_effect = smtplib.SMTPAuthenticationError(535, b"5.7.8 Auth failed")
    mock_smtp_cls = MagicMock()
    mock_smtp_cls.return_value.__enter__.return_value = mock_smtp_instance

    rendered = RenderedEmail(
        subject="Welcome",
        body_text="Hello",
        body_html="<p>Hello</p>",
        unsubscribe_url=None,
        uses_cid_logo=False,
    )

    with patch("mailer.services.email_delivery.smtplib.SMTP", mock_smtp_cls):
        with pytest.raises(PermanentDeliveryError, match="authentication failed"):
            send_individual_email("Rahul", "rahul@gmail.com", rendered)
