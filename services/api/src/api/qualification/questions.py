"""Each client's qualification questions (plan 1.2, owner 2026-11-17).

Every question has fixed answer choices; the AI only maps a spoken or typed answer onto one
of them. There is no lead score (owner, 2026-12-22). ``points`` matter on a timing question
(category ``urgency``) only: they say how soon to check back (``agents.nurture``).
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

from pydantic import BaseModel, Field, model_validator

Category = Literal["fit", "intent", "urgency"]


class Choice(BaseModel):
    label: str = Field(min_length=1, max_length=60)
    points: int = Field(default=50, ge=0, le=100)


class Question(BaseModel):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")
    ask: str = Field(min_length=5, max_length=200)
    category: Category
    choices: list[Choice] = Field(min_length=2, max_length=6)

    @model_validator(mode="after")
    def _distinct_choices(self) -> Question:
        labels = [c.label.lower() for c in self.choices]
        if len(set(labels)) != len(labels):
            raise ValueError("choice labels must be unique")
        return self


class QualConfig(BaseModel):
    questions: list[Question] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def _distinct_keys(self) -> QualConfig:
        keys = [q.key for q in self.questions]
        if len(set(keys)) != len(keys):
            raise ValueError("question keys must be unique")
        return self


def _q(key: str, ask: str, category: Category, *choices: tuple[str, int]) -> Question:
    return Question(key=key, ask=ask, category=category,
                    choices=[Choice(label=label, points=p) for label, p in choices])


# Owner-approved starting set for roofing clients (2026-11-17); each client can edit it.
DEFAULT_CONFIG = QualConfig(questions=[
    _q("jobs_per_month", "Roughly how many roofing jobs do you do a month?", "fit",
       ("under 5", 30), ("5 to 20", 70), ("over 20", 100)),
    _q("marketing_spend", "What do you spend on marketing a month?", "fit",
       ("under $1k", 30), ("$1k to $5k", 70), ("over $5k", 100)),
    _q("decision_maker", "Do you make the marketing decisions?", "fit",
       ("yes", 100), ("with a partner", 70), ("no", 30)),
    _q("improve", "What would you most like to improve?", "intent",
       ("more leads", 100), ("better-quality leads", 100), ("just exploring", 20)),
    _q("start", "When would you like to get started?", "urgency",
       ("this month", 100), ("in 1 to 3 months", 60), ("later", 20)),
])


def next_question(config: QualConfig, answers: Mapping[str, str]) -> Question | None:
    return next((q for q in config.questions if q.key not in answers), None)
