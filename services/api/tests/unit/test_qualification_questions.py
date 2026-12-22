"""Plan 1.2 (owner, 2026-11-17): each client's questions with fixed answer choices. No lead
score since 2026-12-22; a timing answer's points only time the check-in (``nurture_delay``)."""
import pytest
from pydantic import ValidationError

from api.qualification.questions import DEFAULT_CONFIG, QualConfig, next_question


def test_the_default_roofing_set() -> None:
    assert [(q.key, q.category) for q in DEFAULT_CONFIG.questions] == [
        ("jobs_per_month", "fit"), ("marketing_spend", "fit"), ("decision_maker", "fit"),
        ("improve", "intent"), ("start", "urgency")]
    assert [c.label for c in DEFAULT_CONFIG.questions[4].choices] == [
        "this month", "in 1 to 3 months", "later"]


def test_next_question_is_the_first_one_still_unanswered() -> None:
    first = next_question(DEFAULT_CONFIG, {})
    assert first is not None and first.key == "jobs_per_month"
    assert first.ask == "Roughly how many roofing jobs do you do a month?"
    nxt = next_question(DEFAULT_CONFIG, {"jobs_per_month": "over 20", "marketing_spend": "x"})
    assert nxt is not None and nxt.key == "decision_maker"
    assert next_question(DEFAULT_CONFIG, {q.key: "x" for q in DEFAULT_CONFIG.questions}) is None


def test_settings_saved_with_the_old_weights_still_load() -> None:
    old = {**DEFAULT_CONFIG.model_dump(),
           "weights": {"fit": 40, "intent": 30, "urgency": 20, "engagement": 10}}
    assert QualConfig.model_validate(old) == DEFAULT_CONFIG


def test_a_config_is_checked_before_it_is_saved() -> None:
    q = {"key": "x", "ask": "Is this real?", "category": "fit",
         "choices": [{"label": "yes", "points": 100}, {"label": "no", "points": 0}]}
    QualConfig.model_validate({"questions": [q]})
    for bad in ([{**q, "choices": [{"label": "yes", "points": 100}]}],  # one choice
                [q, q],  # the same key twice
                [{**q, "category": "budget"}],
                [{**q, "choices": [{"label": "yes", "points": 101},
                                   {"label": "no", "points": 0}]}]):
        with pytest.raises(ValidationError):
            QualConfig.model_validate({"questions": bad})
