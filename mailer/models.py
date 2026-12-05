"""Database models for staged uploads, campaigns, individual recipients, and unsubscribes."""

import uuid
from django.db import models


class UploadSession(models.Model):
    """Temporary staging metadata for an uploaded and validated recipient file."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    session_key = models.CharField(max_length=64, db_index=True)
    file_format = models.CharField(max_length=10)
    valid_count = models.PositiveIntegerField(default=0)
    invalid_count = models.PositiveIntegerField(default=0)
    duplicate_count = models.PositiveIntegerField(default=0)
    suppressed_count = models.PositiveIntegerField(default=0)
    is_dispatched = models.BooleanField(default=False)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"UploadSession({self.id}, valid={self.valid_count})"


class StagedRecipient(models.Model):
    """Validated recipient staged in DB until the user explicitly clicks SEND EMAILS."""

    upload_session = models.ForeignKey(
        UploadSession,
        on_delete=models.CASCADE,
        related_name="staged_recipients",
    )
    name = models.CharField(max_length=150)
    email = models.EmailField(max_length=254)

    class Meta:
        unique_together = [("upload_session", "email")]

    def __str__(self) -> str:
        return f"StagedRecipient(session={self.upload_session_id})"


class Campaign(models.Model):
    """Represents a personalized bulk email campaign with aggregate progress counters."""

    class Status(models.TextChoices):
        QUEUED = "QUEUED", "Queued"
        SENDING = "SENDING", "Sending"
        COMPLETED = "COMPLETED", "Completed"
        COMPLETED_WITH_FAILURES = "COMPLETED_WITH_FAILURES", "Completed with failures"
        FAILED = "FAILED", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    upload_session = models.OneToOneField(
        UploadSession,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="campaign",
    )
    idempotency_key = models.CharField(max_length=128, unique=True)
    session_key = models.CharField(max_length=64, db_index=True)
    subject = models.CharField(max_length=255)
    message_template = models.TextField()
    include_unsubscribe = models.BooleanField(default=True)
    consent_confirmed = models.BooleanField(default=False)
    status = models.CharField(
        max_length=32,
        choices=Status.choices,
        default=Status.QUEUED,
        db_index=True,
    )
    total_recipients = models.PositiveIntegerField(default=0)
    processed_count = models.PositiveIntegerField(default=0)
    accepted_count = models.PositiveIntegerField(default=0)
    failed_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"Campaign({self.id}, status={self.status})"


class CampaignRecipient(models.Model):
    """Internal per-recipient delivery record (never exposed in user-facing APIs or UI)."""

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        PROCESSING = "PROCESSING", "Processing"
        ACCEPTED = "ACCEPTED", "Accepted"
        FAILED = "FAILED", "Failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    campaign = models.ForeignKey(
        Campaign,
        on_delete=models.CASCADE,
        related_name="recipients",
    )
    name = models.CharField(max_length=150)
    email = models.EmailField(max_length=254)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    attempts = models.PositiveIntegerField(default=0)
    unsubscribe_token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    provider_message_id = models.CharField(max_length=255, blank=True, default="")
    error_category = models.CharField(max_length=100, blank=True, default="")
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = [("campaign", "email")]
        indexes = [
            models.Index(fields=["campaign", "status"]),
        ]

    def __str__(self) -> str:
        return f"CampaignRecipient(campaign={self.campaign_id}, status={self.status})"


class UnsubscribedEmail(models.Model):
    """Global suppression list for recipients who unsubscribed."""

    email = models.EmailField(max_length=254, unique=True)
    unsubscribed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-unsubscribed_at"]

    def __str__(self) -> str:
        return f"UnsubscribedEmail(id={self.pk})"
