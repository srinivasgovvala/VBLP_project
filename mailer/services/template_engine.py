"""Email template validation, personalization ({{Name}}), HTML formatting, and unsubscribe links."""

from dataclasses import dataclass
import html
import re
from django.conf import settings
from django.template.loader import render_to_string
from django.utils.safestring import mark_safe

NAME_PLACEHOLDER_RE = re.compile(r"\{\{\s*Name\s*\}\}")
UNSUBSCRIBE_PLACEHOLDER_RE = re.compile(r"\{\{\s*UnsubscribeURL\s*\}\}")
HEADER_BREAK_RE = re.compile(r"[\r\n]+")
LOGO_CID = "vblp-logo.png"

PRESET_TEMPLATES = [
    {
        "id": "vblp_coding_round",
        "label": "VBLP Coding Round",
        "subject": "Welcome to the VBLP Coding Round",
        "message": (
            "Dear {{Name}},\n\n"
            "Welcome to the VBLP Coding Round! We are thrilled to have you participate "
            "and look forward to seeing your problem-solving skills in action.\n\n"
            "We wish you the very best of luck!\n\n"
            "Warm regards,\n"
            "Team VBLP"
        ),
    },
    {
        "id": "vblp_welcome",
        "label": "VBLP Tech Solutions Welcome",
        "subject": "Welcome to VBLP Tech Solutions",
        "message": (
            "Dear {{Name}},\n\n"
            "Thank you for connecting with VBLP Tech Solutions. "
            "We are delighted to welcome you and look forward to collaborating with you.\n\n"
            "Warm regards,\nTeam VBLP"
        ),
    },
    {
        "id": "company_onboarding",
        "label": "Company Onboarding",
        "subject": "Welcome to VBLP Tech Solutions",
        "message": (
            "Dear {{Name}},\n\n"
            "Thank you for registering with us.\n"
            "We are happy to welcome you.\n\n"
            "Best regards,\nTeam VBLP"
        ),
    },
    {
        "id": "general_announcement",
        "label": "General Announcement",
        "subject": "Important Update for {{Name}}",
        "message": (
            "Dear {{Name}},\n\n"
            "We wanted to share an important update with you.\n\n"
            "Best regards,\nTeam VBLP"
        ),
    },
]


class TemplateValidationError(Exception):
    """Raised when the email subject or message template is invalid."""


@dataclass(frozen=True)
class RenderedEmail:
    """Personalized single-recipient multipart email content."""

    subject: str
    body_text: str
    body_html: str
    unsubscribe_url: str | None
    uses_cid_logo: bool = False


def sanitize_header_text(value: str) -> str:
    """Remove CR/LF sequences to prevent email header injection."""
    return HEADER_BREAK_RE.sub(" ", (value or "")).strip()


def validate_template_inputs(subject: str, message_template: str) -> tuple[str, str]:
    """Validate and normalize campaign subject and message template."""
    clean_subject = sanitize_header_text(subject)
    clean_message = (message_template or "").strip()

    if not clean_subject:
        raise TemplateValidationError("Email subject is required.")
    if len(clean_subject) > 255:
        raise TemplateValidationError("Email subject must not exceed 255 characters.")
    if not clean_message:
        raise TemplateValidationError("Email message is required.")
    if len(clean_message) > 50000:
        raise TemplateValidationError("Email message exceeds the maximum allowed length.")

    return clean_subject, clean_message


