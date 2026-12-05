"""HTTP views for the campaign UI, file upload, send trigger, progress polling, and unsubscribe."""

import json
import uuid
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from mailer.models import Campaign
from mailer.services.campaign_manager import (
    CampaignError,
    create_upload_session,
    get_suppressed_emails,
    record_unsubscribe_by_token,
    start_campaign_from_upload,
)
from mailer.services.file_upload import FileValidationError, process_uploaded_file
from mailer.services.progress_tracker import serialize_campaign_progress
from mailer.services.template_engine import PRESET_TEMPLATES, TemplateValidationError


def _ensure_session_key(request: HttpRequest) -> str:
    if not request.session.session_key:
        request.session.create()
    return request.session.session_key


@ensure_csrf_cookie
@require_GET
def index_view(request: HttpRequest) -> HttpResponse:
    """Render the main Personalized Bulk Email Sender workspace."""
    _ensure_session_key(request)
    return render(
        request,
        "mailer/index.html",
        {
            "preset_templates_json": json.dumps(PRESET_TEMPLATES),
            "preset_templates": PRESET_TEMPLATES,
        },
    )


@require_POST
def upload_recipients_view(request: HttpRequest) -> JsonResponse:
    """Validate and stage an uploaded CSV, Excel, or TXT file without sending emails."""
    session_key = _ensure_session_key(request)
    uploaded_file = request.FILES.get("file")

    try:
        suppressed = get_suppressed_emails()
        parse_result = process_uploaded_file(uploaded_file, suppressed_emails=suppressed)
        upload_session = create_upload_session(session_key=session_key, parse_result=parse_result)
    except FileValidationError as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=400)

    # Privacy guarantee: return aggregate counts only; never return recipient names or emails.
    return JsonResponse(
        {
            "ok": True,
            "upload_id": str(upload_session.id),
            "idempotency_key": str(uuid.uuid4()),
            "file_format": upload_session.file_format,
            "valid_count": upload_session.valid_count,
            "invalid_count": upload_session.invalid_count,
            "duplicate_count": upload_session.duplicate_count,
            "suppressed_count": upload_session.suppressed_count,
        },
        status=201,
    )


@require_POST
def send_campaign_view(request: HttpRequest) -> JsonResponse:
    """Start an individual-email campaign only after explicit user click on SEND EMAILS."""
    session_key = _ensure_session_key(request)
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JsonResponse({"ok": False, "error": "Invalid JSON request body."}, status=400)

    upload_id = str(payload.get("upload_id", "")).strip()
    idempotency_key = str(payload.get("idempotency_key", "")).strip()
    subject = str(payload.get("subject", ""))
    message = str(payload.get("message", ""))
    consent_confirmed = bool(payload.get("consent_confirmed", False))
    include_unsubscribe = bool(payload.get("include_unsubscribe", True))

    try:
        campaign, created_now = start_campaign_from_upload(
            session_key=session_key,
            upload_id=upload_id,
            idempotency_key=idempotency_key,
            subject=subject,
            message_template=message,
            consent_confirmed=consent_confirmed,
            include_unsubscribe=include_unsubscribe,
        )
    except (CampaignError, TemplateValidationError) as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=400)

    progress_data = serialize_campaign_progress(campaign)
    progress_data["ok"] = True
    progress_data["duplicate_prevented"] = not created_now
    return JsonResponse(progress_data, status=202 if created_now else 200)


@require_GET
def campaign_progress_view(request: HttpRequest, campaign_id: uuid.UUID) -> JsonResponse:
    """Return aggregate-only sending progress for a campaign owned by the current session."""
    session_key = _ensure_session_key(request)
    campaign = Campaign.objects.filter(id=campaign_id, session_key=session_key).first()
    if campaign is None:
        return JsonResponse({"ok": False, "error": "Campaign not found."}, status=404)

    progress_data = serialize_campaign_progress(campaign)
    progress_data["ok"] = True
    return JsonResponse(progress_data)


@require_http_methods(["GET", "POST"])
def unsubscribe_view(request: HttpRequest, token: uuid.UUID) -> HttpResponse:
    """Handle one-click and browser-based recipient unsubscribe requests without exposing PII."""
    success = record_unsubscribe_by_token(str(token))
    if request.method == "POST":
        return HttpResponse(status=200 if success else 404)
    return render(
        request,
        "mailer/unsubscribe.html",
        {"success": success},
        status=200 if success else 404,
    )
