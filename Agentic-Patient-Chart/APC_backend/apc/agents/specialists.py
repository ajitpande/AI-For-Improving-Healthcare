"""Specialist agents (Layer C).

Each agent reads through the ToolClient and returns claims and proposals that
cite fact IDs. None of them can write to the record: proposals are persisted
by the Supervisor only after the Verifier has passed them, so an instruction
hidden in a note can never trigger a write.

Where a rule can do the job (subsumption, ingredient matching, measures), a
rule does it; the LLM is used for wording and synthesis only.
"""
from __future__ import annotations

import re

from apc.agents.base import AgentOutput, Claim, Proposal
from apc.core.guardrails import check_question
from apc.core.llm import LLM, PROMPT_VERSION
from apc.knowledge.drug_lab_codes import DRUG_CLASSES_IMPLYING
from apc.knowledge.factstore import Fact
from apc.knowledge.measures import MEASURES
from apc.knowledge.note_index import tokens
from apc.knowledge.snomed_subset import VALUE_SETS
from apc.tools.registry import ToolClient


def _facts_for_llm(facts: list[Fact], sentences: dict[str, str] | None = None,
                   cites: dict[str, list[str]] | None = None) -> list[dict]:
    return [{"fact_id": f.fact_id, "short": f.short(), "sentence": (sentences or {}).get(f.fact_id),
             "cite": (cites or {}).get(f.fact_id)} for f in facts]


SYNONYMS = {"hba1c": ["a1c", "hemoglobin"], "a1c": ["hemoglobin"], "bp": ["blood", "pressure"],
            "cholesterol": ["ldl"], "lipids": ["ldl", "cholesterol"], "kidney": ["egfr", "creatinine"],
            "meds": ["medication"], "medications": ["medication"], "allergies": ["allergy"], "inr": ["inr", "warfarin"]}


def _out(agent: str, llm: LLM) -> AgentOutput:
    return AgentOutput(agent=agent, model=llm.model, prompt_version=PROMPT_VERSION)


# --------------------------------------------------------------------------- Summary
def summary_agent(tc: ToolClient, llm: LLM) -> AgentOutput:
    fs, out = tc.facts, _out("summary", llm)
    demo = fs.all("demographic")[0].extra if fs.all("demographic") else {}
    conds = [f for f in fs.all("condition") if f.status == "active"]
    sentences: dict[str, str] = {}
    cites: dict[str, list[str]] = {}
    picked: list[Fact] = []
    if conds and demo:
        age = 2026 - int(demo["birthDate"][:4])
        names = ", ".join(f.display.lower() for f in conds)
        first = conds[0]
        sentences[first.fact_id] = f"{age}-year-old {demo.get('gender', '')} with active problems: {names}."
        cites[first.fact_id] = [fs.all("demographic")[0].fact_id] + [c.fact_id for c in conds]
        picked.append(first)
        for c in conds[1:]:
            sentences[c.fact_id] = f"Active problem: {c.display} (since {c.effective[:4]})."
            picked.append(c)
    for code in ("4548-4", "13457-7", "33914-3", "6301-6"):
        f = fs.latest("lab", code)
        if f:
            prev = sorted([x for x in fs.all("lab") if x.code == code and x.effective < f.effective], key=lambda x: x.effective)
            trend = f", up from {prev[-1].value}" if prev and float(prev[-1].value) < float(f.value) else (
                f", down from {prev[-1].value}" if prev and float(prev[-1].value) > float(f.value) else "")
            sentences[f.fact_id] = f"Most recent {f.display}: {f.value} {f.unit} on {f.effective}{trend}."
            cites[f.fact_id] = [f.fact_id] + ([prev[-1].fact_id] if trend else [])
            picked.append(f)
    sbp, dbp = fs.latest("vital", "8480-6"), fs.latest("vital", "8462-4")
    if sbp and dbp:
        sentences[sbp.fact_id] = f"Most recent blood pressure: {sbp.value}/{dbp.value} mmHg on {sbp.effective}."
        cites[sbp.fact_id] = [sbp.fact_id, dbp.fact_id]
        picked.append(sbp)
    for span in tc.call("search_notes", query="stopped started added changed", patient_id=tc.patient_id, k=3):
        f = fs.get(f"F-{span['span_id']}")
        if f and not f.extra.get("injection"):
            sentences[f.fact_id] = f"Note ({f.effective}): \"{span['text']}\""
            picked.append(f)
    claims = llm.generate_claims("Write a pre-visit summary for a clinician.", _facts_for_llm(picked, sentences, cites),
                                 max_claims=10)
    out.claims = [Claim(c["text"], c["fact_ids"]) for c in claims]
    return out


