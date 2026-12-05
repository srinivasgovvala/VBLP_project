"""End-to-end tests for upload -> explicit SEND EMAILS -> individual delivery -> progress & unsubscribe."""

import json
import pytest
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile

from mailer.models import Campaign, UnsubscribedEmail


@pytest.mark.django_db(transaction=True)
def test_upload_does_not_send_until_explicit_send_button(client, settings):
    settings.EMAIL_PROVIDER = "console"
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    settings.CELERY_TASK_ALWAYS_EAGER = True
    settings.CELERY_BROKER_URL = "memory://"

    csv_file = SimpleUploadedFile(
        "recipients.csv",
        (
            "Name,Email\n"
            "Srinivas,srinivas@gmail.com\n"
            "Rahul,rahul@gmail.com\n"
            "Karthik,karthik@gmail.com\n"
        ).encode("utf-8"),
        content_type="text/csv",
    )

    # Step 1: Upload file -> validates and stages, ZERO emails sent.
    upload_resp = client.post("/api/upload/", {"file": csv_file})
    assert upload_resp.status_code == 201
    upload_data = upload_resp.json()
    assert upload_data["ok"] is True
    assert upload_data["valid_count"] == 3
    assert len(mail.outbox) == 0
    assert Campaign.objects.count() == 0

    # Step 2: User edits subject & message and clicks SEND EMAILS.
    send_payload = {
        "upload_id": upload_data["upload_id"],
        "idempotency_key": upload_data["idempotency_key"],
        "subject": "Welcome to VBLP",
        "message": "Dear {{Name}},\n\nWelcome to our event.\n\nRegards,\nTeam VBLP",
        "consent_confirmed": True,
        "include_unsubscribe": True,
    }
    send_resp = client.post(
        "/api/campaigns/send/",
        data=json.dumps(send_payload),
        content_type="application/json",
    )
    assert send_resp.status_code == 202
    send_data = send_resp.json()
    campaign_id = send_data["campaign_id"]

    # Step 3: Verify 3 strictly individual personalized emails were sent.
    assert len(mail.outbox) == 3
    delivered_by_to = {}
    for msg in mail.outbox:
        assert len(msg.to) == 1
        assert msg.cc == []
        assert msg.bcc == []
        assert msg.subject == "Welcome to VBLP"
        delivered_by_to[msg.to[0]] = msg.body

    assert any("srinivas@gmail.com" in addr for addr in delivered_by_to)
    for addr, body in delivered_by_to.items():
        if "srinivas@gmail.com" in addr:
            assert "Dear Srinivas," in body
            assert "Rahul" not in body
        elif "rahul@gmail.com" in addr:
            assert "Dear Rahul," in body
            assert "Srinivas" not in body
        elif "karthik@gmail.com" in addr:
            assert "Dear Karthik," in body
            assert "Srinivas" not in body

    # Step 4: Double-clicking SEND EMAILS does NOT trigger duplicate sends.
    dup_resp = client.post(
        "/api/campaigns/send/",
        data=json.dumps(send_payload),
        content_type="application/json",
    )
    assert dup_resp.status_code == 200
    assert dup_resp.json()["duplicate_prevented"] is True
    assert len(mail.outbox) == 3
    assert Campaign.objects.count() == 1

    # Step 5: Poll aggregate progress endpoint.
    prog_resp = client.get(f"/api/campaigns/{campaign_id}/progress/")
    assert prog_resp.status_code == 200
    prog_data = prog_resp.json()
    assert prog_data["total_recipients"] == 3
    assert prog_data["processed"] == 3
    assert prog_data["accepted"] == 3
    assert prog_data["failed"] == 0
    assert prog_data["progress_percent"] == 100
    assert prog_data["is_finished"] is True
    assert (
        prog_data["summary_text"]
        == "Campaign Completed. 3 emails processed. 3 accepted by provider. 0 failed."
    )


@pytest.mark.django_db
def test_send_requires_consent_confirmation(client):
    csv_file = SimpleUploadedFile(
        "recipients.csv",
        b"Name,Email\nSrinivas,srinivas@gmail.com\n",
        content_type="text/csv",
    )
    upload_data = client.post("/api/upload/", {"file": csv_file}).json()

    resp = client.post(
        "/api/campaigns/send/",
        data=json.dumps(
            {
                "upload_id": upload_data["upload_id"],
                "idempotency_key": upload_data["idempotency_key"],
                "subject": "Hi",
                "message": "Hello {{Name}}",
                "consent_confirmed": False,
            }
        ),
        content_type="application/json",
    )
    assert resp.status_code == 400
    assert "consented" in resp.json()["error"].lower()


@pytest.mark.django_db(transaction=True)
def test_unsubscribe_endpoint_suppresses_future_uploads(client, settings):
    settings.EMAIL_PROVIDER = "console"
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    settings.CELERY_TASK_ALWAYS_EAGER = True
    settings.CELERY_BROKER_URL = "memory://"

    csv_file = SimpleUploadedFile(
        "recipients.csv",
        b"Name,Email\nSrinivas,srinivas@gmail.com\nRahul,rahul@gmail.com\n",
        content_type="text/csv",
    )
    upload_data = client.post("/api/upload/", {"file": csv_file}).json()
    client.post(
        "/api/campaigns/send/",
        data=json.dumps(
            {
                "upload_id": upload_data["upload_id"],
                "idempotency_key": upload_data["idempotency_key"],
                "subject": "News",
                "message": "Hello {{Name}}",
                "consent_confirmed": True,
                "include_unsubscribe": True,
            }
        ),
        content_type="application/json",
    )

    srinivas_msg = next(m for m in mail.outbox if "srinivas@gmail.com" in m.to[0])
    unsub_header = srinivas_msg.extra_headers["List-Unsubscribe"].strip("<>")
    unsub_path = "/" + unsub_header.split("/", 3)[-1]

    unsub_resp = client.get(unsub_path)
    assert unsub_resp.status_code == 200
    assert UnsubscribedEmail.objects.filter(email="srinivas@gmail.com").exists()

    # Subsequent upload filters out the unsubscribed address.
    csv_file_2 = SimpleUploadedFile(
        "recipients2.csv",
        b"Name,Email\nSrinivas,srinivas@gmail.com\nRahul,rahul@gmail.com\n",
        content_type="text/csv",
    )
    upload_2 = client.post("/api/upload/", {"file": csv_file_2}).json()
    assert upload_2["valid_count"] == 1
    assert upload_2["suppressed_count"] == 1
