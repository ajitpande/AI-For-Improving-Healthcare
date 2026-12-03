"""Verifier (Layer C): claim-by-claim support check and critical-omission check.

A claim survives only if
  1. it cites at least one fact, and every cited fact exists in this patient's Fact Store,
  2. every number in the claim appears in a cited fact (value, date or excerpt),
  3. it shares meaningful words with its cited facts (it is about them),
  4. it passes the output policy (no instructions, links or code), and
  5. the LLM judge agrees, when a model is configured.
Unsupported claims are removed, never shown. Proposals get the same checks on
their rationale and evidence.
"""
from __future__ import annotations

import re

from apc.agents.base import AgentOutput, Claim, Proposal
from apc.core.guardrails import check_output
from apc.core.llm import LLM
from apc.knowledge.factstore import Fact, FactStore
from apc.knowledge.note_index import tokens

NUM = re.compile(r"(?<![\w.])\d+(?:\.\d+)?")
GENERIC = set("most recent active problem problems note on since mmhg with year old".split())


def _fact_text(f: Fact) -> str:
    parts = [f.display, str(f.value or ""), f.unit or "", f.effective or "", f.excerpt or "", f.code,
             str(f.extra.get("reaction", "")), str(f.extra.get("birthDate", "")), str(f.extra.get("gender", ""))]
    return " ".join(parts)


def _numbers_supported(text: str, facts: list[Fact], allowed: list[str] | None = None) -> tuple[bool, str]:
    corpus = " ".join(_fact_text(f) for f in facts)
    nums_in_facts = set(NUM.findall(corpus)) | set(allowed or [])
    years = {n[:4] for n in re.findall(r"\d{4}-\d{2}-\d{2}", corpus)}
    for n in NUM.findall(text):
        if n in nums_in_facts or n in years:
            continue
        if n.endswith(".0") and n[:-2] in nums_in_facts:
            continue
        try:
            fl = float(n)
            if any(abs(fl - float(x)) < 1e-9 for x in nums_in_facts):
                continue
        except ValueError:
            pass
        if re.fullmatch(r"\d{2,3}", n) and any(f.kind == "demographic" for f in facts):
            continue  # age, derived from birthDate
        return False, f"number {n} not found in cited facts"
    return True, ""


def check_claim(claim: Claim, fs: FactStore, llm: LLM | None = None) -> Claim:
    if not claim.fact_ids:
        claim.verified, claim.reason = False, "no citation"
        return claim
    facts = [fs.get(fid) for fid in claim.fact_ids]
    if any(f is None for f in facts):
        claim.verified, claim.reason = False, "cites a fact that does not exist for this patient"
        return claim
    ok, why = _numbers_supported(claim.text, facts, claim.allowed_numbers)
    if not ok:
        claim.verified, claim.reason = False, why
        return claim
    overlap = (set(tokens(claim.text)) - GENERIC) & set(tokens(" ".join(_fact_text(f) for f in facts)))
    if not overlap:
        claim.verified, claim.reason = False, "claim does not mention its cited facts"
        return claim
    ok, why = check_output(claim.text)
    if not ok:
        claim.verified, claim.reason = False, why
        return claim
    if llm is not None and not llm.judge(claim.text, [f.short() for f in facts]):
        claim.verified, claim.reason = False, "LLM judge: not supported"
        return claim
    claim.verified, claim.reason = True, "supported"
    return claim


def check_proposal(p: Proposal, fs: FactStore, llm: LLM | None = None) -> Proposal:
    if p.kind == "note_draft":
        # every line of a draft is an already-verified claim; check evidence exists and output policy
        ok, why = check_output(p.payload.get("text", ""))
        exists = bool(p.evidence) and all(fs.get(fid) for fid in p.evidence)
        probe = Claim(p.rationale, p.evidence, verified=ok and exists,
                      reason="supported" if ok and exists else (why or "draft has no verified evidence"))
    else:
        probe = check_claim(Claim(p.rationale, p.evidence), fs, llm)
    p.verified = bool(probe.verified)
    if not p.verified:
        p.status, p.decision_reason = "blocked", f"Verifier: {probe.reason}"
    return p


def critical_omissions(header: dict, fs: FactStore) -> list[str]:
    missing = []
    shown_allergies = {a["fact_id"] for a in header.get("allergies", [])}
    for f in fs.all("allergy"):
        if f.status == "active" and f.fact_id not in shown_allergies:
            missing.append(f"allergy {f.display}")
    shown_hr = {m["fact_id"] for m in header.get("high_risk_medications", [])}
    for f in fs.all("medication"):
        if f.status == "active" and f.extra.get("high_risk") and f.fact_id not in shown_hr:
            missing.append(f"high-risk medication {f.display}")
    shown_ab = {a["fact_id"] for a in header.get("abnormal_results", [])}
    for f in fs.all("lab"):
        if f.extra.get("flag") == "critical" and f.fact_id not in shown_ab:
            missing.append(f"critical result {f.display}")
    return missing


def verify(outputs: list[AgentOutput], fs: FactStore, header: dict, llm: LLM | None = None) -> dict:
    total = kept = 0
    dropped = []
    for o in outputs:
        for c in o.claims:
            check_claim(c, fs, llm)
            total += 1
            kept += bool(c.verified)
            if not c.verified:
                dropped.append({"agent": o.agent, "text": c.text, "reason": c.reason})
        for p in o.proposals:
            check_proposal(p, fs, llm)
    omissions = critical_omissions(header, fs)
    return {"claims_checked": total, "claims_kept": kept, "dropped": dropped,
            "critical_omissions": omissions, "passed": not omissions}
