"""Agentic Patient Chart - clinician GUI (Layer A), built with Streamlit.

Run the API first, then the GUI:
    uvicorn apc.api.main:app --port 8000
    streamlit run gui/streamlit_app.py

Or run the GUI alone (it embeds the API in-process):
    APC_GUI_MODE=inprocess streamlit run gui/streamlit_app.py

Synthetic data only. Not for clinical use.
"""
from __future__ import annotations

import os
import sys
from datetime import date
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

API_URL = os.getenv("APC_API_URL", "http://localhost:8000")
MODE = os.getenv("APC_GUI_MODE", "auto")  # api | inprocess | auto


# --------------------------------------------------------------------------- API client
class Client:
    """Same calls whether the API runs as a server or in-process."""

    def __init__(self) -> None:
        self.mode = MODE
        if MODE in ("api", "auto"):
            import httpx
            try:
                httpx.get(f"{API_URL}/health", timeout=2).raise_for_status()
                self.http = httpx.Client(base_url=API_URL, timeout=60)
                self.mode = "api"
                return
            except Exception:
                if MODE == "api":
                    raise
        from fastapi.testclient import TestClient
        from apc.api.main import app
        self.http = TestClient(app)
        self.mode = "inprocess"

    def _h(self, user: str) -> dict:
        return {"X-APC-User": user}

    def health(self) -> dict:
        return self.http.get("/health").json()

    def patients(self) -> list[dict]:
        return self.http.get("/patients").json()

    def launch(self, pid: str, user: str) -> dict:
        r = self.http.post("/launch", json={"patient_id": pid, "user": user})
        r.raise_for_status()
        return r.json()

    def chart(self, sid: str, user: str, refresh: bool = False) -> dict:
        r = self.http.get(f"/sessions/{sid}/chart", params={"refresh": refresh}, headers=self._h(user))
        r.raise_for_status()
        return r.json()

    def fact(self, sid: str, user: str, fid: str) -> dict:
        return self.http.get(f"/sessions/{sid}/facts/{fid}", headers=self._h(user)).json()

    def qa(self, sid: str, user: str, q: str) -> dict:
        return self.http.post(f"/sessions/{sid}/qa", json={"question": q}, headers=self._h(user)).json()

    def decide(self, sid: str, user: str, pid: str, decision: str, reason: str | None = None, text: str | None = None) -> dict:
        r = self.http.post(f"/sessions/{sid}/proposals/{pid}/decision", headers=self._h(user),
                           json={"decision": decision, "reason": reason, "edited_text": text})
        return r.json() if r.status_code == 200 else {"error": r.json().get("detail", r.text)}

    def audit(self, sid: str, user: str) -> list[dict]:
        return self.http.get(f"/sessions/{sid}/audit", headers=self._h(user)).json()


@st.cache_resource
def get_client() -> Client:
    return Client()


# --------------------------------------------------------------------------- helpers
def cite(fact_ids: list[str], key: str) -> None:
    """Show the source records behind a claim."""
    with st.popover(f"Sources ({len(fact_ids)})", width='content'):
        for fid in fact_ids:
            f = client.fact(st.session_state.sid, st.session_state.user, fid)
            if "fact_id" not in f:
                st.write(f"{fid}: not found")
                continue
            st.markdown(f"**{f['display']}**" + (f" = {f['value']} {f.get('unit') or ''}" if f.get("value") not in (None, "") else ""))
            st.caption(f"{f['kind']} · {f.get('system') or ''} {f.get('code') or ''} · {f.get('effective') or ''}")
            st.code(f["source_ref"], language=None)
            if f.get("excerpt"):
                st.write(f"> {f['excerpt']}")


def age(birth: str | None) -> str:
    if not birth:
        return ""
    b = date.fromisoformat(birth)
    t = date.today()
    return str(t.year - b.year - ((t.month, t.day) < (b.month, b.day)))


KIND_LABEL = {"problem_add": "Problem list: add", "problem_resolve": "Problem list: resolve",
              "med_discrepancy": "Medication discrepancy", "note_draft": "Note draft"}

# --------------------------------------------------------------------------- page
st.set_page_config(page_title="Agentic Patient Chart", page_icon=None, layout="wide")
client = get_client()
st.session_state.setdefault("sid", None)
st.session_state.setdefault("user", "dr.demo")
st.session_state.setdefault("qa_history", [])