# --------------------------------------------------------------------------- Problem list
RESOLVED = re.compile(r"\b(resolved|no longer|in remission|outgrown)\b", re.IGNORECASE)


def problem_list_agent(tc: ToolClient, llm: LLM) -> AgentOutput:
    fs, out = tc.facts, _out("problem_list", llm)
    active = [f for f in fs.all("condition") if f.status == "active"]
    meds = [f for f in fs.all("medication") if f.status == "active"]
    # 1) Missing problems: a drug class commonly used for a condition, with no condition in that SNOMED value set
    for cls, vs in DRUG_CLASSES_IMPLYING.items():
        evid_meds = [m for m in meds if m.extra.get("class") == cls]
        root = VALUE_SETS[vs]
        has = [c for c in active if tc.call("is_a", code=c.code, ancestor=root)]
        if evid_meds and not has:
            concept = tc.call("lookup_code", code=root)
            evidence = [m.fact_id for m in evid_meds]
            a1c = fs.latest("lab", "4548-4")
            reason = f"Active {', '.join(m.display for m in evid_meds)} with no {concept['display'].lower()} on the problem list"
            if a1c:
                evidence.append(a1c.fact_id)
                reason += f"; most recent HbA1c {a1c.value}% on {a1c.effective}"
            out.proposals.append(Proposal("problem_add", f"Add {concept['display']} (SNOMED {root})", reason + ".", evidence,
                                          payload={"snomed_code": root, "action": "add"}))
    # 2) Problems documented as resolved in notes
    for c in active:
        hits = tc.call("search_notes", query=c.display, patient_id=tc.patient_id, k=5)
        for h in hits:
            span_fact = fs.get(f"F-{h['span_id']}")
            if span_fact and not span_fact.extra.get("injection") and RESOLVED.search(h["text"]) and \
                    set(tokens(c.display)) & set(tokens(h["text"])):
                reason = f"{c.display} is active on the problem list, but a note on {h['date']} says: \"{h['text']}\""
                out.proposals.append(Proposal("problem_resolve", f"Mark {c.display} as resolved", reason,
                                              [c.fact_id, span_fact.fact_id],
                                              payload={"snomed_code": c.code, "action": "resolve",
                                                       "existing_condition_id": c.source_ref.split("/")[1]}))
                break
    return out


# --------------------------------------------------------------------------- Medication reconciliation
STOP_WORDS = re.compile(r"\b(stopped|discontinued|no longer tak|quit|off)\b", re.IGNORECASE)


def med_rec_agent(tc: ToolClient, llm: LLM) -> AgentOutput:
    fs, out = tc.facts, _out("med_rec", llm)
    active = [f for f in fs.all("medication") if f.status == "active"]
    orders = {f.code: f for f in active if f.extra.get("source") == "MedicationRequest"}
    reported = {f.code: f for f in active if f.extra.get("source") == "MedicationStatement"}
    # note says stopped, order still active
    for code, f in orders.items():
        for h in tc.call("search_notes", query=f.display, patient_id=tc.patient_id, k=5):
            span = fs.get(f"F-{h['span_id']}")
            if span and not span.extra.get("injection") and f.display.lower() in h["text"].lower() and STOP_WORDS.search(h["text"]):
                out.proposals.append(Proposal(
                    "med_discrepancy", f"{f.display.capitalize()}: order active, note says stopped",
                    f"Active order for {f.display} {f.value}, but a note on {h['date']} says: \"{h['text']}\"",
                    [f.fact_id, span.fact_id], payload={"key": f.display, "implicated": [f.source_ref.rsplit('/_history', 1)[0]]}))
                break
    # patient reports a drug with no active order
    for code, f in reported.items():
        if code not in orders:
            out.proposals.append(Proposal(
                "med_discrepancy", f"{f.display.capitalize()}: reported by patient, no active order",
                f"Patient-reported {f.display} {f.value} (recorded {f.effective}) has no matching active order.",
                [f.fact_id], payload={"key": f.display, "implicated": [f.source_ref.rsplit('/_history', 1)[0]]}))
    # therapeutic duplicates within a class (RxNorm ingredient level, not names)
    by_class: dict[str, list[Fact]] = {}
    for f in orders.values():
        if f.extra.get("class"):
            by_class.setdefault(f.extra["class"], []).append(f)
    for cls, fs_ in by_class.items():
        if len(fs_) > 1 and cls in ("statin", "ace_inhibitor", "arb", "anticoagulant"):
            names = " and ".join(f"{f.display} {f.value}" for f in fs_)
            out.proposals.append(Proposal(
                "med_discrepancy", f"Two active {cls.replace('_', ' ')}s", f"Active orders for {names}.",
                [f.fact_id for f in fs_], payload={"key": f"{cls}-duplicate",
                                                    "implicated": [f.source_ref.rsplit('/_history', 1)[0] for f in fs_]}))
    return out


