"""Care-gap measures (Layer E: clinical reasoning).

In production these run as CQL libraries in a CQL engine (HAPI FHIR clinical
reasoning module) via Measure/$evaluate-measure; set CQL_ENGINE_URL and
use evaluate_remote(). Offline, the same logic runs here in Python so the
project is executable without a CQL server. Populations are defined with
SNOMED CT subsumption, exactly as a SNOMED-based value set would be.

These are simplified teaching versions, not certified eCQMs.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

import httpx

from apc.knowledge.drug_lab_codes import RX_INGREDIENTS
from apc.knowledge.factstore import FactStore
from apc.knowledge.snomed_subset import VALUE_SETS
from apc.knowledge.terminology import get_terminology


@dataclass
class MeasureResult:
    measure_id: str
    title: str
    in_denominator: bool
    gap: bool
    reason: str
    evidence: list[str] = field(default_factory=list)  # fact ids
    logic: str = ""


def _has_condition(fs: FactStore, valueset: str) -> list[str]:
    term = get_terminology()
    root = VALUE_SETS[valueset]
    return [f.fact_id for f in fs.all("condition") if f.status == "active" and term.is_a(f.code, root)]


def _age(fs: FactStore) -> int | None:
    demo = fs.all("demographic")
    if not demo or not demo[0].extra.get("birthDate"):
        return None
    by = int(demo[0].extra["birthDate"][:4])
    return 2026 - by


def dm_a1c_poor(fs: FactStore) -> MeasureResult:
    logic = "Denominator: active condition subsumed by SNOMED 73211009 |Diabetes mellitus|. Gap: most recent HbA1c (LOINC 4548-4) > 9.0%."
    dm = _has_condition(fs, "diabetes")
    if not dm:
        return MeasureResult("DM-A1C-POOR", "Diabetes: HbA1c poor control (>9%)", False, False, "No diabetes on problem list", [], logic)
    a1c = fs.latest("lab", "4548-4")
    if a1c is None:
        return MeasureResult("DM-A1C-POOR", "Diabetes: HbA1c poor control (>9%)", True, True, "No HbA1c on record", dm, logic)
    gap = float(a1c.value) > 9.0
    return MeasureResult("DM-A1C-POOR", "Diabetes: HbA1c poor control (>9%)", True, gap,
                         f"Most recent HbA1c {a1c.value}% on {a1c.effective}", dm + [a1c.fact_id], logic)


def htn_bp_control(fs: FactStore) -> MeasureResult:
    logic = "Denominator: active condition subsumed by SNOMED 38341003 |Hypertensive disorder|. Gap: most recent BP >= 140/90."
    htn = _has_condition(fs, "hypertension")
    if not htn:
        return MeasureResult("HTN-BP-CONTROL", "Hypertension: blood pressure control", False, False, "No hypertension on problem list", [], logic)
    sbp, dbp = fs.latest("vital", "8480-6"), fs.latest("vital", "8462-4")
    if not sbp or not dbp:
        return MeasureResult("HTN-BP-CONTROL", "Hypertension: blood pressure control", True, True, "No BP on record", htn, logic)
    gap = float(sbp.value) >= 140 or float(dbp.value) >= 90
    return MeasureResult("HTN-BP-CONTROL", "Hypertension: blood pressure control", True, gap,
                         f"Most recent BP {sbp.value}/{dbp.value} mmHg on {sbp.effective}", htn + [sbp.fact_id, dbp.fact_id], logic)


def dm_statin(fs: FactStore) -> MeasureResult:
    logic = "Denominator: diabetes (SNOMED 73211009 descendants), age 40-75. Gap: no active statin (RxNorm ingredient in statin class)."
    dm = _has_condition(fs, "diabetes")
    age = _age(fs)
    if not dm or age is None or not 40 <= age <= 75:
        return MeasureResult("DM-STATIN", "Diabetes: statin therapy", False, False, "Not in denominator", [], logic)
    statins = [f.fact_id for f in fs.all("medication")
               if f.status == "active" and RX_INGREDIENTS.get(f.code, ("", ""))[1] == "statin"]
    gap = not statins
    return MeasureResult("DM-STATIN", "Diabetes: statin therapy", True, gap,
                         "No active statin on record" if gap else "Active statin on record", dm + statins, logic)


MEASURES = [dm_a1c_poor, htn_bp_control, dm_statin]


def evaluate_all(fs: FactStore) -> list[MeasureResult]:
    return [m(fs) for m in MEASURES]


def evaluate_remote(measure_url: str, patient_id: str, period: tuple[str, str]) -> dict:
    """Run a real CQL measure on a FHIR clinical reasoning server (e.g. HAPI FHIR)."""
    base = os.environ["CQL_ENGINE_URL"].rstrip("/")
    r = httpx.get(f"{base}/Measure/$evaluate-measure",
                  params={"measure": measure_url, "subject": f"Patient/{patient_id}",
                          "periodStart": period[0], "periodEnd": period[1]}, timeout=30)
    r.raise_for_status()
    return r.json()
