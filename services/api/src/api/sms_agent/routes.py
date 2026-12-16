"""``POST /public/sms/telnyx``: the Telnyx messaging webhook. A STOP-style reply to a client's
number blocks texts from that client to the sender (CTIA keywords); everything else is
acknowledged and ignored. Signed by Telnyx (Ed25519), like its call webhooks."""
from __future__ import annotations

import json
from typing import Any

from common.logging import get_logger
from fastapi import APIRouter, Request

from api.agents.dispatch import system_claims
from api.agents.repository import add_suppression
from api.audit.repository import record_audit
from api.call_agent.repository import tenant_for_number_system
from api.call_agent.telnyx import (
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    TelnyxSignatureInvalidError,
    verify_signature,
)
from api.config import get_api_settings

_log = get_logger(__name__)

public_router = APIRouter(prefix="/public/sms", tags=["sms-agent"])

STOP_WORDS = frozenset({"stop", "stopall", "unsubscribe", "cancel", "end", "quit", "optout",
                        "opt out", "revoke", "stop texting", "stop texts"})


@public_router.post("/telnyx")
async def telnyx_message(request: Request) -> dict[str, Any]:
    body = await request.body()
    verify_signature(public_key=str(get_api_settings().telnyx_public_key or ""), body=body,
                     signature=request.headers.get(SIGNATURE_HEADER),
                     timestamp=request.headers.get(TIMESTAMP_HEADER))
    try:
        data = json.loads(body).get("data") or {}
    except ValueError as exc:
        raise TelnyxSignatureInvalidError() from exc
    payload = data.get("payload") or {}
    text = " ".join(str(payload.get("text") or "").lower().split()).strip(".! ")
    if data.get("event_type") != "message.received" or text not in STOP_WORDS:
        return {"ok": True}  # delivery receipts and ordinary replies
    sender = (payload.get("from") or {}).get("phone_number")
    to = [str(t["phone_number"]) for t in payload.get("to") or []
          if isinstance(t, dict) and t.get("phone_number")]
    tenant_id = await tenant_for_number_system(request.app.state.db, to[0]) if to else None
    if tenant_id is None or not sender:
        _log.warning("STOP for an unknown number", extra={"event": "sms_stop_unrouted"})
        return {"ok": True}
    db, claims = request.app.state.db, system_claims(tenant_id)
    await add_suppression(db, claims, channel="sms", value=str(sender), reason="stop",
                          source="sms")
    await record_audit(db, claims, action="outreach.sms_opt_out", target_type="phone",
                       target_id=None, metadata={"keyword": text})
    return {"ok": True}