# --------------------------------------------------------------------------- Care gaps
def care_gap_agent(tc: ToolClient, llm: LLM) -> AgentOutput:
    out = _out("care_gap", llm)
    gaps = []
    for m in MEASURES:
        r = tc.call("evaluate_measure", measure_id=m(tc.facts).measure_id, patient_id=tc.patient_id)
        if r["in_denominator"] and r["gap"]:
            gaps.append(r)
            thresholds = re.findall(r"\d+(?:\.\d+)?", r["title"] + " " + r["logic"])
            out.claims.append(Claim(f"{r['title']}: open gap. {r['reason']}.", r["evidence"], allowed_numbers=thresholds))
    out.data["gaps"] = gaps
    return out


# --------------------------------------------------------------------------- Chart Q&A
def chart_qa_agent(tc: ToolClient, llm: LLM, question: str) -> AgentOutput:
    fs, out = tc.facts, _out("chart_qa", llm)
    ok, why = check_question(question)
    if not ok:
        out.data["refused"] = why
        return out
    q = set(tokens(question))
    for t in list(q):
        q.update(SYNONYMS.get(t, []))
    structured = [f for f in fs.all() if f.kind not in ("note_span", "demographic")
                  and q & set(tokens(f.display + " " + str(f.value or "")))]
    spans = [fs.get(f"F-{h['span_id']}") for h in tc.call("search_notes", query=question, patient_id=tc.patient_id, k=3)]
    spans = [s for s in spans if s and not s.extra.get("injection")]
    facts = sorted(structured, key=lambda f: f.effective or "", reverse=True)[:5] + spans
    if not facts:
        out.data["not_found"] = f"Not found in the available chart. Searched structured data and notes for: {', '.join(sorted(q))}."
        return out
    sentences = {f.fact_id: (f"Note ({f.effective}): \"{f.excerpt}\"" if f.kind == "note_span" else f"{f.short()}.") for f in facts}
    claims = llm.generate_claims(f"Answer the clinician's question: {question}", _facts_for_llm(facts, sentences), max_claims=6)
    out.claims = [Claim(c["text"], c["fact_ids"]) for c in claims]
    return out


# --------------------------------------------------------------------------- Documentation
def documentation_agent(tc: ToolClient, llm: LLM, summary: AgentOutput, gaps: AgentOutput) -> AgentOutput:
    out = _out("documentation", llm)
    lines = ["INTERVAL HISTORY (DRAFT - REVIEW BEFORE SIGNING)"]
    lines += [f"- {c.text}" for c in summary.claims if c.verified]
    if any(c.verified for c in gaps.claims):
        lines.append("OPEN CARE GAPS")
        lines += [f"- {c.text}" for c in gaps.claims if c.verified]
    lines.append("ASSESSMENT AND PLAN: [clinician to complete]")
    evidence = sorted({fid for c in summary.claims + gaps.claims if c.verified for fid in c.fact_ids})
    out.proposals.append(Proposal("note_draft", "Draft interval history", "Built only from verified summary and care-gap claims.",
                                  evidence, payload={"text": "\n".join(lines), "title": "Interval history (APC draft)"}))
    return out
