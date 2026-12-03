"""Shared agent data types (Layer C)."""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field

_ids = itertools.count(1)


def new_id(prefix: str) -> str:
    return f"{prefix}-{next(_ids)}"


@dataclass
class Claim:
    text: str
    fact_ids: list[str]
    claim_id: str = field(default_factory=lambda: new_id("claim"))
    verified: bool | None = None
    reason: str = ""
    allowed_numbers: list[str] = field(default_factory=list)  # e.g. a measure threshold, cited by logic not data


@dataclass
class Proposal:
    kind: str  # problem_add | problem_resolve | med_discrepancy | note_draft
    title: str
    rationale: str
    evidence: list[str]  # fact ids
    task_id: str | None = None
    focus: str | None = None
    payload: dict = field(default_factory=dict)
    proposal_id: str = field(default_factory=lambda: new_id("prop"))
    status: str = "open"  # open | accepted | edited | rejected | blocked
    verified: bool | None = None
    decided_by: str | None = None
    decided_at: str | None = None
    decision_reason: str | None = None


@dataclass
class AgentOutput:
    agent: str
    claims: list[Claim] = field(default_factory=list)
    proposals: list[Proposal] = field(default_factory=list)
    data: dict = field(default_factory=dict)
    model: str = ""
    prompt_version: str = ""
