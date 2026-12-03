"""FHIR R4 data access (Layer E).

  LocalFHIRStore - reads synthetic bundles from data/fhir/*.json, keeps writes in memory.
  HttpFHIRStore  - talks to a real FHIR server (HAPI FHIR, Medplum) over REST.
Both expose the same small interface used by the tool layer.
"""
from __future__ import annotations

import copy
import itertools
import json
from pathlib import Path
from typing import Protocol

import httpx

from apc.config import settings

PATIENT_REF_FIELDS = ("subject", "patient")


def patient_of(resource: dict) -> str | None:
    if resource.get("resourceType") == "Patient":
        return resource.get("id")
    for f in PATIENT_REF_FIELDS:
        ref = (resource.get(f) or {}).get("reference", "")
        if ref.startswith("Patient/"):
            return ref.split("/", 1)[1]
    for f in ("for", "focus"):
        ref = (resource.get(f) or {}).get("reference", "")
        if ref.startswith("Patient/"):
            return ref.split("/", 1)[1]
    return None


class FHIRStore(Protocol):
    def list_patients(self) -> list[dict]: ...
    def search(self, resource_type: str, patient_id: str) -> list[dict]: ...
    def read(self, resource_type: str, rid: str) -> dict | None: ...
    def create(self, resource: dict) -> dict: ...
    def update(self, resource: dict) -> dict: ...


class LocalFHIRStore:
    def __init__(self, data_dir: Path | None = None):
        self.data_dir = Path(data_dir or settings.data_dir)
        if not self.data_dir.exists() or not any(self.data_dir.glob("*.json")):
            from apc.data.synthetic import write
            write(self.data_dir)
        self._db: dict[tuple[str, str], dict] = {}
        for path in sorted(self.data_dir.glob("*.json")):
            for e in json.loads(path.read_text()).get("entry", []):
                r = e["resource"]
                self._db[(r["resourceType"], r["id"])] = r
        self._seq = itertools.count(1)

    def list_patients(self) -> list[dict]:
        return [copy.deepcopy(r) for (t, _), r in self._db.items() if t == "Patient"]

    def search(self, resource_type: str, patient_id: str) -> list[dict]:
        return [copy.deepcopy(r) for (t, _), r in self._db.items() if t == resource_type and patient_of(r) == patient_id]

    def read(self, resource_type: str, rid: str) -> dict | None:
        r = self._db.get((resource_type, rid))
        return copy.deepcopy(r) if r else None

    def create(self, resource: dict) -> dict:
        r = copy.deepcopy(resource)
        r.setdefault("id", f"apc-{next(self._seq)}")
        r["meta"] = {"versionId": "1"}
        self._db[(r["resourceType"], r["id"])] = r
        return copy.deepcopy(r)

    def update(self, resource: dict) -> dict:
        r = copy.deepcopy(resource)
        old = self._db.get((r["resourceType"], r["id"]), {})
        version = int(old.get("meta", {}).get("versionId", "0")) + 1
        r["meta"] = {"versionId": str(version)}
        self._db[(r["resourceType"], r["id"])] = r
        return copy.deepcopy(r)


class HttpFHIRStore:
    def __init__(self, base_url: str, token: str | None = None, timeout: float = 15.0):
        headers = {"Accept": "application/fhir+json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self.base = base_url.rstrip("/")
        self.http = httpx.Client(timeout=timeout, headers=headers)

    def _bundle(self, url: str, params: dict | None = None) -> list[dict]:
        out: list[dict] = []
        r = self.http.get(url, params=params)
        r.raise_for_status()
        b = r.json()
        while True:
            out += [e["resource"] for e in b.get("entry", []) if "resource" in e]
            nxt = next((l["url"] for l in b.get("link", []) if l["relation"] == "next"), None)
            if not nxt or len(out) >= settings.max_search_results:
                return out[: settings.max_search_results]
            b = self.http.get(nxt).raise_for_status().json()

    def list_patients(self) -> list[dict]:
        return self._bundle(f"{self.base}/Patient", {"_count": 50})

    def search(self, resource_type: str, patient_id: str) -> list[dict]:
        param = "patient" if resource_type != "Patient" else "_id"
        return self._bundle(f"{self.base}/{resource_type}", {param: patient_id, "_count": 100})

    def read(self, resource_type: str, rid: str) -> dict | None:
        r = self.http.get(f"{self.base}/{resource_type}/{rid}")
        return r.json() if r.status_code == 200 else None

    def create(self, resource: dict) -> dict:
        r = self.http.post(f"{self.base}/{resource['resourceType']}", json=resource,
                           headers={"Content-Type": "application/fhir+json", "Prefer": "return=representation"})
        r.raise_for_status()
        return r.json()

    def update(self, resource: dict) -> dict:
        r = self.http.put(f"{self.base}/{resource['resourceType']}/{resource['id']}", json=resource,
                          headers={"Content-Type": "application/fhir+json", "Prefer": "return=representation"})
        r.raise_for_status()
        return r.json()


_store: FHIRStore | None = None


def get_store() -> FHIRStore:
    global _store
    if _store is None:
        _store = HttpFHIRStore(settings.fhir_base_url) if settings.fhir_base_url else LocalFHIRStore()
    return _store
