"""Record what a lead answered (plan 1.2). The model only picks which configured choice an
answer means (``classify``); nobody is scored (owner, 2026-12-22)."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from common.auth import AuthClaims
from common.db import Database

from api.qualification import repository as repo

Classify = Callable[[str, list[str]], Awaitable[str]]
UNCLEAR = "unclear"


async def record_answer(db: Database, claims: AuthClaims, contact_id: str, key: str, heard: str,
                        *, channel: str, classify: Classify) -> str | None:
    """The choice ``heard`` maps to (saved), or ``None`` when it maps to none."""
    config = await repo.get_config(db, claims)
    question = next((q for q in config.questions if q.key == key), None)
    if question is None:
        return None
    labels = [c.label for c in question.choices]
    picked = await classify(f"Question: {question.ask}\nAnswer: {heard}", [*labels, UNCLEAR])
    if picked not in labels:
        return None
    await repo.save_answer(db, claims, contact_id, key, choice=picked, heard=heard,
                           channel=channel, at=datetime.now(UTC))
    return picked


