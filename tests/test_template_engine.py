"""Tests for email template personalization, header sanitization, and unsubscribe footers."""

import pytest
from mailer.services.template_engine import (
    TemplateValidationError,
    render_personalized_email,
    validate_template_inputs,
)


def test_render_replaces_name_placeholder_and_uses_cid_logo_for_smtp(settings):
    settings.EMAIL_PROVIDER = "smtp"
    settings.EMAIL_LOGO_URL = ""
    rendered = render_personalized_email(
        subject_template="Welcome to VBLP, {{Name}}",
        message_template="Dear {{Name}},\n\nWelcome to our event.\n\nRegards,\nTeam VBLP",
        recipient_name="Srinivas",
        unsubscribe_url="https://example.com/unsubscribe/token-123/",
        include_unsubscribe=True,
    )

    assert rendered.subject == "Welcome to VBLP, Srinivas"
    assert "Dear Srinivas," in rendered.body_text
    assert "Team VBLP" in rendered.body_text
    assert "{{Name}}" not in rendered.body_text
    assert "https://example.com/unsubscribe/token-123/" in rendered.body_text
    assert "VBLP Tech Solutions" in rendered.body_html
    assert "cid:vblp-logo.png" in rendered.body_html
    assert rendered.uses_cid_logo is True
    assert '<strong style="color:#0f172a; font-weight:700;">Srinivas</strong>' in rendered.body_html
    assert "https://example.com/unsubscribe/token-123/" in rendered.body_html


def test_render_uses_bulletproof_html_logo_for_brevo_without_public_url(settings):
    settings.EMAIL_PROVIDER = "brevo"
    settings.EMAIL_LOGO_URL = ""
    rendered = render_personalized_email(
        subject_template="Welcome to VBLP",
        message_template="Dear {{Name}},\n\nRegards,\nTeam VBLP",
        recipient_name="Rahul",
        unsubscribe_url=None,
        include_unsubscribe=False,
    )

    assert rendered.uses_cid_logo is False
    assert "cid:vblp-logo.png" not in rendered.body_html
    assert "VBLP" in rendered.body_html
    assert "TECH SOLUTIONS" in rendered.body_html
    assert "Team VBLP" in rendered.body_html


def test_default_preset_matches_vblp_coding_round_message():
    from mailer.services.template_engine import PRESET_TEMPLATES

    first = PRESET_TEMPLATES[0]
    assert first["subject"] == "Welcome to the VBLP Coding Round"
    assert first["message"] == (
        "Dear {{Name}},\n\n"
        "Welcome to the VBLP Coding Round! We are thrilled to have you participate "
        "and look forward to seeing your problem-solving skills in action.\n\n"
        "We wish you the very best of luck!\n\n"
        "Warm regards,\n"
        "Team VBLP"
    )


def test_render_escapes_html_in_body_and_supports_external_logo_url(settings):
    settings.EMAIL_LOGO_URL = "https://cdn.example.com/vblp-logo.png"
    rendered = render_personalized_email(
        subject_template="Update for {{Name}}",
        message_template="Hello {{Name}} <script>alert(1)</script>",
        recipient_name="Rahul",
        unsubscribe_url=None,
        include_unsubscribe=False,
    )

    assert "<script>" not in rendered.body_html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in rendered.body_html
    assert "https://cdn.example.com/vblp-logo.png" in rendered.body_html
    assert rendered.uses_cid_logo is False


def test_render_uses_https_app_base_url_for_brevo_on_vercel(settings):
    settings.EMAIL_PROVIDER = "brevo"
    settings.EMAIL_LOGO_URL = ""
    settings.APP_BASE_URL = "https://vblp-mailer.vercel.app"
    rendered = render_personalized_email(
        subject_template="Welcome",
        message_template="Dear {{Name}},\nHello!",
        recipient_name="Srinivas",
    )

    assert rendered.uses_cid_logo is False
    assert "https://vblp-mailer.vercel.app/static/mailer/img/vblp-logo.png" in rendered.body_html


def test_render_prevents_header_injection_and_handles_regex_escapes_in_name():
    rendered = render_personalized_email(
        subject_template="Hello {{Name}}",
        message_template="Hi {{Name}}, welcome!",
        recipient_name="Srinivas\\1\r\nBcc: evil@attacker.com",
        unsubscribe_url=None,
        include_unsubscribe=False,
    )

    assert "\r" not in rendered.subject
    assert "\n" not in rendered.subject
    assert "Srinivas\\1" in rendered.body_text


def test_validate_template_inputs_rejects_empty():
    with pytest.raises(TemplateValidationError):
        validate_template_inputs("   ", "Valid body")
    with pytest.raises(TemplateValidationError):
        validate_template_inputs("Valid subject", "   ")
