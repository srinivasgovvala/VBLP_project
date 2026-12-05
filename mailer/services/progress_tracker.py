"""Atomic campaign progress tracking and privacy-safe aggregate status serialization."""

from django.db import transaction
from django.db.models import Case, F, IntegerField, Value, When
from django.utils import timezone
from mailer.models import Campaign, CampaignRecipient


def _determine_campaign_status(
    total: int,
    processed: int,
    accepted: int,
    failed: int,
) -> str:
    if total == 0:
        return Campaign.Status.FAILED
    if processed == 0:
        return Campaign.Status.QUEUED
    if processed < total:
        return Campaign.Status.SENDING
    if failed == 0 and accepted == total:
        return Campaign.Status.COMPLETED
    if accepted == 0 and failed == total:
        return Campaign.Status.FAILED
    return Campaign.Status.COMPLETED_WITH_FAILURES


def mark_campaign_sending(campaign_id) -> None:
    """Transition a queued campaign into SENDING state."""
    now = timezone.now()
    with transaction.atomic():
        Campaign.objects.filter(id=campaign_id, status=Campaign.Status.QUEUED).update(
            status=Campaign.Status.SENDING,
            started_at=now,
        )


def record_recipient_outcome(
    recipient_id,
    accepted: bool,
    provider_message_id: str = "",
    error_category: str = "",
) -> bool:
    """Atomically record a terminal delivery result once and update aggregate campaign counters.

    Returns True if this call recorded the terminal transition, False if already finalized.
    """
    now = timezone.now()
    with transaction.atomic():
        recipient = (
            CampaignRecipient.objects.select_for_update()
            .select_related("campaign")
            .get(id=recipient_id)
        )
        if recipient.status in {
            CampaignRecipient.Status.ACCEPTED,
            CampaignRecipient.Status.FAILED,
        }:
            return False

        recipient.status = (
            CampaignRecipient.Status.ACCEPTED if accepted else CampaignRecipient.Status.FAILED
        )
        recipient.provider_message_id = provider_message_id[:255]
        recipient.error_category = error_category[:100]
        recipient.processed_at = now
        recipient.save(
            update_fields=[
                "status",
                "provider_message_id",
                "error_category",
                "processed_at",
            ]
        )

        campaign = Campaign.objects.select_for_update().get(id=recipient.campaign_id)
        campaign.processed_count += 1
        if accepted:
            campaign.accepted_count += 1
        else:
            campaign.failed_count += 1

        campaign.status = _determine_campaign_status(
            total=campaign.total_recipients,
            processed=campaign.processed_count,
            accepted=campaign.accepted_count,
            failed=campaign.failed_count,
        )
        if campaign.started_at is None:
            campaign.started_at = now
        if campaign.processed_count >= campaign.total_recipients:
            campaign.completed_at = now

        campaign.save(
            update_fields=[
                "processed_count",
                "accepted_count",
                "failed_count",
                "status",
                "started_at",
                "completed_at",
            ]
        )
        return True


def serialize_campaign_progress(campaign: Campaign) -> dict[str, object]:
    """Return aggregate-only progress fields; never include recipient PII or email logs."""
    total = campaign.total_recipients
    processed = campaign.processed_count
    accepted = campaign.accepted_count
    failed = campaign.failed_count
    progress_percent = round((processed / total) * 100) if total > 0 else 0
    is_finished = processed >= total and campaign.status in {
        Campaign.Status.COMPLETED,
        Campaign.Status.COMPLETED_WITH_FAILURES,
        Campaign.Status.FAILED,
    }

    if is_finished:
        summary_text = (
            f"Campaign Completed. {processed} emails processed. "
            f"{accepted} accepted by provider. {failed} failed."
        )
    elif campaign.status == Campaign.Status.SENDING:
        summary_text = "Sending individual personalized emails..."
    else:
        summary_text = "Campaign queued for individual email delivery."

    return {
        "campaign_id": str(campaign.id),
        "status": campaign.status,
        "status_label": campaign.get_status_display(),
        "total_recipients": total,
        "processed": processed,
        "accepted": accepted,
        "failed": failed,
        "progress_percent": progress_percent,
        "is_finished": is_finished,
        "summary_text": summary_text,
    }


def increment_recipient_attempt(recipient_id) -> int:
    """Atomically increment attempt count for a recipient and return the updated value."""
    with transaction.atomic():
        CampaignRecipient.objects.filter(id=recipient_id).update(
            attempts=F("attempts") + 1,
            status=Case(
                When(status=CampaignRecipient.Status.PENDING, then=Value(CampaignRecipient.Status.PROCESSING)),
                default=F("status"),
                output_field=CampaignRecipient._meta.get_field("status"),
            ),
        )
        return (
            CampaignRecipient.objects.filter(id=recipient_id)
            .values_list("attempts", flat=True)
            .get()
        )
