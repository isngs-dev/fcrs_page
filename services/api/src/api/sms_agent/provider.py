"""Telnyx Messaging (``POST /v2/messages``), raw ``httpx`` like the other vendors.

429 / 5xx / network -> ``TransientExecutorError`` (the event retries). A number that replied
STOP (Telnyx ``40300``) -> ``SmsOptedOutError``; any other refusal -> ``SmsDeliveryError``.
"""
from __future__ import annotations

from dataclasses import dataclass

import httpx
from common.errors import ValidationError

from api.agents.executors import TransientExecutorError

TELNYX_MESSAGES_URL = "https://api.telnyx.com/v2/messages"
_OPTED_OUT_CODES = frozenset({"40300"})  # "Blocked due to STOP message"


class SmsDeliveryError(ValidationError):
    code = "SMS_DELIVERY_FAILED"


class SmsOptedOutError(SmsDeliveryError):
    code = "SMS_OPTED_OUT"


@dataclass(frozen=True)
class SentSms:
    provider_message_id: str | None


class TelnyxSms:
    def __init__(self, api_key: str, *, timeout: float = 10.0,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._api_key, self._timeout, self._transport = api_key, timeout, transport

    async def send(self, *, from_e164: str, to_e164: str, text: str) -> SentSms:
        try:
            async with httpx.AsyncClient(timeout=self._timeout,
                                         transport=self._transport) as client:
                response = await client.post(
                    TELNYX_MESSAGES_URL, json={"from": from_e164, "to": to_e164, "text": text},
                    headers={"Authorization": f"Bearer {self._api_key}"})
        except httpx.HTTPError as exc:
            raise TransientExecutorError(f"Telnyx unreachable: {type(exc).__name__}") from exc
        if response.status_code == 429 or response.status_code >= 500:
            raise TransientExecutorError(f"Telnyx HTTP {response.status_code}")
        if response.status_code >= 400:
            codes = {str(e.get("code")) for e in _errors(response)}
            if codes & _OPTED_OUT_CODES:
                raise SmsOptedOutError("This number replied STOP to our texts.")
            raise SmsDeliveryError(f"Telnyx refused the text (HTTP {response.status_code}).",
                                   code=f"TELNYX_SMS_{response.status_code}")
        data = response.json().get("data") or {}
        return SentSms(provider_message_id=data.get("id"))


def _errors(response: httpx.Response) -> list[dict[str, object]]:
    try:
        errors = response.json().get("errors") or []
    except ValueError:
        return []
    return [e for e in errors if isinstance(e, dict)]
