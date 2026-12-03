"""Patient Fact Store (Layer E).

Normalized facts, each tied to the exact FHIR resource version it came from.
Agents reason over facts, and every claim they make cites fact IDs, so the
Verifier and the clinician can trace any sentence back to the record.

Uses SQLite (in-memory per session) so it runs anywhere; swap the connection
string for Postgres in production.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass, field


@dataclass
class Fact:
    fact_id: str
    patient_id: str
    kind: str  # condition | allergy | medication | lab | vital | note_span | demographic
    system: str
    code: str
    display: str
    value: float | str | None = None
    unit: str | None = None
    effective: str | None = None
    status: str | None = None
    source_ref: str = ""  # e.g. Observation/P001-l1/_history/1
    excerpt: str | None = None
    extra: dict = field(default_factory=dict)

    def short(self) -> str:
        v = f" = {self.value} {self.unit or ''}".rstrip() if self.value not in (None, "") else ""
        d = f" ({self.effective})" if self.effective else ""
        s = f" [{self.status}]" if self.status else ""
        return f"{self.display}{v}{d}{s}"


class FactStore:
    def __init__(self, patient_id: str):
        self.patient_id = patient_id
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.execute(
            "CREATE TABLE facts (fact_id TEXT PRIMARY KEY, patient_id TEXT, kind TEXT, system TEXT, code TEXT, "
            "display TEXT, value TEXT, unit TEXT, effective TEXT, status TEXT, source_ref TEXT, excerpt TEXT, extra TEXT)")
        self._facts: dict[str, Fact] = {}

    def add(self, fact: Fact) -> Fact:
        if fact.patient_id != self.patient_id:
            raise PermissionError("Fact belongs to a different patient than this session")
        self._facts[fact.fact_id] = fact
        self.db.execute("INSERT OR REPLACE INTO facts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            fact.fact_id, fact.patient_id, fact.kind, fact.system, fact.code, fact.display,
            None if fact.value is None else str(fact.value), fact.unit, fact.effective, fact.status,
            fact.source_ref, fact.excerpt, json.dumps(fact.extra)))
        return fact

    def get(self, fact_id: str) -> Fact | None:
        return self._facts.get(fact_id)

    def all(self, kind: str | None = None) -> list[Fact]:
        return [f for f in self._facts.values() if kind is None or f.kind == kind]

    def latest(self, kind: str, code: str) -> Fact | None:
        fs = [f for f in self.all(kind) if f.code == code and f.effective]
        return max(fs, key=lambda f: f.effective) if fs else None

    def query(self, sql: str, params: tuple = ()) -> list[tuple]:
        if not sql.strip().lower().startswith("select"):
            raise PermissionError("Fact Store queries are read-only")
        return self.db.execute(sql, params).fetchall()

    def to_json(self) -> list[dict]:
        return [asdict(f) for f in self._facts.values()]
