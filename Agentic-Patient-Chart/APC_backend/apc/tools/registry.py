"""Tool layer (Layer D): narrow, typed, patient-scoped tools.

Agents never touch the FHIR store or terminology server directly. They call
these tools through a ToolClient bound to ONE session (one patient, one user).
Every call is checked against that patient, capped, timed and audited.
The same functions are exposed to external MCP clients in mcp_server.py.

Servers (grouping matches the architecture):
  fhir-read        search_resources, get_resource
  terminology      lookup_code, is_a, map_code, rxnorm_ingredients
  cql              evaluate_measure
  note-search      search_notes
  proposal-writer  create_condition_proposal, create_med_discrepancy, save_note_draft  (drafts only)
"""
from __future__ import annotations

import time
from dataclasses import asdict
from typing import Any, Callable

from apc.config import settings
from apc.core.audit import audit, now
from apc.core.monitoring import metrics
from apc.data.fhir_store import FHIRStore, get_store, patient_of
from apc.knowledge.drug_lab_codes import RX_INGREDIENTS
from apc.knowledge.factstore import FactStore
from apc.knowledge.measures import MEASURES
from apc.knowledge.note_index import NoteIndex
from apc.knowledge.snomed_subset import SNOMED
from apc.knowledge.terminology import Terminology, get_terminology

READ_TYPES = {"Patient", "Condition", "AllergyIntolerance", "MedicationRequest", "MedicationStatement",
              "MedicationDispense", "Observation", "DiagnosticReport", "Procedure", "Immunization",
              "Encounter", "DocumentReference", "Task", "DetectedIssue"}


class ScopeError(PermissionError):
    pass


