"""SNOMED CT terminology service.

Two back ends behind one interface:
  * LocalSnomed      - the built-in demo subset (offline, no license file needed)
  * SnowstormSnomed  - a real Snowstorm / Snowstorm Lite server via the FHIR
                       terminology API ($lookup, $subsumes, $translate, ValueSet $expand)

Pick automatically with get_terminology(): Snowstorm if SNOWSTORM_URL is set.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Protocol

import httpx

from apc.config import settings
from apc.knowledge.snomed_subset import CONCEPTS, ICD10_MAP, SNOMED, ICD10CM


class Terminology(Protocol):
    def lookup(self, code: str) -> dict | None: ...
    def is_a(self, code: str, ancestor: str) -> bool: ...
    def map_to_icd10(self, code: str) -> dict | None: ...
    def search(self, text: str, limit: int = 10) -> list[dict]: ...


class LocalSnomed:
    """Offline SNOMED CT subset with transitive is-a reasoning."""

    name = "local-subset"

    def lookup(self, code: str) -> dict | None:
        c = CONCEPTS.get(code)
        if not c:
            return None
        term, tag, parents = c
        return {"system": SNOMED, "code": code, "display": term, "semantic_tag": tag, "parents": parents}

    def ancestors(self, code: str) -> set[str]:
        seen: set[str] = set()
        stack = list(CONCEPTS.get(code, ("", "", []))[2])
        while stack:
            p = stack.pop()
            if p not in seen:
                seen.add(p)
                stack.extend(CONCEPTS.get(p, ("", "", []))[2])
        return seen

    def is_a(self, code: str, ancestor: str) -> bool:
        return code == ancestor or ancestor in self.ancestors(code)

    def map_to_icd10(self, code: str) -> dict | None:
        m = ICD10_MAP.get(code)
        return {"system": ICD10CM, "code": m[0], "display": m[1]} if m else None

    def search(self, text: str, limit: int = 10) -> list[dict]:
        t = text.lower()
        hits = [self.lookup(c) for c, (term, _, _) in CONCEPTS.items() if t in term.lower()]
        return [h for h in hits if h][:limit]


class SnowstormSnomed:
    """Real SNOMED CT via a Snowstorm (or Snowstorm Lite) FHIR terminology endpoint."""

    name = "snowstorm"

    def __init__(self, base_url: str, edition: str = settings.snomed_edition, timeout: float = 10.0):
        self.base = base_url.rstrip("/")
        self.edition = edition
        self.http = httpx.Client(timeout=timeout)

    @lru_cache(maxsize=4096)
    def lookup(self, code: str) -> dict | None:
        r = self.http.get(f"{self.base}/CodeSystem/$lookup", params={"system": SNOMED, "code": code, "version": self.edition})
        if r.status_code != 200:
            return None
        params = {p["name"]: p for p in r.json().get("parameter", [])}
        display = params.get("display", {}).get("valueString", "")
        return {"system": SNOMED, "code": code, "display": display}

    @lru_cache(maxsize=8192)
    def is_a(self, code: str, ancestor: str) -> bool:
        if code == ancestor:
            return True
        r = self.http.get(f"{self.base}/CodeSystem/$subsumes",
                          params={"system": SNOMED, "codeA": ancestor, "codeB": code, "version": self.edition})
        if r.status_code != 200:
            return False
        outcome = next((p.get("valueCode") for p in r.json().get("parameter", []) if p["name"] == "outcome"), "")
        return outcome in ("subsumes", "equivalent")

    @lru_cache(maxsize=4096)
    def map_to_icd10(self, code: str) -> dict | None:
        r = self.http.get(f"{self.base}/ConceptMap/$translate",
                          params={"system": SNOMED, "code": code, "targetsystem": ICD10CM})
        if r.status_code != 200:
            return LocalSnomed().map_to_icd10(code)
        for p in r.json().get("parameter", []):
            if p["name"] == "match":
                for part in p.get("part", []):
                    if part["name"] == "concept":
                        c = part["valueCoding"]
                        return {"system": ICD10CM, "code": c["code"], "display": c.get("display", "")}
        return LocalSnomed().map_to_icd10(code)

    def search(self, text: str, limit: int = 10) -> list[dict]:
        r = self.http.get(f"{self.base}/ValueSet/$expand",
                          params={"url": f"{self.edition}?fhir_vs", "filter": text, "count": limit})
        if r.status_code != 200:
            return []
        items = r.json().get("expansion", {}).get("contains", [])
        return [{"system": SNOMED, "code": i["code"], "display": i.get("display", "")} for i in items]


_term: Terminology | None = None


def get_terminology() -> Terminology:
    global _term
    if _term is None:
        _term = SnowstormSnomed(settings.snowstorm_url) if settings.snowstorm_url else LocalSnomed()
    return _term
