"""CDS Hooks service (Layer A/B): patient-view cards that open APC.

Cards carry counts only, never generated clinical narrative.
Discovery: GET /cds-services     Hook: POST /cds-services/apc-patient-view
"""
from __future__ import annotations

import os

from fastapi import APIRouter
from pydantic import BaseModel

from apc.api.sessions import sessions

router = APIRouter()
APP_URL = os.getenv("APC_APP_URL", "http://localhost:8501")


class HookRequest(BaseModel):
    hook: str
    hookInstance: str
    context: dict


@router.get("/cds-services")
def discovery() -> dict:
    return {"services": [{"id": "apc-patient-view", "hook": "patient-view", "title": "Agentic Patient Chart",
                          "description": "Counts of items for review; opens APC on the relevant section."}]}


@router.post("/cds-services/apc-patient-view")
def patient_view(req: HookRequest) -> dict:
    pid = req.context.get("patientId")
    user = req.context.get("userId", "cds-hooks")
    s = sessions.launch(pid, user)
    chart = sessions.chart(s)
    meds = sum(1 for p in s.proposals.values() if p.kind == "med_discrepancy" and p.verified)
    probs = sum(1 for p in s.proposals.values() if p.kind.startswith("problem") and p.verified)
    cards = []
    if meds:
        cards.append({"summary": f"{meds} medication discrepanc{'y' if meds == 1 else 'ies'} to review", "indicator": "info",
                      "source": {"label": "APC (synthetic demo)"},
                      "links": [{"label": "Open APC", "url": f"{APP_URL}/?session={s.session_id}&tab=meds", "type": "absolute"}]})
    if probs:
        cards.append({"summary": f"{probs} problem list update{'s' if probs > 1 else ''} to review", "indicator": "info",
                      "source": {"label": "APC (synthetic demo)"},
                      "links": [{"label": "Open APC", "url": f"{APP_URL}/?session={s.session_id}&tab=problems", "type": "absolute"}]})
    return {"cards": cards[:2]}
