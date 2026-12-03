"""Audit and provenance (Layer F).

Every read batch, model call, output and clinician decision becomes a
FHIR-shaped AuditEvent, written to an append-only, hash-chained JSONL file:
each record stores the hash of the previous one, so tampering is detectable.
Accepted proposals also get a FHIR Provenance resource.
"""
from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timezone
from pathlib import Path

from apc.config import settings


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class AuditLog:
    def __init__(self, path: Path | None = None):
        self.path = Path(path or settings.audit_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._last = self._tail_hash()

    def _tail_hash(self) -> str:
        if not self.path.exists():
            return "0" * 64
        last = "0" * 64
        with self.path.open() as f:
            for line in f:
                if line.strip():
                    last = json.loads(line)["hash"]
        return last

    def record(self, action: str, actor: str, patient_id: str | None, entity: str, detail: dict | None = None,
               outcome: str = "success") -> dict:
        event = {
            "resourceType": "AuditEvent",
            "recorded": now(),
            "action": action,  # R read, C create, U update, E execute
            "outcome": outcome,
            "agent": [{"who": {"display": actor}}],
            "entity": [{"what": {"reference": entity}}],
            "patient": f"Patient/{patient_id}" if patient_id else None,
            "detail": detail or {},
        }
        with self._lock:
            body = json.dumps(event, sort_keys=True)
            h = hashlib.sha256((self._last + body).encode()).hexdigest()
            rec = {"prev": self._last, "hash": h, "event": event}
            with self.path.open("a") as f:
                f.write(json.dumps(rec) + "\n")
            self._last = h
        return rec

    def verify_chain(self) -> bool:
        prev = "0" * 64
        if not self.path.exists():
            return True
        with self.path.open() as f:
            for line in f:
                rec = json.loads(line)
                body = json.dumps(rec["event"], sort_keys=True)
                if rec["prev"] != prev or hashlib.sha256((prev + body).encode()).hexdigest() != rec["hash"]:
                    return False
                prev = rec["hash"]
        return True

    def for_patient(self, patient_id: str, limit: int = 200) -> list[dict]:
        if not self.path.exists():
            return []
        out = []
        with self.path.open() as f:
            for line in f:
                rec = json.loads(line)
                if rec["event"].get("patient") == f"Patient/{patient_id}":
                    out.append(rec)
        return out[-limit:]


def provenance(target_ref: str, clinician: str, agent_name: str, model: str, prompt_version: str) -> dict:
    return {
        "resourceType": "Provenance",
        "target": [{"reference": target_ref}],
        "recorded": now(),
        "agent": [
            {"type": {"text": "author"}, "who": {"display": clinician}},
            {"type": {"text": "assembler"}, "who": {"display": f"APC {agent_name} ({model}, prompt {prompt_version})"}},
        ],
        "activity": {"text": "Clinician accepted an AI-generated proposal"},
    }


audit = AuditLog()
