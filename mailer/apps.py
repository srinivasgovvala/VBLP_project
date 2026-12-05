"""AppConfig for mailer."""

from django.apps import AppConfig


def _configure_sqlite_wal(sender, connection, **kwargs) -> None:
    """Enable SQLite WAL mode and busy timeout for safe multi-threaded Celery access."""
    if connection.vendor == "sqlite":
        with connection.cursor() as cursor:
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA synchronous=NORMAL;")
            cursor.execute("PRAGMA busy_timeout=30000;")


class MailerConfig(AppConfig):
    """Configuration for the mailer Django app."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "mailer"

    def ready(self) -> None:
        from django.db.backends.signals import connection_created

        connection_created.connect(_configure_sqlite_wal, dispatch_uid="mailer_sqlite_wal")
