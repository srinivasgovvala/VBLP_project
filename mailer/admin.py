"""Django admin registrations exposing aggregate campaign metrics only."""

from django.contrib import admin
from .models import Campaign, UnsubscribedEmail


@admin.register(Campaign)
class CampaignAdmin(admin.ModelAdmin):
    """Read-only aggregate view of campaigns without recipient PII."""

    list_display = (
        "id",
        "status",
        "total_recipients",
        "processed_count",
        "accepted_count",
        "failed_count",
        "created_at",
    )
    readonly_fields = (
        "id",
        "idempotency_key",
        "status",
        "total_recipients",
        "processed_count",
        "accepted_count",
        "failed_count",
        "created_at",
        "started_at",
        "completed_at",
    )


@admin.register(UnsubscribedEmail)
class UnsubscribedEmailAdmin(admin.ModelAdmin):
    """Suppression list timestamps."""

    list_display = ("id", "unsubscribed_at")
