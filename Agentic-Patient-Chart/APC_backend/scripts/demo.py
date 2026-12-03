"""Command-line demo: assemble and print a verified chart for one synthetic patient.

    python -m scripts.demo P001
    python -m scripts.demo P002 --ask "What is the INR?"
"""
from __future__ import annotations

import argparse

from apc.agents.supervisor import answer_question, assemble_chart
from apc.knowledge.terminology import get_terminology
from apc.tools.registry import ToolClient


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("patient", nargs="?", default="P001")
    ap.add_argument("--user", default="dr.demo")
    ap.add_argument("--ask")
    a = ap.parse_args()
    tc = ToolClient(a.patient, a.user)
    chart = assemble_chart(tc)
    h = chart["header"]
    print(f"\n=== {h['patient'].get('name')} ({a.patient})  SNOMED: {get_terminology().name}  model: {chart['model']}")
    print("Allergies:      ", "; ".join(x["text"] for x in h["allergies"]) or "none")
    print("High-risk meds: ", "; ".join(x["text"] for x in h["high_risk_medications"]) or "none")
    print("Latest BP:      ", h["latest_bp"]["text"] if h["latest_bp"] else "none")
    print("\n--- Summary (verified, cited)")
    for c in chart["outputs"]["summary"].claims:
        if c.verified:
            print(f"  {c.text}   [{', '.join(c.fact_ids)}]")
    print("\n--- Care gaps")
    for c in chart["outputs"]["care_gap"].claims:
        if c.verified:
            print(f"  {c.text}")
    print("\n--- Proposals (drafts awaiting clinician review)")
    for o in chart["outputs"].values():
        for p in o.proposals:
            if p.kind != "note_draft":
                print(f"  [{p.kind}] {p.title}  -> {p.focus}  ({'verified' if p.verified else p.decision_reason})")
    r = chart["report"]
    print(f"\nVerifier: {r['claims_kept']}/{r['claims_checked']} claims kept, critical omissions: {r['critical_omissions'] or 'none'}")
    if chart["injections"]:
        print(f"Injection attempts flagged and ignored: {chart['injections']}")
    if a.ask:
        out = answer_question(tc, a.ask)
        print(f"\nQ: {a.ask}")
        for c in out.claims:
            print(f"A: {c.text}   [{', '.join(c.fact_ids)}]")
        print(out.data.get("refused") or out.data.get("not_found") or "")


if __name__ == "__main__":
    main()