st.warning("Synthetic data only. Research demo, not for clinical use.", icon=None)

with st.sidebar:
    st.header("Launch")
    h = client.health()
    st.caption(f"API mode: {client.mode} · FHIR: {h['fhir']} · SNOMED: {h['terminology']}")
    pts = client.patients()
    labels = {f"{p['name']} ({p['id']})": p["id"] for p in pts}
    choice = st.selectbox("Patient", list(labels))
    user = st.text_input("Clinician user", st.session_state.user)
    if st.button("Open chart", type="primary", width='stretch'):
        s = client.launch(labels[choice], user)
        st.session_state.sid, st.session_state.user = s["session_id"], user
        st.session_state.qa_history = []
        st.rerun()
    if st.session_state.sid and st.button("Re-run agents", width='stretch'):
        client.chart(st.session_state.sid, st.session_state.user, refresh=True)
        st.rerun()
    st.divider()
    st.caption("Every sentence cites the record it came from. Proposals change nothing until you accept them.")

if not st.session_state.sid:
    st.title("Agentic Patient Chart")
    st.write("Choose a synthetic patient in the sidebar and open the chart.")
    st.stop()

sid, user = st.session_state.sid, st.session_state.user
with st.spinner("Agents are assembling and verifying the chart..."):
    chart = client.chart(sid, user)
hdr = chart["header"]
pt = hdr["patient"]

# ---- deterministic header (never generated by the AI)
st.title(f"{pt.get('name', '')}")
st.caption(f"{age(pt.get('birthDate'))} y · {pt.get('gender', '')} · {chart['patient_id']} · data as of {hdr.get('data_as_of')}"
           f" · model {chart['model']} · prompt {chart['prompt_version']}")
c1, c2, c3, c4 = st.columns(4)
with c1:
    st.markdown("**Allergies**")
    if hdr["allergies"]:
        for a in hdr["allergies"]:
            st.error(a["text"], icon=None)
    else:
        st.write("No active allergies recorded")
with c2:
    st.markdown("**High-risk medications**")
    if hdr["high_risk_medications"]:
        for m in hdr["high_risk_medications"]:
            st.warning(m["text"], icon=None)
    else:
        st.write("None")
with c3:
    st.markdown("**Latest blood pressure**")
    st.write(hdr["latest_bp"]["text"] if hdr["latest_bp"] else "Not recorded")
with c4:
    st.markdown("**Abnormal results**")
    for a in hdr["abnormal_results"] or [{"text": "None"}]:
        st.write(a["text"])
with st.expander(f"Active medications ({len(hdr['active_medications'])})"):
    st.dataframe(pd.DataFrame([{"Medication": m["text"], "RxNorm": m["code"], "Source": m["source"],
                                "High risk": m["high_risk"]} for m in hdr["active_medications"]]),
                 hide_index=True, width='stretch')
st.caption("The section above comes straight from the record, without AI.")

open_props = [p for p in chart["proposals"] if p["status"] == "open" and p["verified"]]
tabs = st.tabs(["Summary", f"Proposals ({len(open_props)})", f"Care gaps ({len(chart['care_gaps'])})",
                "Ask the chart", "Note draft", "Verification and audit"])

# ---- Summary
with tabs[0]:
    st.subheader("Pre-visit summary")
    for i, c in enumerate(chart["summary"]):
        a, b = st.columns([6, 1])
        a.write(c["text"])
        with b:
            cite(c["fact_ids"], f"s{i}")