def build_unsubscribe_url(unsubscribe_token: str) -> str:
    """Build an absolute one-click unsubscribe URL for a single recipient."""
    base_url = getattr(settings, "APP_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
    return f"{base_url}/unsubscribe/{unsubscribe_token}/"


def _escape_line_with_bold_name(line: str, escaped_name: str) -> str:
    """HTML-escape a line while rendering {{Name}} placeholders in bold."""
    parts = NAME_PLACEHOLDER_RE.split(line)
    bold_name = f'<strong style="color:#0f172a; font-weight:700;">{escaped_name}</strong>'
    return bold_name.join(html.escape(part) for part in parts)


def _format_plain_text_to_html(raw_template_body: str, recipient_name: str) -> str:
    """Convert message paragraphs into styled HTML paragraphs with bolded recipient name."""
    normalized = raw_template_body.replace("\r\n", "\n").strip()
    escaped_name = html.escape(recipient_name)
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", normalized) if p.strip()]
    rendered_paragraphs: list[str] = []
    for para in paragraphs:
        escaped_lines = "<br>".join(
            _escape_line_with_bold_name(line, escaped_name) for line in para.split("\n")
        )
        rendered_paragraphs.append(
            f'<p style="margin:0 0 14px; font-size:15px; line-height:1.75; color:#334155;">{escaped_lines}</p>'
        )
    if not rendered_paragraphs:
        return ""
    return mark_safe("\n".join(rendered_paragraphs))


def _resolve_logo_mode() -> tuple[str, str, bool]:
    """Choose the most reliable logo rendering mode for the configured email provider."""
    configured_url = getattr(settings, "EMAIL_LOGO_URL", "").strip()
    if configured_url:
        return "url", configured_url, False

    provider = getattr(settings, "EMAIL_PROVIDER", "smtp").strip().lower()
    if provider == "smtp":
        return "cid", f"cid:{LOGO_CID}", True

    base_url = getattr(settings, "APP_BASE_URL", "").rstrip("/")
    if base_url.startswith("https://"):
        return "url", f"{base_url}/static/mailer/img/{LOGO_CID}", False

    return "html", "", False


def render_personalized_email(
    subject_template: str,
    message_template: str,
    recipient_name: str,
    unsubscribe_url: str | None = None,
    include_unsubscribe: bool = True,
) -> RenderedEmail:
    """Render personalized plain-text and styled HTML content for a single recipient."""
    safe_name = sanitize_header_text(recipient_name) or "Recipient"

    # Lambda prevents backslash escapes inside recipient_name from affecting regex substitution.
    rendered_subject = sanitize_header_text(
        NAME_PLACEHOLDER_RE.sub(lambda _: safe_name, subject_template)
    )
    raw_core_template = (message_template or "").strip()
    rendered_core_body = NAME_PLACEHOLDER_RE.sub(lambda _: safe_name, raw_core_template).strip()

    effective_unsubscribe_url = unsubscribe_url if include_unsubscribe else None
    if effective_unsubscribe_url and UNSUBSCRIBE_PLACEHOLDER_RE.search(rendered_core_body):
        body_text = UNSUBSCRIBE_PLACEHOLDER_RE.sub(
            lambda _: effective_unsubscribe_url, rendered_core_body
        )
    elif effective_unsubscribe_url:
        body_text = (
            f"{rendered_core_body.rstrip()}\n\n"
            f"---\n"
            f"You are receiving this email because you opted in. "
            f"To unsubscribe from future emails, visit: {effective_unsubscribe_url}"
        )
    else:
        body_text = rendered_core_body

    html_template_source = (
        UNSUBSCRIBE_PLACEHOLDER_RE.sub(lambda _: effective_unsubscribe_url, raw_core_template)
        if effective_unsubscribe_url and UNSUBSCRIBE_PLACEHOLDER_RE.search(raw_core_template)
        else raw_core_template
    )
    logo_mode, logo_src, uses_cid_logo = _resolve_logo_mode()

    body_html = render_to_string(
        "mailer/email_base.html",
        {
            "subject": rendered_subject,
            "body_html": _format_plain_text_to_html(html_template_source, safe_name),
            "unsubscribe_url": effective_unsubscribe_url,
            "logo_mode": logo_mode,
            "logo_src": logo_src,
        },
    )

    return RenderedEmail(
        subject=rendered_subject,
        body_text=body_text,
        body_html=body_html,
        unsubscribe_url=effective_unsubscribe_url,
        uses_cid_logo=uses_cid_logo,
    )
