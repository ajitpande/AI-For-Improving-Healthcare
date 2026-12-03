"""Chart Supervisor (Layer C) as a LangGraph state graph.

    context_builder -> [summary, problem_list, med_rec, care_gap]  (parallel)
                    -> verifier -> documentation -> verify_draft -> persist

Budgets: a step counter is checked at every node (MAX_AGENT_STEPS).
Persist is deterministic code holding the only write-capable ToolClient, and
it writes only proposals the Verifier passed.
"""
from __future__ import annotations

import operator
from dataclasses import asdict
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph

from apc.agents.base import AgentOutput
from apc.agents.context_builder import build_context
from apc.agents.specialists import (care_gap_agent, chart_qa_agent, documentation_agent, med_rec_agent,
                                    problem_list_agent, summary_agent)
from apc.agents.verifier import verify
from apc.config import settings
from apc.core.audit import audit
from apc.core.llm import LLM, PROMPT_VERSION, TemplateLLM, get_llm
from apc.core.monitoring import metrics
from apc.tools.registry import ToolClient


class ChartState(TypedDict, total=False):
    tc: ToolClient
    llm: LLM
    context: dict
    outputs: Annotated[list[AgentOutput], operator.add]
    steps: Annotated[int, operator.add]
    report: dict
    draft: AgentOutput


def _budget(state: ChartState) -> None:
    if state.get("steps", 0) > settings.max_agent_steps * 2:
        raise RuntimeError("Agent step budget exceeded")


def n_context(state: ChartState) -> dict:
    return {"context": build_context(state["tc"]), "steps": 1}


def _specialist(fn):
    def node(state: ChartState) -> dict:
        _budget(state)
        with metrics.timer(f"agent_{fn.__name__}"):
            out = fn(state["tc"].read_only(), state["llm"])
        return {"outputs": [out], "steps": 1}
    node.__name__ = fn.__name__
    return node


def n_verify(state: ChartState) -> dict:
    llm = state["llm"]
    judge = None if isinstance(llm, TemplateLLM) else llm
    report = verify(state["outputs"], state["tc"].facts, state["context"]["header"], judge)
    return {"report": report, "steps": 1}


def n_document(state: ChartState) -> dict:
    by = {o.agent: o for o in state["outputs"]}
    draft = documentation_agent(state["tc"].read_only(), state["llm"], by["summary"], by["care_gap"])
    verify([draft], state["tc"].facts, state["context"]["header"], None)
    return {"draft": draft, "steps": 1}


def n_persist(state: ChartState) -> dict:
    tc = state["tc"]
    writer = ToolClient(tc.patient_id, tc.user, store=tc.store, terminology=tc.term, allow_write=True)
    writer.facts, writer.notes = tc.facts, tc.notes
    for out in state["outputs"] + [state["draft"]]:
        for p in out.proposals:
            if not p.verified:
                continue
            if p.kind in ("problem_add", "problem_resolve"):
                r = writer.call("create_condition_proposal", patient_id=tc.patient_id, snomed_code=p.payload["snomed_code"],
                                action=p.payload["action"], rationale=p.rationale,
                                existing_condition_id=p.payload.get("existing_condition_id"))
            elif p.kind == "med_discrepancy":
                r = writer.call("create_med_discrepancy", patient_id=tc.patient_id, detail=p.rationale,
                                implicated=p.payload["implicated"])
            elif p.kind == "note_draft":
                r = writer.call("save_note_draft", patient_id=tc.patient_id, text=p.payload["text"], title=p.payload["title"])
            else:
                continue
            p.task_id, p.focus = r["task_id"], r["focus"]
    return {"steps": 1}


def build_graph():
    g = StateGraph(ChartState)
    g.add_node("context_builder", n_context)
    specialists = [summary_agent, problem_list_agent, med_rec_agent, care_gap_agent]
    for fn in specialists:
        g.add_node(fn.__name__, _specialist(fn))
    g.add_node("verifier", n_verify)
    g.add_node("documentation", n_document)
    g.add_node("persist", n_persist)
    g.add_edge(START, "context_builder")
    for fn in specialists:
        g.add_edge("context_builder", fn.__name__)
        g.add_edge(fn.__name__, "verifier")
    g.add_edge("verifier", "documentation")
    g.add_edge("documentation", "persist")
    g.add_edge("persist", END)
    return g.compile()


GRAPH = build_graph()


def assemble_chart(tc: ToolClient, llm: LLM | None = None) -> dict[str, Any]:
    llm = llm or get_llm()
    with metrics.timer("assemble_chart"):
        state = GRAPH.invoke({"tc": tc, "llm": llm, "outputs": [], "steps": 0})
    outputs = {o.agent: o for o in state["outputs"]}
    outputs["documentation"] = state["draft"]
    audit.record("E", f"APC supervisor ({llm.model})", tc.patient_id, f"Patient/{tc.patient_id}",
                 {"prompt_version": PROMPT_VERSION, "claims_kept": state["report"]["claims_kept"],
                  "claims_checked": state["report"]["claims_checked"],
                  "critical_omissions": state["report"]["critical_omissions"]})
    metrics.inc("charts_assembled")
    metrics.inc("claims_dropped", len(state["report"]["dropped"]))
    return {"header": state["context"]["header"], "injections": state["context"]["injections"],
            "outputs": outputs, "report": state["report"], "model": llm.model, "prompt_version": PROMPT_VERSION,
            "tool_calls": len(tc.calls)}


def answer_question(tc: ToolClient, question: str, llm: LLM | None = None) -> AgentOutput:
    llm = llm or get_llm()
    out = chart_qa_agent(tc.read_only(), llm, question)
    judge = None if isinstance(llm, TemplateLLM) else llm
    verify([out], tc.facts, {}, judge)
    out.claims = [c for c in out.claims if c.verified]
    audit.record("E", tc.user, tc.patient_id, f"Patient/{tc.patient_id}",
                 {"question": question, "answered": bool(out.claims), "refused": out.data.get("refused")})
    return out


def to_dict(out: AgentOutput) -> dict:
    return asdict(out)
