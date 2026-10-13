"""The governed workflow: detect -> retrieve context -> propose remedy -> policy gate -> HITL (if needed)
-> execute or escalate. Every step is audited and traced. One linear graph, no agent-to-agent hand-offs.

Two interchangeable engines run the SAME node functions:
  * FallbackRunner: a plain Python loop (no dependencies)
  * LangGraphRunner: a LangGraph StateGraph (optional; `pip install langgraph`)
tests/test_engines.py asserts outcome parity between them.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional, TypedDict

from .audit import HashChainAudit, RecordingTracer
from .context import retrieve_context
from .data import World
from .detectors import detect_all
from .erp import Grant, MockPricingSystem
from .hitl import ApprovalService
from .llm import OfflineStub, validate_proposal
from .policy import ALLOW, DENY, REQUIRE_APPROVAL, YamlPolicyGate
from .remedies import _escalate, propose_remedy, remedy_discount

AUTO_HOURS, ESCALATION_HOURS = 0.05, 24.0
WORKFLOW_ACTOR = {"id": "pricing-workflow", "role": "workflow"}


class CaseState(TypedDict, total=False):
    finding: dict
    context: dict
    proposal: dict
    decision: dict
    approval: Optional[dict]
    fallback_used: bool
    outcome: str            # EXECUTED | ESCALATED | APPROVED_EXECUTED | REJECTED_FALLBACK | ...
    executed_action: Optional[str]
    hours: float
    hitl_rounds: int


@dataclass
class Services:
    world: World
    gate: Any = None
    audit: Any = None
    hitl: ApprovalService | None = None
    erp: MockPricingSystem | None = None
    tracer: Any = field(default_factory=RecordingTracer)
    llm: Any = field(default_factory=OfflineStub)

    def __post_init__(self):
        self.gate = self.gate or YamlPolicyGate.from_yaml()
        self.audit = self.audit or HashChainAudit()
        self.hitl = self.hitl or ApprovalService(self.world.approvers)
        self.erp = self.erp or MockPricingSystem(self.world)
        self.world._by_id = {l["Order Item Id"]: l for l in self.world.lines}


class Nodes:
    """Node functions: (state) -> partial state update. Shared by both engines."""

    def __init__(self, s: Services):
        self.s = s

    def _log(self, st, event, **data):
        self.s.audit.append(event, correlation_id=st["finding"]["case_id"], actor=WORKFLOW_ACTOR["id"],
                            action=(st.get("proposal") or {}).get("action"), data=data)

    def retrieve(self, st: CaseState) -> dict:
        with self.s.tracer.span("retrieve_context", case=st["finding"]["case_id"]):
            ctx = retrieve_context(st["finding"], self.s.world)
            self._log(st, "context_retrieved", missing=ctx["missing"], confidence=ctx["confidence"])
            return {"context": ctx, "hours": st.get("hours", 0.0) + AUTO_HOURS}

    def propose(self, st: CaseState) -> dict:
        with self.s.tracer.span("propose_remedy", case=st["finding"]["case_id"]):
            base = propose_remedy(st["finding"], st["context"])
            p = validate_proposal(base, self.s.llm.refine(st["finding"], st["context"], base))
            self._log({**st, "proposal": p}, "remedy_proposed", value=p["value"], rationale=p["rationale"],
                      llm=getattr(self.s.llm, "name", "custom"))
            return {"proposal": p}

    def gate(self, st: CaseState) -> dict:
        p = st["proposal"]
        with self.s.tracer.span("policy_gate", case=st["finding"]["case_id"], action=p["action"]):
            d = self.s.gate.evaluate({"action": p["action"], "value": p["value"], "confidence": p["confidence"],
                                      "actor": WORKFLOW_ACTOR, "resource": p["resource"], "params": p["params"]})
            self._log(st, "policy_decision", **d.to_dict())
            return {"decision": d.to_dict()}

    def hitl(self, st: CaseState) -> dict:
        p, d = st["proposal"], st["decision"]
        role = (d.get("approval") or {}).get("role", "sales_manager")
        with self.s.tracer.span("hitl", case=st["finding"]["case_id"], role=role):
            self._log(st, "approval_requested", role=role, requester=p.get("requester"))
            r = self.s.hitl.request(st["finding"]["case_id"], role, p.get("requester"), p, st["context"])
            for b in r.sod_blocks:
                self._log(st, "sod_blocked", detail=b)
            self._log(st, "approval_decided", approved=r.approved, approver=r.approver, role=role, reason=r.reason)
            return {"approval": {"approved": r.approved, "approver": r.approver, "role": role, "reason": r.reason,
                                 "sod_blocks": len(r.sod_blocks)},
                    "hours": st["hours"] + r.hours, "hitl_rounds": st.get("hitl_rounds", 0) + 1}

    def fallback(self, st: CaseState) -> dict:
        """Approver rejected: discount exceptions fall back to 'cap at authority'; everything else escalates."""
        f = st["finding"]
        if f["kind"] == "discount_exception" and not st.get("fallback_used"):
            p = remedy_discount(f, st["context"], fallback=True)
        else:
            p = _escalate(f, st["context"], f"approver rejected: {st['approval']['reason']}")
        self._log({**st, "proposal": p}, "fallback_proposed", rationale=p["rationale"])
        return {"proposal": p, "fallback_used": True, "approval": {**st["approval"], "superseded": True}}

    def execute(self, st: CaseState) -> dict:
        p, d, a = st["proposal"], st["decision"], st.get("approval")
        with self.s.tracer.span("execute", case=st["finding"]["case_id"], action=p["action"]):
            approver = a["approver"] if a and a.get("approved") and not a.get("superseded") else None
            grant = Grant(st["finding"]["case_id"], p["action"], tuple(d["rules"]), approver)
            res = self.s.erp.execute(grant, p["action"], p["params"])
            self._log(st, "action_executed", result=res, approved_by=approver)
            esc = p["action"] == "case.escalate"
            return {"outcome": "ESCALATED" if esc else "EXECUTED", "executed_action": p["action"],
                    "hours": st["hours"] + (ESCALATION_HOURS if esc else 0.0)}

    def to_escalation(self, st: CaseState) -> dict:
        p = _escalate(st["finding"], st["context"], f"policy denied {st['proposal']['action']}: {st['decision']['reason']}")
        self._log({**st, "proposal": p}, "denied_to_escalation", denied_action=st["proposal"]["action"])
        return {"proposal": p, "fallback_used": True}

    # ---------------------------------------------------------------- routing
    @staticmethod
    def after_gate(st: CaseState) -> str:
        o = st["decision"]["outcome"]
        if o == ALLOW:
            return "execute"
        if o == REQUIRE_APPROVAL:
            return "hitl"
        if st["proposal"]["action"] == "case.escalate":
            return "end"     # cannot even escalate (should not happen with PX-014) -> stays as DENIED in audit
        return "to_escalation"

    @staticmethod
    def after_hitl(st: CaseState) -> str:
        return "execute" if st["approval"]["approved"] else "fallback"


def _start(f: dict) -> CaseState:
    return {"finding": f, "hours": 0.0, "fallback_used": False, "hitl_rounds": 0, "approval": None,
            "executed_action": None, "outcome": "DENIED"}


class FallbackRunner:
    name = "fallback"

    def __init__(self, s: Services):
        self.n = Nodes(s)

    def run_case(self, f: dict) -> CaseState:
        st = _start(f)
        for step in (self.n.retrieve, self.n.propose, self.n.gate):
            st.update(step(st))
        for _ in range(6):   # bounded: gate -> (hitl -> fallback -> gate)* -> execute
            route = Nodes.after_gate(st)
            if route == "end":
                return st
            if route == "to_escalation":
                st.update(self.n.to_escalation(st)); st.update(self.n.gate(st)); continue
            if route == "hitl":
                st.update(self.n.hitl(st))
                if Nodes.after_hitl(st) == "fallback":
                    st.update(self.n.fallback(st)); st.update(self.n.gate(st)); continue
            st.update(self.n.execute(st))
            return st
        raise RuntimeError("workflow did not terminate")


class LangGraphRunner:
    name = "langgraph"

    def __init__(self, s: Services):
        from langgraph.graph import END, StateGraph
        n = self.n = Nodes(s)
        g = StateGraph(CaseState)
        for name, fn in [("retrieve", n.retrieve), ("propose", n.propose), ("gate", n.gate), ("hitl", n.hitl),
                         ("fallback", n.fallback), ("execute", n.execute), ("to_escalation", n.to_escalation)]:
            g.add_node(name, fn)
        g.set_entry_point("retrieve")
        g.add_edge("retrieve", "propose")
        g.add_edge("propose", "gate")
        g.add_conditional_edges("gate", Nodes.after_gate, {"execute": "execute", "hitl": "hitl",
                                                           "to_escalation": "to_escalation", "end": END})
        g.add_conditional_edges("hitl", Nodes.after_hitl, {"execute": "execute", "fallback": "fallback"})
        g.add_edge("fallback", "gate")
        g.add_edge("to_escalation", "gate")
        g.add_edge("execute", END)
        self.app = g.compile()

    def run_case(self, f: dict) -> CaseState:
        return self.app.invoke(_start(f), {"recursion_limit": 25})


def make_runner(services: Services, engine: str = "auto"):
    if engine in ("auto", "langgraph"):
        try:
            return LangGraphRunner(services)
        except ImportError:
            if engine == "langgraph":
                raise
    return FallbackRunner(services)


def run_workflow(world: World, engine: str = "auto", **svc_kw) -> tuple[list[CaseState], Services, str]:
    s = Services(world, **svc_kw)
    runner = make_runner(s, engine)
    with s.tracer.span("detect", lines=len(world.lines)):
        findings = detect_all(world)
    for f in findings:
        s.audit.append("exception_detected", correlation_id=f["case_id"], actor=WORKFLOW_ACTOR["id"],
                       data={k: v for k, v in f.items() if k != "case_id"})
    results = []
    for f in findings:
        st = runner.run_case(f)
        s.audit.append("case_closed", correlation_id=f["case_id"], actor=WORKFLOW_ACTOR["id"],
                       data={"outcome": st["outcome"], "action": st.get("executed_action"), "hours": round(st["hours"], 2)})
        results.append(st)
    return results, s, runner.name


def rollback_case(s: Services, case_id: str, actor: dict) -> list[str]:
    """Compensating rollback. Itself policy-checked (PX-004/PX-015) and audited."""
    d = s.gate.evaluate({"action": "governance.rollback", "value": 0, "confidence": 1.0, "actor": actor,
                         "resource": {"case_id": case_id}, "params": {}})
    s.audit.append("rollback_requested", correlation_id=case_id, actor=actor["id"], action="governance.rollback",
                   data=d.to_dict())
    if d.outcome != ALLOW:
        raise PermissionError(f"rollback denied: {d.reason}")
    undone = s.erp.rollback(Grant(case_id, "governance.rollback", d.rule_ids, actor["id"]), case_id)
    s.audit.append("rollback_executed", correlation_id=case_id, actor=actor["id"], action="governance.rollback",
                   data={"undone": undone})
    return undone
