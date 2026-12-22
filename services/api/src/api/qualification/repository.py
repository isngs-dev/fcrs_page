"""Qualification storage, tenant-scoped (plan 1.2/1.3). Raw parameterized SQL only."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from common.auth import AuthClaims
from common.db import Database
from common.errors import ValidationError

from api.qualification.questions import DEFAULT_CONFIG, QualConfig


def _reject_global(claims: AuthClaims) -> None:
    if claims.tenant_id is None:
        raise ValidationError("Qualification is tenant-scoped.",
                              code="GLOBAL_CALLER_NOT_PERMITTED")


@dataclass(frozen=True)
class Record:
    answers: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def chosen(self) -> dict[str, str]:
        return {key: str(a["choice"]) for key, a in self.answers.items()}


async def get_config(db: Database, claims: AuthClaims) -> QualConfig:
    _reject_global(claims)
    row = await db.fetchrow("SELECT questions FROM tenant_qualification_configs "
                            "WHERE tenant_id = $1", claims.tenant_id)
    if row is None:
        return DEFAULT_CONFIG
    return QualConfig.model_validate({"questions": _json(row["questions"])})


async def save_config(db: Database, claims: AuthClaims, config: QualConfig) -> None:
    _reject_global(claims)
    await db.execute(
        "INSERT INTO tenant_qualification_configs (tenant_id, weights, questions) "
        "VALUES ($1, '{}'::jsonb, $2::jsonb) ON CONFLICT (tenant_id) DO UPDATE SET "
        "questions = EXCLUDED.questions, updated_at = now()",  # weights: the old score's, unused
        claims.tenant_id, config.model_dump()["questions"])


async def get_record(db: Database, claims: AuthClaims, contact_id: str) -> Record:
    _reject_global(claims)
    row = await db.fetchrow(
        "SELECT answers FROM contact_qualifications "
        "WHERE tenant_id = $1 AND contact_id = $2", claims.tenant_id, contact_id)
    if row is None:
        return Record()
    return Record(answers=dict(_json(row["answers"]) or {}))


async def save_answer(db: Database, claims: AuthClaims, contact_id: str, key: str, *,
                      choice: str, heard: str, channel: str, at: datetime) -> None:
    _reject_global(claims)
    answer = {key: {"choice": choice, "heard": heard[:500], "channel": channel,
                    "at": at.isoformat()}}
    await db.execute(
        "INSERT INTO contact_qualifications (tenant_id, contact_id, answers) "
        "VALUES ($1, $2, $3::jsonb) ON CONFLICT (tenant_id, contact_id) DO UPDATE SET "
        "answers = contact_qualifications.answers || EXCLUDED.answers",
        claims.tenant_id, contact_id, answer)


async def move(db: Database, claims: AuthClaims, source: str, target: str) -> None:
    """Fold ``source``'s answers into ``target`` (target's own answers win) -- plan 1.1."""
    _reject_global(claims)
    await db.execute(
        "INSERT INTO contact_qualifications (tenant_id, contact_id, answers) "
        "SELECT tenant_id, $3, answers FROM contact_qualifications "
        "WHERE tenant_id = $1 AND contact_id = $2 "
        "ON CONFLICT (tenant_id, contact_id) DO UPDATE SET "
        "answers = EXCLUDED.answers || contact_qualifications.answers",
        claims.tenant_id, source, target)
    await db.execute("DELETE FROM contact_qualifications WHERE tenant_id = $1 "
                     "AND contact_id = $2", claims.tenant_id, source)


async def delete_for_contact(db: Database, claims: AuthClaims, contact_id: str) -> None:
    _reject_global(claims)
    await db.execute("DELETE FROM contact_qualifications WHERE tenant_id = $1 "
                     "AND contact_id = $2", claims.tenant_id, contact_id)


def _json(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value
