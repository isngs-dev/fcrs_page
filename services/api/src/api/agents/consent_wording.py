"""Channel-consent wording shown by the widget (A4 H2), versioned and server-owned.

The widget sends only ``{email, call, version}``; the stored consent text is
looked up here, so what's on record is exactly what that widget build showed
and a client can't inject its own wording. Never edit a published version --
add a new one (the widget mirrors the text in ``apps/widget/src/channelConsent.ts``).
"""
from __future__ import annotations

from typing import Any

from common.errors import ValidationError
from pydantic import BaseModel, Field

CURRENT_VERSION = "2026-12-b"

# 2026-12-15 to 2026-12-24: one box / disclosure for calls and texts.
_WIDGET_CALL_OR_TEXT = (
    "You may call or text me at the number I provided about my enquiry, including with "
    "automated technology and an AI assistant (up to 2 texts per enquiry; msg & data rates "
    "may apply; reply STOP to opt out). Consent is not a condition of purchase; I can say "
    "stop at any time.")
_CHAT_CALL_OR_TEXT = ("And what's the best number to reach you? If you share it, our team may "
                      "call or text you about your enquiry, including with our AI assistant (up "
                      "to 2 texts; msg & data rates may apply; reply STOP to opt out), and you "
                      "can ask us to stop anytime.")

WORDING: dict[str, dict[str, str]] = {
    "2026-10-a": {
        "email": "Email me about my enquiry, including follow-ups. I can unsubscribe at any time.",
        "call": ("You may call me at the number I provided about my enquiry, including with "
                 "automated technology and an AI assistant. Consent is not a condition of "
                 "purchase; I can say stop at any time."),
    },
    # Chat capture (orchestrator/identity_capture.py): the visitor typed their
    # email after Rebecca asked for the best email so the team can follow up.
    # Server-only -- the widget can't submit this version.
    "chat-2026-10-a": {
        "email": ("Typed their email in the chat after the assistant asked for the best email "
                  "so the team could follow up about their enquiry."),
        # The PHONE_ASK disclosure shown until 2026-12-15 (call-only).
        "call": ("And what's the best number to reach you? If you share it, our team may call "
                 "you about your enquiry, including with our AI assistant, and you can ask us "
                 "to stop anytime."),
    },
    # "call or text" (2026-12-15). Kept as the proof of what was shown; it no longer allows
    # texts: carriers want a box of its own for them (compliance.consent_allows).
    "2026-12-a": {
        "email": "Email me about my enquiry, including follow-ups. I can unsubscribe at any time.",
        "call": _WIDGET_CALL_OR_TEXT,
        "sms": _WIDGET_CALL_OR_TEXT,
    },
    "chat-2026-12-a": {
        "email": ("Typed their email in the chat after the assistant asked for the best email "
                  "so the team could follow up about their enquiry."),
        "call": _CHAT_CALL_OR_TEXT,
        "sms": _CHAT_CALL_OR_TEXT,
    },
    # Owner 2026-12-24: calls only again -- texts are asked for on the website form alone.
    "2026-12-b": {
        "email": "Email me about my enquiry, including follow-ups. I can unsubscribe at any time.",
        "call": ("You may call me at the number I provided about my enquiry, including with "
                 "automated technology and an AI assistant. Consent is not a condition of "
                 "purchase; I can say stop at any time."),
    },
    "chat-2026-12-b": {
        "email": ("Typed their email in the chat after the assistant asked for the best email "
                  "so the team could follow up about their enquiry."),
        # Must equal orchestrator.identity_capture.PHONE_ASK (the exact disclosure shown).
        "call": ("And what's the best number to reach you? If you share it, our team may call "
                 "you about your enquiry, including with our AI assistant, and you can ask us "
                 "to stop anytime."),
    },
}
BASIS = {"email": "express_consent", "call": "express_written_consent"}


class ChannelConsentsIn(BaseModel):
    """The widget's per-channel boxes (both unticked by default)."""

    email: bool = False
    call: bool = False
    version: str = Field(min_length=1, max_length=40)


def granted_channels(consents: ChannelConsentsIn | None, *, has_phone: bool) -> list[str]:
    """Validate and return the ticked channels -- raises before anything is stored."""
    if consents is None:
        return []
    if consents.version not in WORDING or consents.version.startswith("chat-"):
        raise ValidationError("Unknown consent wording version.", code="CONSENT_VERSION_UNKNOWN")
    if consents.call and not has_phone:
        raise ValidationError("Call consent needs a phone number.",
                              code="CALL_CONSENT_NEEDS_PHONE")
    return [ch for ch in ("email", "call") if getattr(consents, ch)]


def widget_consent(channel: str, version: str, **evidence: Any) -> dict[str, Any]:
    """A box the visitor ticked in the widget, as explicit consent evidence (the ``consents``
    of ``inbound_lead_created``): the server's wording for the version, never the client's.
    Explicit evidence means "ring now", like a website form (owner, 2026-11-20)."""
    return {**consent_record(channel, version), "source": "widget", "evidence": evidence}


def consent_record(channel: str, version: str) -> dict[str, Any]:
    # A number typed in the chat after the disclosure is express (not written) consent --
    # still enough for AI calls under A1 D5 (express_consent from the widget).
    basis = "express_consent" if version.startswith("chat-") else BASIS[channel]
    return {"channel": channel, "basis": basis, "wording": WORDING[version][channel],
            "wording_version": version}
