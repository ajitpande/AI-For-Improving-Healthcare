"""Session management (Layer B): one session = one patient + one user, with expiry.

Also applies clinician decisions on proposals: accepted items are finalized in
the FHIR store under the clinician's identity, with Provenance and AuditEvent.
"""
from __future__ import annotations

import secrets
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from apc.agents.base import Proposal
from apc.agents.supervisor import assemble_chart
from apc.config import settings
from apc.core.audit import audit, now, provenance
from apc.core.llm import PROMPT_VERSION
from apc.core.monitoring import metrics
from apc.tools.registry import ToolClient


@dataclass
class Session:
    session_id: str
    patient_id: str
    user: str
    created: datetime
    tc: ToolClient
    chart: dict | None = None
    proposals: dict[str, Proposal] = field(default_factory=dict)

    @property
    def expired(self) -> bool:
        return datetime.now(timezone.utc) - self.created > timedelta(hours=settings.session_ttl_hours)


class SessionManager:
    def __init__(self) -> None:
        self._s: dict[str, Session] = {}
        self._lock = threading.Lock()

    def launch(self, patient_id: str, user: str) -> Session:
        tc = ToolClient(patient_id, user)
        if not tc.store.read("Patient", patient_id):
            raise KeyError(f"Patient/{patient_id} not found")
        s = Session(secrets.token_urlsafe(16), patient_id, user, datetime.now(timezone.utc), tc)
        with self._lock:
            self._s[s.session_id] = s
        audit.record("E", user, patient_id, f"Patient/{patient_id}", {"event": "launch", "session": s.session_id})
        return s

    def get(self, session_id: str) -> Session:
        s = self._s.get(session_id)
        if not s or s.expired:
            raise KeyError("Session not found or expired")
        return s

    def chart(self, s: Session, refresh: bool = False) -> dict:
        if s.chart is None or refresh:
            s.chart = assemble_chart(s.tc)
            s.proposals = {p.proposal_id: p for o in s.chart["outputs"].values() for p in o.proposals}
        return s.chart

    def decide(self, s: Session, proposal_id: str, decision: str, reason: str | None = None,
               edited_text: str | None = None) -> Proposal:
        p = s.proposals.get(proposal_id)
        if p is None:
            raise KeyError("Proposal not found")
        if p.status not in ("open",):
            raise ValueError(f"Proposal is already {p.status}")
        store = s.tc.store
        task = store.read("Task", p.task_id) if p.task_id else None
        if decision in ("accept", "edit"):
            ftype, fid = p.focus.split("/")
            res = store.read(ftype, fid)
            if p.kind == "problem_add":
                res["verificationStatus"]["coding"][0]["code"] = "confirmed"
            elif p.kind == "problem_resolve":
                res["clinicalStatus"]["coding"][0]["code"] = "resolved"
                res["abatementDateTime"] = now()
            elif p.kind == "med_discrepancy":
                res["status"] = "final"
            elif p.kind == "note_draft":
                import base64
                text = edited_text or base64.b64decode(res["content"][0]["attachment"]["data"]).decode()
                res["content"][0]["attachment"]["data"] = base64.b64encode(text.encode()).decode()
                res["docStatus"] = "final"
                res["author"] = [{"display": s.user}]
            store.update(res)
            prov = store.create(provenance(p.focus, s.user, p.kind, s.chart["model"] if s.chart else "", PROMPT_VERSION))
            p.status = "edited" if decision == "edit" else "accepted"
            audit.record("U", s.user, s.patient_id, p.focus, {"decision": p.status, "provenance": f"Provenance/{prov['id']}"})
        elif decision == "reject":
            p.status = "rejected"
            audit.record("U", s.user, s.patient_id, p.focus or p.proposal_id, {"decision": "rejected", "reason": reason})
        else:
            raise ValueError("decision must be accept, edit or reject")
        if task:
            task["status"] = "completed" if p.status in ("accepted", "edited") else "rejected"
            store.update(task)
        p.decided_by, p.decided_at, p.decision_reason = s.user, now(), reason
        metrics.inc(f"proposals_{p.status}")
        return p


sessions = SessionManager()
