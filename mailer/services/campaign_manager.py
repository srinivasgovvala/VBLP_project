"""Campaign orchestration, staging, idempotent dispatch, and unsubscribe management."""

from datetime import timedelta
import uuid
from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from mailer.models import Campaign, CampaignRecipient, StagedRecipient, UnsubscribedEmail, UploadSession
from .file_upload import ParseResult
from .template_engine import validate_template_inputs


class CampaignError(Exception):
    """Raised when campaign creation or dispatch fails validation."""


def purge_expired_upload_sessions() -> int:
    """Delete expired, undispatched upload sessions and their staged recipients."""
    now = timezone.now()
    deleted_count, _ = UploadSession.objects.filter(
        is_dispatched=False,
        expires_at__lt=now,
    ).delete()
    return deleted_count


def get_suppressed_emails() -> set[str]:
    """Return lowercase emails present in the global unsubscribe list."""
    return set(UnsubscribedEmail.objects.values_list("email", flat=True))


def create_upload_session(session_key: str, parse_result: ParseResult) -> UploadSession:
    """Persist validated recipients into a short-lived UploadSession without sending emails."""
    purge_expired_upload_sessions()
    ttl_hours = int(getattr(settings, "UPLOAD_SESSION_TTL_HOURS", 6))
    expires_at = timezone.now() + timedelta(hours=ttl_hours)

    with transaction.atomic():
        upload_session = UploadSession.objects.create(
            session_key=session_key,
            file_format=parse_result.file_format,
            valid_count=parse_result.valid_count,
            invalid_count=parse_result.invalid_count,
            duplicate_count=parse_result.duplicate_count,
            suppressed_count=parse_result.suppressed_count,
            expires_at=expires_at,
        )
        StagedRecipient.objects.bulk_create(
            [
                StagedRecipient(
                    upload_session=upload_session,
                    name=rec.name,
                    email=rec.email,
                )
                for rec in parse_result.recipients
            ],
            batch_size=1000,
        )
    return upload_session


def start_campaign_from_upload(
    *,
    session_key: str,
    upload_id: str,
    idempotency_key: str,
    subject: str,
    message_template: str,
    consent_confirmed: bool,
    include_unsubscribe: bool = True,
) -> tuple[Campaign, bool]:
    """Create a Campaign from an UploadSession and queue individual delivery tasks once.

    Returns (campaign, created_now). Duplicate/double-click requests with the same
    idempotency_key or already-dispatched upload_id return (existing_campaign, False).
    """
    if not consent_confirmed:
        raise CampaignError(
            "You must confirm that all recipients have consented to receive these emails."
        )

    clean_subject, clean_message = validate_template_inputs(subject, message_template)

    clean_idem_key = (idempotency_key or "").strip() or str(uuid.uuid4())
    if len(clean_idem_key) > 128:
        raise CampaignError("Invalid idempotency key.")

    existing = Campaign.objects.filter(idempotency_key=clean_idem_key, session_key=session_key).first()
    if existing is not None:
        return existing, False

    try:
        parsed_upload_uuid = uuid.UUID(str(upload_id))
    except ValueError as exc:
        raise CampaignError("Invalid upload reference.") from exc

    from mailer.tasks import dispatch_campaign_task

    try:
        with transaction.atomic():
            upload_session = (
                UploadSession.objects.select_for_update()
                .filter(id=parsed_upload_uuid, session_key=session_key)
                .first()
            )
            if upload_session is None:
                raise CampaignError("Uploaded recipient list was not found or belongs to another session.")

            if upload_session.is_dispatched:
                dispatched_campaign = getattr(upload_session, "campaign", None)
                if dispatched_campaign is not None:
                    return dispatched_campaign, False
                raise CampaignError("This recipient list has already been dispatched.")

            if upload_session.expires_at < timezone.now():
                raise CampaignError("This upload has expired. Please upload the recipient file again.")

            suppressed = get_suppressed_emails()
            staged = list(upload_session.staged_recipients.all().order_by("id"))
            eligible = [row for row in staged if row.email.lower() not in suppressed]
            if not eligible:
                raise CampaignError("No eligible subscribed recipients remain to send.")

            campaign = Campaign.objects.create(
                upload_session=upload_session,
                idempotency_key=clean_idem_key,
                session_key=session_key,
                subject=clean_subject,
                message_template=clean_message,
                include_unsubscribe=include_unsubscribe,
                consent_confirmed=True,
                status=Campaign.Status.QUEUED,
                total_recipients=len(eligible),
            )

            CampaignRecipient.objects.bulk_create(
                [
                    CampaignRecipient(
                        campaign=campaign,
                        name=row.name,
                        email=row.email,
                    )
                    for row in eligible
                ],
                batch_size=1000,
            )

            # Remove staged copies immediately once transferred to CampaignRecipient.
            upload_session.staged_recipients.all().delete()
            upload_session.is_dispatched = True
            upload_session.save(update_fields=["is_dispatched"])

            campaign_id_str = str(campaign.id)
            transaction.on_commit(lambda: dispatch_campaign_task.delay(campaign_id_str))

        return campaign, True
    except IntegrityError:
        existing = Campaign.objects.filter(idempotency_key=clean_idem_key, session_key=session_key).first()
        if existing is not None:
            return existing, False
        raise CampaignError("Duplicate campaign execution prevented.")


def record_unsubscribe_by_token(token_str: str) -> bool:
    """Add recipient email to UnsubscribedEmail using their opaque UUID token."""
    try:
        token_uuid = uuid.UUID(str(token_str))
    except ValueError:
        return False

    recipient = CampaignRecipient.objects.filter(unsubscribe_token=token_uuid).first()
    if recipient is None:
        return False

    UnsubscribedEmail.objects.get_or_create(email=recipient.email.strip().lower())
    return True
