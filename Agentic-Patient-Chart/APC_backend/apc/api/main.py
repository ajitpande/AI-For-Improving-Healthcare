"""Chart API (Layer B) - FastAPI.

Run:  uvicorn apc.api.main:app --reload --port 8000
Docs: http://localhost:8000/docs

Auth: in dev mode (APC_AUTH=dev, the default) POST /launch takes a patient and
user directly, standing in for a SMART on FHIR EHR launch. For a real EHR,
put a SMART App Launch (OAuth 2.0 + PKCE) client in front: the patient and
user then come from the launch context, never from the request body.
"""
from __future__ import annotations

from dataclasses import asdict

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from apc import __version__
from apc.agents.supervisor import answer_question
from apc.api.cds_hooks import router as cds_router
from apc.api.sessions import Session, sessions
from apc.core.audit import audit
from apc.core.monitoring import metrics
from apc.data.fhir_store import get_store
from apc.knowledge.terminology import get_terminology

app = FastAPI(title="Agentic Patient Chart API", version=__version__,
              description="Synthetic data only. Not for clinical use.")
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:8501"], allow_methods=["*"], allow_headers=["*"])
app.include_router(cds_router)


class LaunchRequest(BaseModel):
    patient_id: str = Field(examples=["P001"])
    user: str = Field(examples=["dr.demo"])


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=500)


class Decision(BaseModel):
    decision: str = Field(pattern="^(accept|edit|reject)$")
    reason: str | None = None
    edited_text: str | None = None


def session_dep(session_id: str, x_apc_user: str = Header(...)) -> Session:
    try:
        s = sessions.get(session_id)
    except KeyError as e:
        raise HTTPException(404, str(e))
    if x_apc_user != s.user:
        raise HTTPException(403, "Session belongs to another user")
    return s


def _claims(out) -> list[dict]:
    return [{"text": c.text, "fact_ids": c.fact_ids} for c in out.claims if c.verified]


def _proposal(p) -> dict:
    d = asdict(p)
    d.pop("payload", None)
    if p.kind == "note_draft":
        d["text"] = p.payload.get("text")
    return d


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "version": __version__, "terminology": get_terminology().name,
            "fhir": type(get_store()).__name__, "audit_chain_valid": audit.verify_chain()}


@app.get("/patients")
def patients() -> list[dict]:
    out = []
    for p in get_store().list_patients():
        n = p.get("name", [{}])[0]
        out.append({"id": p["id"], "name": " ".join(n.get("given", []) + [n.get("family", "")]),
                    "birthDate": p.get("birthDate"), "gender": p.get("gender")})
    return out


@app.post("/launch")
def launch(req: LaunchRequest) -> dict:
    try:
        s = sessions.launch(req.patient_id, req.user)
    except KeyError as e:
        raise HTTPException(404, str(e))
    return {"session_id": s.session_id, "patient_id": s.patient_id, "user": s.user}


@app.get("/sessions/{session_id}/chart")
def chart(refresh: bool = False, s: Session = Depends(session_dep)) -> dict:
    c = sessions.chart(s, refresh)
    o = c["outputs"]
    return {
        "patient_id": s.patient_id, "model": c["model"], "prompt_version": c["prompt_version"],
        "header": c["header"],
        "summary": _claims(o["summary"]),
        "care_gaps": _claims(o["care_gap"]),
        "gap_details": o["care_gap"].data.get("gaps", []),
        "proposals": [_proposal(p) for p in s.proposals.values()],
        "verification": c["report"],
        "injection_flags": c["injections"],
        "tool_calls": c["tool_calls"],
    }


@app.get("/sessions/{session_id}/facts/{fact_id}")
def fact(fact_id: str, s: Session = Depends(session_dep)) -> dict:
    sessions.chart(s)
    f = s.tc.facts.get(fact_id)
    if not f:
        raise HTTPException(404, "Fact not found for this patient")
    return asdict(f)


@app.post("/sessions/{session_id}/qa")
def qa(q: Question, s: Session = Depends(session_dep)) -> dict:
    sessions.chart(s)
    with metrics.timer("qa"):
        out = answer_question(s.tc, q.question)
    return {"answer": _claims(out), "refused": out.data.get("refused"), "not_found": out.data.get("not_found")}


@app.get("/sessions/{session_id}/proposals")
def proposals(s: Session = Depends(session_dep)) -> list[dict]:
    sessions.chart(s)
    return [_proposal(p) for p in s.proposals.values()]


@app.post("/sessions/{session_id}/proposals/{proposal_id}/decision")
def decide(proposal_id: str, d: Decision, s: Session = Depends(session_dep)) -> dict:
    try:
        p = sessions.decide(s, proposal_id, d.decision, d.reason, d.edited_text)
    except KeyError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(409, str(e))
    return _proposal(p)


@app.get("/sessions/{session_id}/audit")
def audit_trail(s: Session = Depends(session_dep)) -> list[dict]:
    return audit.for_patient(s.patient_id)


@app.get("/metrics", response_class=PlainTextResponse)
def prometheus() -> str:
    return metrics.prometheus()
