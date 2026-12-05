"""Privacy and security regression tests."""

import json
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile


@pytest.mark.django_db
def test_responses_and_ui_never_expose_recipient_pii_cc_bcc_or_secrets(client, settings):
    settings.EMAIL_PROVIDER = "console"
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    settings.CELERY_TASK_ALWAYS_EAGER = True
    settings.CELERY_BROKER_URL = "memory://"
    settings.BREVO_API_KEY = "super-secret-brevo-key"
    settings.SMTP_PASSWORD = "super-secret-smtp-password"

    home_resp = client.get("/")
    assert home_resp.status_code == 200
    home_html = home_resp.content.decode("utf-8")
    assert 'name="cc"' not in home_html.lower()
    assert 'name="bcc"' not in home_html.lower()
    assert "super-secret-brevo-key" not in home_html
    assert "super-secret-smtp-password" not in home_html

    secret_email = "private.person.99@example.org"
    secret_name = "ConfidentialName99"
    csv_file = SimpleUploadedFile(
        "recipients.csv",
        f"Name,Email\n{secret_name},{secret_email}\n".encode("utf-8"),
        content_type="text/csv",
    )
    upload_resp = client.post("/api/upload/", {"file": csv_file})
    upload_text = upload_resp.content.decode("utf-8")
    assert secret_email not in upload_text
    assert secret_name not in upload_text

    upload_data = upload_resp.json()
    send_resp = client.post(
        "/api/campaigns/send/",
        data=json.dumps(
            {
                "upload_id": upload_data["upload_id"],
                "idempotency_key": upload_data["idempotency_key"],
                "subject": "Update",
                "message": "Hello {{Name}}",
                "consent_confirmed": True,
            }
        ),
        content_type="application/json",
    )
    send_text = send_resp.content.decode("utf-8")
    assert secret_email not in send_text
    assert secret_name not in send_text

    campaign_id = send_resp.json()["campaign_id"]
    prog_resp = client.get(f"/api/campaigns/{campaign_id}/progress/")
    prog_text = prog_resp.content.decode("utf-8")
    assert secret_email not in prog_text
    assert secret_name not in prog_text
    assert "super-secret-brevo-key" not in prog_text
    assert "super-secret-smtp-password" not in prog_text