# ---- Proposals
with tabs[1]:
    st.subheader("Proposals for review")
    shown = [p for p in chart["proposals"] if p["kind"] != "note_draft"]
    if not shown:
        st.write("No proposals for this patient.")
    for p in shown:
        with st.container(border=True):
            st.markdown(f"**{KIND_LABEL.get(p['kind'], p['kind'])}: {p['title']}**")
            st.write(p["rationale"])
            cols = st.columns([1, 1, 2, 2])
            with cols[0]:
                cite(p["evidence"], p["proposal_id"])
            if not p["verified"]:
                st.error(f"Blocked by the Verifier: {p.get('decision_reason')}")
            elif p["status"] == "open":
                if cols[1].button("Accept", key=f"acc{p['proposal_id']}", type="primary"):
                    st.toast(str(client.decide(sid, user, p["proposal_id"], "accept").get("status", "error")))
                    st.rerun()
                reason = cols[2].selectbox("Reject reason", ["incorrect", "not relevant", "already addressed"],
                                           key=f"rs{p['proposal_id']}", label_visibility="collapsed")
                if cols[3].button("Reject", key=f"rej{p['proposal_id']}"):
                    client.decide(sid, user, p["proposal_id"], "reject", reason)
                    st.rerun()
            else:
                st.success(f"{p['status'].capitalize()} by {p['decided_by']} at {p['decided_at']}")
            if p.get("focus"):
                st.caption(f"Draft resource: {p['focus']} · review task: Task/{p['task_id']}")

# ---- Care gaps
with tabs[2]:
    st.subheader("Open care gaps")
    if not chart["gap_details"]:
        st.write("No open gaps for the measures checked.")
    for g, c in zip(chart["gap_details"], chart["care_gaps"]):
        with st.container(border=True):
            st.markdown(f"**{g['title']}**")
            st.write(g["reason"])
            st.caption(f"Measure logic: {g['logic']}")
            cite(c["fact_ids"], g["measure_id"])

# ---- Q&A
with tabs[3]:
    st.subheader("Ask about this patient")
    for turn in st.session_state.qa_history:
        with st.chat_message("user"):
            st.write(turn["q"])
        with st.chat_message("assistant"):
            r = turn["r"]
            if r.get("refused"):
                st.write(r["refused"])
            elif r.get("not_found"):
                st.write(r["not_found"])
            for i, c in enumerate(r.get("answer", [])):
                st.write(c["text"])
                cite(c["fact_ids"], f"qa{len(st.session_state.qa_history)}{i}")
    q = st.chat_input("e.g. What is the latest HbA1c?")
    if q:
        st.session_state.qa_history.append({"q": q, "r": client.qa(sid, user, q)})
        st.rerun()

# ---- Note draft
with tabs[4]:
    st.subheader("Draft note")
    drafts = [p for p in chart["proposals"] if p["kind"] == "note_draft"]
    if not drafts:
        st.write("No draft.")
    for p in drafts:
        if p["status"] == "open" and p["verified"]:
            text = st.text_area("Edit before signing", p.get("text", ""), height=320, key=f"nt{p['proposal_id']}")
            a, b = st.columns(2)
            if a.button("Accept and sign", type="primary", key=f"na{p['proposal_id']}"):
                decision = "edit" if text != p.get("text") else "accept"
                client.decide(sid, user, p["proposal_id"], decision, text=text)
                st.rerun()
            if b.button("Discard draft", key=f"nr{p['proposal_id']}"):
                client.decide(sid, user, p["proposal_id"], "reject", "not needed")
                st.rerun()
        else:
            st.info(f"Draft {p['status']}" + (f" by {p['decided_by']}" if p.get("decided_by") else ""))
            st.text(p.get("text", ""))

# ---- Verification and audit
with tabs[5]:
    v = chart["verification"]
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Claims checked", v["claims_checked"])
    m2.metric("Claims shown", v["claims_kept"])
    m3.metric("Critical omissions", len(v["critical_omissions"]))
    m4.metric("Tool calls", chart["tool_calls"])
    if v["dropped"]:
        st.markdown("**Claims removed by the Verifier**")
        st.dataframe(pd.DataFrame(v["dropped"]), hide_index=True, width='stretch')
    if chart["injection_flags"]:
        st.markdown("**Instruction-like text found in notes (ignored by all agents)**")
        for f in chart["injection_flags"]:
            st.write(f"{f['doc']}: {', '.join(f['matches'])}")
    st.markdown("**Audit trail (hash-chained)**")
    rows = [{"time": r["event"]["recorded"], "action": r["event"]["action"], "who": r["event"]["agent"][0]["who"]["display"],
             "what": r["event"]["entity"][0]["what"]["reference"], "outcome": r["event"]["outcome"],
             "hash": r["hash"][:12]} for r in client.audit(sid, user)]
    st.dataframe(pd.DataFrame(rows[::-1]), hide_index=True, width='stretch')
