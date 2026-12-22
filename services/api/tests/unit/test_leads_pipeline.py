"""Unit tests for api.leads.pipeline -- pure stage state machine.

Covers:
- validate_transition: valid forward steps, valid disqualify off-ramps,
  invalid skip/backward/no-op/out-of-terminal transitions.
- status_for_stage: mapping for all 5 stages.
"""
from __future__ import annotations

from datetime import UTC, datetime

import pytest
from common.errors import ValidationError

from api.leads.pipeline import (
    STAGE_ORDER,
    STAGE_SORT_POSITION,
    STATUS_SORT_POSITION,
    TERMINAL_STAGES,
    status_for_stage,
    validate_transition,
)
from api.leads.repository import Lead

_NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)


def _lead(
    *,
    stage: str = "captured",
    email: str = "jane@example.com",
    phone: str | None = "+1555123456",
    name: str = "Jane Doe",
    source: str = "widget",
) -> Lead:
    return Lead(
        lead_id="lead-1",
        visitor_id="visitor-1",
        name=name,
        email=email,
        phone=phone,
        status=status_for_stage(stage),
        stage=stage,
        consent={"granted": True, "purpose": "contact", "text": "OK"},
        assigned_agent_id=None,
        source=source,
        created_at=_NOW,
        updated_at=_NOW,
    )


# ---------------------------------------------------------------------------
# validate_transition
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("current", "target"),
    [
        ("captured", "qualified"),
        ("qualified", "contacted"),
        ("contacted", "converted"),
    ],
)
def test_validate_transition_valid_forward_step(current: str, target: str) -> None:
    """Moving one step forward in STAGE_ORDER is valid (no raise)."""
    validate_transition(current, target)


@pytest.mark.parametrize("current", ["captured", "qualified", "contacted"])
def test_validate_transition_disqualify_from_non_terminal(current: str) -> None:
    """Disqualifying from any non-terminal stage is a valid off-ramp."""
    validate_transition(current, "disqualified")


def test_validate_transition_skip_stage_raises() -> None:
    """Skipping a stage (captured -> converted) is invalid."""
    with pytest.raises(ValidationError) as exc_info:
        validate_transition("captured", "converted")
    assert exc_info.value.code == "INVALID_STAGE_TRANSITION"


def test_validate_transition_backward_raises() -> None:
    """Moving backward (qualified -> captured) is invalid."""
    with pytest.raises(ValidationError) as exc_info:
        validate_transition("qualified", "captured")
    assert exc_info.value.code == "INVALID_STAGE_TRANSITION"


@pytest.mark.parametrize("stage", STAGE_ORDER)
def test_validate_transition_no_op_raises(stage: str) -> None:
    """X -> X (no-op) is invalid for every stage."""
    with pytest.raises(ValidationError) as exc_info:
        validate_transition(stage, stage)
    assert exc_info.value.code == "INVALID_STAGE_TRANSITION"


@pytest.mark.parametrize("target", ["captured", "qualified", "contacted", "converted", "disqualified"])
def test_validate_transition_out_of_converted_raises(target: str) -> None:
    """Any transition out of the terminal 'converted' stage is invalid."""
    with pytest.raises(ValidationError) as exc_info:
        validate_transition("converted", target)
    assert exc_info.value.code == "INVALID_STAGE_TRANSITION"


@pytest.mark.parametrize("target", ["captured", "qualified", "contacted", "converted", "disqualified"])
def test_validate_transition_out_of_disqualified_raises(target: str) -> None:
    """Any transition out of the terminal 'disqualified' stage is invalid."""
    with pytest.raises(ValidationError) as exc_info:
        validate_transition("disqualified", target)
    assert exc_info.value.code == "INVALID_STAGE_TRANSITION"


def test_validate_transition_unknown_stage_raises() -> None:
    """An unrecognized stage name is invalid."""
    with pytest.raises(ValidationError) as exc_info:
        validate_transition("captured", "not-a-real-stage")
    assert exc_info.value.code == "INVALID_STAGE_TRANSITION"


def test_terminal_stages_contents() -> None:
    assert TERMINAL_STAGES == {"converted", "disqualified"}


def test_stage_order_contents() -> None:
    assert STAGE_ORDER == ["captured", "qualified", "contacted", "converted"]


def test_stage_sort_position_covers_the_funnel_and_terminal_off_ramp() -> None:
    """SR-25 D2: sorting follows the canonical pipeline, never a SQL copy."""
    assert STAGE_SORT_POSITION == {
        "captured": 1,
        "qualified": 2,
        "contacted": 3,
        "converted": 4,
        "disqualified": 5,
    }


def test_status_sort_position_covers_every_derived_status() -> None:
    assert STATUS_SORT_POSITION == {"new": 1, "open": 2, "won": 3, "lost": 4}


# ---------------------------------------------------------------------------
# status_for_stage
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("stage", "expected_status"),
    [
        ("captured", "new"),
        ("qualified", "open"),
        ("contacted", "open"),
        ("converted", "won"),
        ("disqualified", "lost"),
    ],
)
def test_status_for_stage_mapping(stage: str, expected_status: str) -> None:
    assert status_for_stage(stage) == expected_status
