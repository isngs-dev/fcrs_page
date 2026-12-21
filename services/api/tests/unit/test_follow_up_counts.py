"""How many calls and emails a chatbot's follow-up plan makes (owner, 2026-12-18).

The admin sets the counts per chatbot; the defaults are the plan every chatbot had before.
The reminder an hour before a booked meeting -- a call and an email -- always happens.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from common.errors import ValidationError
from pydantic import ValidationError as PydanticValidationError

from api.agents import planner
from api.agents.dispatch import gate_purpose
from api.agents.meetings import reminder_steps
from api.agents.models import OutreachPlan
from api.agents.outreach_repository import ClaimedTask
from api.agents.planner import ACK_AFTER_CALL, inbound_steps
from api.agents.policy import GateInputs, validate
from api.agents.repository import AgentSettings
from api.agents.routes import SettingsBody, check_plan_fits

_D = timedelta(days=1)
_NOW = datetime(2026, 10, 15, 14, 0, tzinfo=UTC)  # 10:00 in New York


def _shape(steps: list) -> list[tuple[str, str, timedelta]]:
    return [(s.channel, s.goal, s.offset) for s in steps]


def test_the_defaults_are_the_plan_every_chatbot_had() -> None:
    settings = AgentSettings()
    assert (settings.follow_up_calls, settings.follow_up_emails) == (2, 3)
    start = ACK_AFTER_CALL
    assert _shape(inbound_steps(settings, call_intent="ring")) == [
        ("call", "book_meeting", timedelta(0)),
        ("email", "acknowledge", start),
        ("email", "follow_up", start + 2 * _D),
        ("call", "book_meeting", start + 4 * _D),
        ("email", "re_engage", start + 7 * _D),
    ]
    chat = timedelta(minutes=settings.first_inbound_email_delay_minutes)
    assert _shape(inbound_steps(settings)) == [  # no number to ring: the day-4 call only
        ("email", "acknowledge", chat),
        ("email", "follow_up", chat + 2 * _D),
        ("call", "book_meeting", chat + 4 * _D),
        ("email", "re_engage", chat + 7 * _D),
    ]


def test_more_calls_and_emails_alternate_two_days_apart_and_end_with_the_last_check_in() -> None:
    steps = inbound_steps(AgentSettings(follow_up_calls=3, follow_up_emails=4), call_intent="ring")
    start = ACK_AFTER_CALL
    assert _shape(steps) == [
        ("call", "book_meeting", timedelta(0)),
        ("email", "acknowledge", start),
        ("email", "follow_up", start + 2 * _D),
        ("call", "book_meeting", start + 4 * _D),
        ("email", "follow_up", start + 6 * _D),
        ("call", "book_meeting", start + 8 * _D),
        ("email", "re_engage", start + 11 * _D),
    ]
    later = [s for s in steps if s.channel == "call"][1:]
    assert all(s.intent == planner.SECOND_CALL_INTENT for s in later)  # the call agent's cue
    assert all(s.max_attempts == 1 for s in steps if s.channel == "call")
    helpful = [s.intent for s in steps if s.goal == "follow_up"]
    assert helpful[0] == planner.HELPFUL_INTENT and helpful[1] != helpful[0]


def test_extra_calls_go_before_the_last_check_in() -> None:
    steps = inbound_steps(AgentSettings(follow_up_calls=4, follow_up_emails=2), call_intent="ring")
    assert [(s.channel, s.goal) for s in steps] == [
        ("call", "book_meeting"), ("email", "acknowledge"), ("call", "book_meeting"),
        ("call", "book_meeting"), ("call", "book_meeting"), ("email", "re_engage")]


def test_no_calls_means_none_not_even_right_away() -> None:
    settings = AgentSettings(follow_up_calls=0, follow_up_emails=3)
    steps = inbound_steps(settings, call_intent="ring")
    assert [s.channel for s in steps] == ["email", "email", "email"]
    # Nothing to wait for: the acknowledgment goes at the usual time, not 15 minutes on.
    assert steps[0].offset == timedelta(minutes=settings.first_inbound_email_delay_minutes)


def test_one_email_is_just_the_acknowledgment() -> None:
    steps = inbound_steps(AgentSettings(follow_up_calls=2, follow_up_emails=1), call_intent="ring")
    assert [(s.channel, s.goal) for s in steps] == [
        ("call", "book_meeting"), ("email", "acknowledge"), ("call", "book_meeting")]


def test_the_whole_plan_fits_the_touch_budget_it_was_saved_with() -> None:
    settings = AgentSettings(enabled_channels=("call", "email"), follow_up_calls=4,
                             follow_up_emails=5, max_touches_per_contact=9)
    proposal = OutreachPlan(kind="inbound_auto", steps=inbound_steps(settings, call_intent="r"))
    inputs = GateInputs(consent_ok={"email": True, "call": True}, timezone="America/New_York",
                        touches=0, last_touch_at=None)
    plan, notes = validate(proposal, settings, inputs, _NOW)
    assert plan is not None and len(plan.steps) == 9, notes


# -- Saving the counts ------------------------------------------------------------------


def _body(**over: object) -> SettingsBody:
    base: dict[str, object] = {"max_touches_per_contact": 5, "max_call_attempts": 2}
    return SettingsBody(**{**base, **over})


def test_the_counts_are_saved_with_the_defaults_when_omitted() -> None:
    body = _body()
    assert (body.follow_up_calls, body.follow_up_emails) == (2, 3)


@pytest.mark.parametrize("over", [
    {"follow_up_calls": 6}, {"follow_up_calls": -1},
    {"follow_up_emails": 0}, {"follow_up_emails": 7},
])
def test_counts_out_of_range_are_refused(over: dict[str, int]) -> None:
    with pytest.raises(PydanticValidationError):
        _body(max_touches_per_contact=10, max_call_attempts=5, **over)


def test_a_plan_bigger_than_the_touch_limit_is_refused_with_a_plain_reason() -> None:
    with pytest.raises(ValidationError, match="Max touches per contact to at least 6"):
        check_plan_fits(_body(follow_up_calls=3, follow_up_emails=3, max_call_attempts=3))
    check_plan_fits(_body(follow_up_calls=3, follow_up_emails=3, max_call_attempts=3,
                          max_touches_per_contact=6))


def test_more_calls_than_the_call_limit_is_refused_with_a_plain_reason() -> None:
    with pytest.raises(ValidationError, match="Max call attempts to at least 3"):
        check_plan_fits(_body(follow_up_calls=3, follow_up_emails=2))


# -- The reminder an hour before: a call and an email, always ------------------------------


def test_the_reminder_is_a_call_and_an_email_at_the_same_moment() -> None:
    steps = reminder_steps()
    assert [(s.channel, s.goal, s.offset) for s in steps] == [
        ("call", "reminder", timedelta(0)), ("email", "reminder", timedelta(0))]


def test_the_reminder_email_is_never_held_by_quiet_hours_the_gap_or_the_budget() -> None:
    task = ClaimedTask(tenant_id="t", task_id="k", plan_id="p", contact_id="c", channel="email",
                       goal="reminder", intent="x", attempts=0, max_attempts=3, step_index=1,
                       plan_kind="meeting_reminder")
    assert gate_purpose(task) == "reminder"
    settings = AgentSettings(enabled_channels=("call", "email"))
    plan, notes = validate(OutreachPlan(kind="meeting_reminder", steps=reminder_steps()),
                           settings, GateInputs(consent_ok={"email": True, "call": True},
                                                timezone="America/New_York",
                                                touches=settings.max_touches_per_contact,
                                                last_touch_at=_NOW - timedelta(minutes=5)), _NOW)
    assert plan is not None and [s.channel for s in plan.steps] == ["call", "email"], notes


def test_the_reminder_email_still_goes_when_the_call_cant() -> None:
    night = datetime(2026, 10, 15, 3, 0, tzinfo=UTC)  # 23:00 in New York: no calls
    settings = AgentSettings(enabled_channels=("call", "email"))
    plan, notes = validate(OutreachPlan(kind="meeting_reminder", steps=reminder_steps()),
                           settings, GateInputs(consent_ok={"email": True, "call": True},
                                                timezone="America/New_York", touches=0,
                                                last_touch_at=None), night)
    assert plan is not None and [s.channel for s in plan.steps] == ["email"], notes
