"""Celery background tasks for campaign fan-out and individual email delivery."""

import random
import time
from celery import shared_task
from celery.exceptions import MaxRetriesExceededError
from django.conf import settings
from django.db import OperationalError
from mailer.models import CampaignRecipient, UnsubscribedEmail
from mailer.services.email_delivery import (
    PermanentDeliveryError,
    TransientDeliveryError,
    send_individual_email,
)
from mailer.services.progress_tracker import (
    increment_recipient_attempt,
    mark_campaign_sending,
    record_recipient_outcome,
)
from mailer.services.template_engine import (
    build_unsubscribe_url,
    render_personalized_email,
)


def _record_outcome_with_db_retry(
    *,
    recipient_id,
    accepted: bool,
    provider_message_id: str = "",
    error_category: str = "",
) -> None:
    """Persist delivery outcome with short DB lock retries so email is never re-sent."""
    for attempt in range(5):
        try:
            record_recipient_outcome(
                recipient_id=recipient_id,
                accepted=accepted,
                provider_message_id=provider_message_id,
                error_category=error_category,
            )
            return
        except OperationalError:
            if attempt == 4:
                raise
            time.sleep(0.15 * (attempt + 1))


@shared_task(ignore_result=True)
def dispatch_campaign_task(campaign_id: str) -> None:
    """Fan out one independent delivery task per valid campaign recipient."""
    mark_campaign_sending(campaign_id)
    recipient_ids = list(
        CampaignRecipient.objects.filter(
            campaign_id=campaign_id,
            status=CampaignRecipient.Status.PENDING,
        )
        .order_by("id")
        .values_list("id", flat=True)
    )
    for recipient_id in recipient_ids:
        send_single_email_task.delay(str(recipient_id))


@shared_task(bind=True, ignore_result=True)
def send_single_email_task(self, recipient_id: str) -> None:
    """Personalize and deliver one individual email to one recipient with retry handling."""
    recipient = (
        CampaignRecipient.objects.select_related("campaign")
        .filter(id=recipient_id)
        .first()
    )
    if recipient is None:
        return

    if recipient.status in {
        CampaignRecipient.Status.ACCEPTED,
        CampaignRecipient.Status.FAILED,
    }:
        return

    if UnsubscribedEmail.objects.filter(email=recipient.email.lower()).exists():
        _record_outcome_with_db_retry(
            recipient_id=recipient.id,
            accepted=False,
            error_category="unsubscribed",
        )
        return

    increment_recipient_attempt(recipient.id)

    campaign = recipient.campaign
    unsubscribe_url = build_unsubscribe_url(str(recipient.unsubscribe_token))
    rendered = render_personalized_email(
        subject_template=campaign.subject,
        message_template=campaign.message_template,
        recipient_name=recipient.name,
        unsubscribe_url=unsubscribe_url,
        include_unsubscribe=campaign.include_unsubscribe,
    )

    max_retries = int(getattr(settings, "EMAIL_MAX_RETRIES", 3))

    try:
        receipt = send_individual_email(
            recipient_name=recipient.name,
            recipient_email=recipient.email,
            rendered_email=rendered,
        )
    except TransientDeliveryError as exc:
        if self.request.retries < max_retries:
            countdown = min(60, (2 ** self.request.retries) + random.randint(0, 2))
            try:
                raise self.retry(exc=exc, countdown=countdown, max_retries=max_retries)
            except MaxRetriesExceededError:
                pass
        _record_outcome_with_db_retry(
            recipient_id=recipient.id,
            accepted=False,
            error_category="transient_exhausted",
        )
        return
    except PermanentDeliveryError:
        _record_outcome_with_db_retry(
            recipient_id=recipient.id,
            accepted=False,
            error_category="permanent_failure",
        )
        return
    except Exception:
        if self.request.retries < max_retries:
            countdown = min(60, (2 ** self.request.retries) + random.randint(0, 2))
            try:
                raise self.retry(countdown=countdown, max_retries=max_retries)
            except MaxRetriesExceededError:
                pass
        _record_outcome_with_db_retry(
            recipient_id=recipient.id,
            accepted=False,
            error_category="unexpected_error",
        )
        return

    # Delivery already succeeded; persist outcome without re-running send_individual_email.
    _record_outcome_with_db_retry(
        recipient_id=recipient.id,
        accepted=True,
        provider_message_id=receipt.message_id,
    )
