"""A4 H2: channel consent is validated before anything is stored, and the stored
wording always comes from the server's registry for the version shown."""
from __future__ import annotations

from datetime import UTC, datetime

import pytest
from common.errors import ValidationError

from api.agents.consent_wording import (
    CURRENT_VERSION,
    WORDING,
    ChannelConsentsIn,
    consent_record,
    granted_channels,
)


def test_no_boxes_means_no_channels() -> None:
    assert granted_channels(None, has_phone=True) == []
    assert granted_channels(ChannelConsentsIn(version=CURRENT_VERSION), has_phone=True) == []


def test_ticked_channels_in_order() -> None:
    boxes = ChannelConsentsIn(email=True, call=True, version=CURRENT_VERSION)
    assert granted_channels(boxes, has_phone=True) == ["email", "call"]


def test_unknown_version_is_rejected() -> None:
    with pytest.raises(ValidationError) as exc:
        granted_channels(ChannelConsentsIn(email=True, version="made-up"), has_phone=True)
    assert exc.value.code == "CONSENT_VERSION_UNKNOWN"


def test_call_consent_needs_a_phone() -> None:
    with pytest.raises(ValidationError) as exc:
        granted_channels(ChannelConsentsIn(call=True, version=CURRENT_VERSION), has_phone=False)
    assert exc.value.code == "CALL_CONSENT_NEEDS_PHONE"


def test_records_use_server_wording_and_bases() -> None:
    call = consent_record("call", CURRENT_VERSION)
    assert call == {"channel": "call", "basis": "express_written_consent",
                    "wording": WORDING[CURRENT_VERSION]["call"], "wording_version": CURRENT_VERSION}
    assert "AI assistant" in call["wording"] and "not a condition of purchase" in call["wording"]
    assert consent_record("email", CURRENT_VERSION)["basis"] == "express_consent"


def test_widget_mirror_matches_server_wording() -> None:
    """The widget displays its own copy; it must be the server's text for the version."""
    from pathlib import Path

    candidates = [p / "apps/widget/src/channelConsent.ts" for p in Path(__file__).resolve().parents]
    source = next((c for c in candidates if c.exists()), None)
    if source is None:
        pytest.skip("widget sources not present in this test environment")
    text = source.read_text(encoding="utf-8").replace('" +\n  "', "")
    assert f'CHANNEL_CONSENT_VERSION = "{CURRENT_VERSION}"' in text
    for channel in ("email", "call"):
        assert WORDING[CURRENT_VERSION][channel] in text


# -- Texts (owner, 2026-12-15): "call or text" wording covers SMS too --------------------------


def test_the_current_wording_asks_for_calls_and_texts() -> None:
    from api.orchestrator.identity_capture import CHAT_EMAIL_CONSENT_VERSION, PHONE_ASK

    for version in (CURRENT_VERSION, CHAT_EMAIL_CONSENT_VERSION):
        wording = WORDING[version]
        assert wording["sms"] == wording["call"]  # one disclosure, both channels
        assert "call or text" in wording["call"]
        assert "rates may apply" in wording["call"] and "STOP" in wording["call"]
    assert WORDING[CHAT_EMAIL_CONSENT_VERSION]["sms"] == PHONE_ASK


def test_call_consent_under_call_or_text_wording_adds_text_consent() -> None:
    from api.agents.consent_wording import with_texts

    call = {**consent_record("call", CURRENT_VERSION), "source": "widget", "evidence": {"x": 1}}
    email = {**consent_record("email", CURRENT_VERSION), "source": "widget", "evidence": {}}
    records = with_texts([email, call])
    assert [r["channel"] for r in records] == ["email", "call", "sms"]
    sms = records[2]
    assert sms["basis"] == call["basis"] and sms["evidence"] == {"x": 1}
    assert sms["wording"] == WORDING[CURRENT_VERSION]["sms"]
    assert sms["wording_version"] == CURRENT_VERSION


def test_older_call_only_wording_never_becomes_text_consent() -> None:
    from api.agents.consent_wording import with_texts

    for version in ("2026-10-a", "chat-2026-10-a"):
        call = {**consent_record("call", version), "source": "widget", "evidence": {}}
        assert [r["channel"] for r in with_texts([call])] == ["call"]
    # A website form's own wording (no registry version) stays as it is.
    form = {"channel": "call", "basis": "express_written_consent", "source": "form",
            "wording": "Call me.", "wording_version": None, "evidence": {}}
    assert with_texts([form]) == [form]


def test_texts_need_the_same_consent_as_calls() -> None:
    from api.agents.compliance import consent_allows
    from api.agents.repository import Consent

    def given(basis: str, source: str) -> Consent:
        return Consent(consent_id="c", contact_id="k", channel="sms", status="granted",
                       basis=basis, source=source, wording=None, wording_version=None,
                       evidence={}, recorded_by=None, recorded_at=datetime.now(UTC))

    assert consent_allows("sms", given("express_written_consent", "form"))
    assert consent_allows("sms", given("express_consent", "widget"))
    assert not consent_allows("sms", given("express_consent", "csv"))
    assert not consent_allows("sms", None)
