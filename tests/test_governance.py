import pytest

from pem.audit import HashChainAudit, RecordingTracer
from pem.data import generate_world
from pem.erp import Grant, MockPricingSystem, UngrantedWrite
from pem.hitl import ApprovalService, SegregationOfDutiesError, check_sod
from pem.workflow import Services, rollback_case


def test_sod_requester_cannot_self_approve():
    with pytest.raises(SegregationOfDutiesError):
        check_sod("rep-02", "rep-02")
    check_sod("rep-02", "sm-01")


def test_sod_reroutes_to_next_eligible_approver():
    svc = ApprovalService({"sales_manager": ["rep-02", "sm-01"]}, reviewer=lambda r, p, c: (True, "ok"))
    case = next(c for c in (f"case-{i}" for i in range(50)) if svc.pick("sales_manager", c)[0] == "rep-02")
    r = svc.request(case, "sales_manager", "rep-02", {"action": "x"}, {})
    assert r.approved and r.approver == "sm-01" and len(r.sod_blocks) == 1 and r.hours > 4


def test_sod_no_eligible_approver_rejects():
    svc = ApprovalService({"sales_manager": ["rep-02"]}, reviewer=lambda r, p, c: (True, "ok"))
    r = svc.request("c", "sales_manager", "rep-02", {"action": "x"}, {})
    assert not r.approved and r.approver is None


def test_unknown_role_rejected():
    with pytest.raises(ValueError):
        ApprovalService({}).request("c", "ceo", None, {}, {})


def test_audit_detects_edit_delete_reorder():
    a = HashChainAudit()
    for i in range(5):
        a.append("e", correlation_id=str(i), data={"i": i})
    recs = a.records()
    assert HashChainAudit.verify(recs)[0]
    edited = [dict(r) for r in recs]; edited[2]["data"] = {"i": 99}
    assert HashChainAudit.verify(edited)[:2] == (False, 3)
    assert not HashChainAudit.verify(recs[:2] + recs[3:])[0]
    assert not HashChainAudit.verify([recs[1], recs[0]] + recs[2:])[0]


def test_audit_jsonl_mirror(tmp_path):
    a = HashChainAudit(tmp_path / "a.jsonl")
    a.append("e", correlation_id="c")
    assert (tmp_path / "a.jsonl").read_text().count("\n") == 1


def test_tracer_records_spans():
    t = RecordingTracer()
    with t.span("x", case="c"):
        pass
    assert t.spans[0].name == "x" and t.spans[0].duration_ms >= 0


def test_erp_rejects_ungranted_and_mismatched_writes():
    w = generate_world(20, 1)
    erp = MockPricingSystem(w)
    lid = w.lines[0]["Order Item Id"]
    with pytest.raises(UngrantedWrite):
        erp.execute(None, "cpq.reprice_quote", {"line_id": lid, "new_net_unit": 1})
    with pytest.raises(UngrantedWrite):
        erp.execute(Grant("c", "erp.flag_rebill", ()), "cpq.reprice_quote", {"line_id": lid, "new_net_unit": 1})
    assert erp.write_log == []


def test_rollback_restores_state_and_is_policy_checked():
    w = generate_world(20, 1)
    s = Services(w)
    lid = w.lines[0]["Order Item Id"]
    before = dict(s.erp.lines[lid])
    s.erp.execute(Grant("case-1", "cpq.reprice_quote", ("PX-010",)), "cpq.reprice_quote", {"line_id": lid, "new_net_unit": 999.0})
    s.erp.execute(Grant("case-1", "erp.place_pricing_hold", ("PX-011",)), "erp.place_pricing_hold", {"line_id": lid, "reason": "t"})
    with pytest.raises(PermissionError):
        rollback_case(s, "case-1", {"id": "pricing-workflow", "role": "workflow"})
    assert rollback_case(s, "case-1", {"id": "fin-01", "role": "finance"}) == ["erp.place_pricing_hold", "cpq.reprice_quote"]
    assert s.erp.lines[lid] == before
    events = [r["event"] for r in s.audit.records()]
    assert events.count("rollback_requested") == 2 and "rollback_executed" in events and s.audit.verify_ok()