class ToolClient:
    def __init__(self, patient_id: str, user: str, *, store: FHIRStore | None = None,
                 terminology: Terminology | None = None, allow_write: bool = False):
        self.patient_id = patient_id
        self.user = user
        self.store = store or get_store()
        self.term = terminology or get_terminology()
        self.allow_write = allow_write
        self.facts: FactStore | None = None
        self.notes: NoteIndex | None = None
        self.calls: list[dict] = []

    # ---- plumbing -------------------------------------------------------
    def _guard(self, patient_id: str) -> None:
        if patient_id != self.patient_id:
            metrics.inc("scope_violations")
            audit.record("E", self.user, self.patient_id, f"Patient/{patient_id}", {"blocked": "cross-patient tool call"}, "failure")
            raise ScopeError(f"Session is bound to Patient/{self.patient_id}; refused access to Patient/{patient_id}")

    def call(self, tool: str, **kwargs: Any) -> Any:
        fn: Callable = getattr(self, f"t_{tool}", None)
        if fn is None:
            raise ValueError(f"Unknown tool {tool}")
        t0 = time.perf_counter()
        result = fn(**kwargs)
        ms = round(1000 * (time.perf_counter() - t0), 1)
        self.calls.append({"tool": tool, "args": {k: v for k, v in kwargs.items() if k != "text"}, "ms": ms, "at": now()})
        metrics.inc(f"tool_{tool}")
        return result

    # ---- fhir-read ------------------------------------------------------
    def t_search_resources(self, resource_type: str, patient_id: str) -> list[dict]:
        self._guard(patient_id)
        if resource_type not in READ_TYPES:
            raise ScopeError(f"{resource_type} is not readable by APC")
        res = self.store.search(resource_type, patient_id)[: settings.max_search_results]
        audit.record("R", self.user, patient_id, f"{resource_type}?patient={patient_id}", {"count": len(res)})
        return res

    def t_get_resource(self, reference: str) -> dict | None:
        rtype, rid = reference.split("/")[:2]
        r = self.store.read(rtype, rid)
        if r is not None:
            self._guard(patient_of(r) or "")
        return r

    # ---- terminology ----------------------------------------------------
    def t_lookup_code(self, code: str) -> dict | None:
        return self.term.lookup(code)

    def t_is_a(self, code: str, ancestor: str) -> bool:
        return self.term.is_a(code, ancestor)

    def t_map_code(self, code: str) -> dict | None:
        return self.term.map_to_icd10(code)

    def t_rxnorm_ingredients(self, rxcui: str) -> dict | None:
        i = RX_INGREDIENTS.get(rxcui)
        return {"rxcui": rxcui, "ingredient": i[0], "class": i[1], "high_risk": i[2]} if i else None

    # ---- cql ------------------------------------------------------------
    def t_evaluate_measure(self, measure_id: str, patient_id: str) -> dict:
        self._guard(patient_id)
        if self.facts is None:
            raise RuntimeError("Fact Store not built yet")
        for m in MEASURES:
            r = m(self.facts)
            if r.measure_id == measure_id:
                return asdict(r)
        raise ValueError(f"Unknown measure {measure_id}")

    # ---- note-search ----------------------------------------------------
    def t_search_notes(self, query: str, patient_id: str, k: int = 5) -> list[dict]:
        self._guard(patient_id)
        if self.notes is None:
            return []
        return [{"span_id": s.span_id, "doc_ref": s.doc_ref, "text": s.text, "start": s.start, "end": s.end,
                 "date": s.date, "score": round(score, 3)} for s, score in self.notes.search(query, k)]

    # ---- proposal-writer (drafts only) ---------------------------------
    def _require_write(self) -> None:
        if not self.allow_write:
            raise ScopeError("This agent has read-only tools; proposal-writer is not available to it")

    def _task(self, focus_ref: str, description: str) -> dict:
        return self.store.create({
            "resourceType": "Task", "status": "requested", "intent": "proposal", "priority": "routine",
            "description": description, "focus": {"reference": focus_ref},
            "for": {"reference": f"Patient/{self.patient_id}"}, "authoredOn": now(),
            "requester": {"display": "APC agent"}, "owner": {"display": self.user},
        })

    def t_create_condition_proposal(self, patient_id: str, snomed_code: str, action: str, rationale: str,
                                    existing_condition_id: str | None = None) -> dict:
        self._guard(patient_id)
        self._require_write()
        concept = self.term.lookup(snomed_code) or {"display": snomed_code}
        if action == "add":
            res = self.store.create({
                "resourceType": "Condition", "subject": {"reference": f"Patient/{patient_id}"},
                "verificationStatus": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-ver-status", "code": "provisional"}]},
                "clinicalStatus": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-clinical", "code": "active"}]},
                "code": {"coding": [{"system": SNOMED, "code": snomed_code, "display": concept["display"]}], "text": concept["display"]},
                "note": [{"text": f"APC proposal: {rationale}"}], "recordedDate": now()})
            ref = f"Condition/{res['id']}"
        else:  # resolve: a draft change recorded on the Task; the Condition itself is untouched until accepted
            ref = f"Condition/{existing_condition_id}"
        task = self._task(ref, f"APC proposes to {action} {concept['display']}: {rationale}")
        audit.record("C", "APC proposal-writer", patient_id, f"Task/{task['id']}", {"action": action, "code": snomed_code})
        return {"task_id": task["id"], "focus": ref}

    def t_create_med_discrepancy(self, patient_id: str, detail: str, implicated: list[str]) -> dict:
        self._guard(patient_id)
        self._require_write()
        issue = self.store.create({
            "resourceType": "DetectedIssue", "status": "preliminary", "patient": {"reference": f"Patient/{patient_id}"},
            "code": {"text": "Medication discrepancy"}, "detail": detail,
            "implicated": [{"reference": r} for r in implicated], "identifiedDateTime": now(),
            "author": {"display": "APC Med Reconciliation agent"}})
        task = self._task(f"DetectedIssue/{issue['id']}", f"Review medication discrepancy: {detail}")
        audit.record("C", "APC proposal-writer", patient_id, f"DetectedIssue/{issue['id']}", {"detail": detail})
        return {"task_id": task["id"], "focus": f"DetectedIssue/{issue['id']}"}

    def t_save_note_draft(self, patient_id: str, text: str, title: str) -> dict:
        import base64
        self._guard(patient_id)
        self._require_write()
        doc = self.store.create({
            "resourceType": "DocumentReference", "status": "current", "docStatus": "preliminary",
            "subject": {"reference": f"Patient/{patient_id}"}, "description": title, "date": now(),
            "type": {"coding": [{"system": "http://loinc.org", "code": "11506-3", "display": "Progress note"}]},
            "content": [{"attachment": {"contentType": "text/plain", "data": base64.b64encode(text.encode()).decode()}}]})
        task = self._task(f"DocumentReference/{doc['id']}", f"Review draft note: {title}")
        audit.record("C", "APC proposal-writer", patient_id, f"DocumentReference/{doc['id']}", {"title": title})
        return {"task_id": task["id"], "focus": f"DocumentReference/{doc['id']}"}

    def read_only(self) -> "ToolClient":
        """A view of this client for agents that read untrusted notes: no write tools."""
        clone = ToolClient(self.patient_id, self.user, store=self.store, terminology=self.term, allow_write=False)
        clone.facts, clone.notes, clone.calls = self.facts, self.notes, self.calls
        return clone
