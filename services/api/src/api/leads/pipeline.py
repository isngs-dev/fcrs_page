"""Lead pipeline -- pure stage state machine.

No I/O. Everything here is a pure function so it can be unit-tested without a
database and reused identically by the admin routes.

Stage state machine (S7.2 decision 1)
--------------------------------------
``STAGE_ORDER`` is the forward funnel. From a non-terminal stage ``S`` the
only legal transitions are:

- to the immediate next stage in ``STAGE_ORDER`` (forward one step), or
- to ``"disqualified"`` (an off-ramp available from any non-terminal stage).

Skipping a stage, moving backward, re-entering ``"captured"``, a no-op
(``X -> X``), or any transition *out of* a terminal stage
(``TERMINAL_STAGES``) is illegal and raises ``ValidationError``
(``INVALID_STAGE_TRANSITION``).

Status derivation (S7.2 decision 2)
------------------------------------
``status`` is never set directly by callers -- it is always derived from
``stage`` via ``status_for_stage``.
"""
from __future__ import annotations

from common.errors import ValidationError

STAGE_ORDER: list[str] = ["captured", "qualified", "contacted", "converted"]
"""The forward funnel, in order."""

TERMINAL_STAGES: set[str] = {"converted", "disqualified"}
"""Stages from which no further transition is permitted."""

_STATUS_BY_STAGE: dict[str, str] = {
    "captured": "new",
    "qualified": "open",
    "contacted": "open",
    "converted": "won",
    "disqualified": "lost",
}

# SR-25 D2: lead-list ordering is derived from the state-machine constants,
# never copied into SQL by hand. ``converted`` is already in STAGE_ORDER, so
# only the terminal off-ramp is appended.
_STAGES_IN_SORT_ORDER = [
    *STAGE_ORDER,
    *sorted(stage for stage in TERMINAL_STAGES if stage not in STAGE_ORDER),
]
STAGE_SORT_POSITION: dict[str, int] = {
    stage: position for position, stage in enumerate(_STAGES_IN_SORT_ORDER, start=1)
}
"""Canonical pipeline position used by lead-list stage sorting (SR-25 D2)."""

STATUS_SORT_POSITION: dict[str, int] = {
    status: position
    for position, status in enumerate(dict.fromkeys(_STATUS_BY_STAGE.values()), start=1)
}
"""Canonical lifecycle position used by lead-list status sorting (SR-25 D2)."""


def validate_transition(current: str, target: str) -> None:
    """Validate a proposed stage transition, raising on illegal moves.

    Raises ``ValidationError`` (code ``INVALID_STAGE_TRANSITION``) unless
    ``target`` is either the immediate next stage after ``current`` in
    ``STAGE_ORDER``, or ``"disqualified"`` from a non-terminal ``current``.
    """
    if current in TERMINAL_STAGES:
        _raise_invalid(current, target)

    if target == "disqualified":
        return

    if current not in STAGE_ORDER or target not in STAGE_ORDER:
        _raise_invalid(current, target)
        return

    current_index = STAGE_ORDER.index(current)
    target_index = STAGE_ORDER.index(target)
    if target_index != current_index + 1:
        _raise_invalid(current, target)


def _raise_invalid(current: str, target: str) -> None:
    raise ValidationError(
        f"Illegal stage transition from {current!r} to {target!r}.",
        code="INVALID_STAGE_TRANSITION",
    )


def status_for_stage(stage: str) -> str:
    """Return the derived ``status`` for a given ``stage``.

    Raises ``ValidationError`` for an unrecognized stage (defensive; callers
    should only ever pass a stage that already passed ``validate_transition``).
    """
    try:
        return _STATUS_BY_STAGE[stage]
    except KeyError:
        raise ValidationError(
            f"Unrecognized stage {stage!r}.",
            code="INVALID_STAGE_TRANSITION",
        ) from None
