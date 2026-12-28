"""The ``call`` channel executor + its concurrency check (A6). Importing this module
registers both with the A1 dispatcher and gate. The gate has passed when it runs."""
from __future__ import annotations

from common.auth import AuthClaims
from common.db import Database

from api.agents import executors
from api.agents.ai_health import require_ai
from api.agents.outreach_repository import ClaimedTask
from api.call_agent.service import has_capacity, place_call


async def place_call_if_ai_answers(db: Database, claims: AuthClaims, task: ClaimedTask,
                                   run_id: str) -> executors.ExecutorResult:
    """Never ring someone Rebecca can't answer: with the AI down, the call waits."""
    await require_ai(db, claims)
    return await place_call(db, claims, task, run_id)


executors.register("call", place_call_if_ai_answers)
executors.register_capacity("call", has_capacity)
