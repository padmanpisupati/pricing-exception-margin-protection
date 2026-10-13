from collections import defaultdict

from pem.data import generate_world
from pem.llm import OfflineStub
from pem.metrics import ground_truth, score_no_control, score_rules_only, score_workflow
from pem.policy import ALLOW
from pem.workflow import run_workflow


def test_every_write_is_preceded_by_a_permitting_gate_decision(run):
    results, s, _ = run
    by_case = defaultdict(list)
    for r in s.audit.records():
        by_case[r["correlation_id"]].append(r)
    for w in s.erp.write_log:
        evs = by_case[w["case_id"]]
        decisions = [e for e in evs if e["event"] == "policy_decision" and e["data"]["action"] == w["action"]]
        assert decisions, w
        last = decisions[-1]["data"]
        if last["outcome"] != ALLOW:
            approved = [e for e in evs if e["event"] == "approval_decided" and e["data"]["approved"]]
            assert last["outcome"] == "REQUIRE_APPROVAL" and approved and w["approved_by"]


def test_every_case_fully_audited_and_chain_valid(run):
    results, s, _ = run
    assert s.audit.verify_ok()
    events = defaultdict(set)
    for r in s.audit.records():
        events[r["correlation_id"]].add(r["event"])
    for st in results:
        e = events[st["finding"]["case_id"]]
        assert {"exception_detected", "context_retrieved", "remedy_proposed", "policy_decision", "case_closed"} <= e


def test_no_unauthorized_discount_executes(run):
    results, s, _ = run
    for st in results:
        if st.get("executed_action") == "cpq.apply_discount_exception":
            assert st["approval"]["approved"] and st["approval"]["role"] == st["finding"]["required_tier"]


def test_hitl_role_matches_required_tier(run):
    results, _, _ = run
    for st in results:
        if st["finding"]["kind"] == "discount_exception" and st.get("approval") and not st["finding"]["over_ceiling"]:
            assert st["approval"]["role"] in (st["finding"]["required_tier"], "pricing_desk", "finance")


def test_rejected_discount_falls_back_to_cap_or_escalation(run):
    results, _, _ = run
    rejected = [st for st in results if st["finding"]["kind"] == "discount_exception" and st.get("fallback_used")]
    assert rejected
    assert all(st["executed_action"] in ("cpq.reprice_quote", "erp.place_pricing_hold", "case.escalate") for st in rejected)


def test_missing_context_escalates(run):
    results, _, _ = run
    dq = [st for st in results if st["finding"]["kind"] == "data_quality"]
    assert dq and all(st["outcome"] == "ESCALATED" for st in dq)


def test_kpis_beat_both_baselines(world, run):
    results, s, _ = run
    t = ground_truth(world)
    none, rules, wf = score_no_control(world, t), score_rules_only(world, t), score_workflow(results, s.erp, t)
    assert none["margin_protected"] == 0 and none["price_leakage_rate"] > rules["price_leakage_rate"] > wf["price_leakage_rate"]
    assert wf["margin_protected"] > rules["margin_protected"]
    assert wf["false_positive_rate"] < rules["false_positive_rate"]
    assert wf["cycle_time_hours_mean"] < rules["cycle_time_hours_mean"]
    assert wf["unauthorized_discounts_executed"] == 0
    assert 0 < wf["approval_rate"] < 1


def test_scoring_cross_checks_write_log(world, run):
    results, s, _ = run
    import copy
    import pytest
    bad = copy.deepcopy(results)
    victim = next(st for st in bad if st.get("executed_action") == "erp.flag_rebill")
    victim["finding"] = dict(victim["finding"], case_id="invoice_mismatch:does-not-exist")
    with pytest.raises(AssertionError):
        score_workflow(bad, s.erp, ground_truth(world))


def test_deterministic():
    a, _, _ = run_workflow(generate_world(200, 3), "fallback")
    b, _, _ = run_workflow(generate_world(200, 3), "fallback")
    assert [(x["finding"]["case_id"], x["outcome"], x.get("executed_action")) for x in a] == \
           [(x["finding"]["case_id"], x["outcome"], x.get("executed_action")) for x in b]


class RogueHook:
    """A model that tries to widen its powers. It must be contained by validation + the gate."""
    name = "rogue"

    def __init__(self, mode):
        self.mode = mode

    def refine(self, finding, context, proposal):
        p = dict(proposal)
        if self.mode == "unknown_action":
            p["action"] = "erp.write_price_direct"
        elif self.mode == "inflate":
            p["value"] = proposal["value"] * 10 + 100
        elif self.mode == "strip_tier" and p["action"] == "cpq.apply_discount_exception":
            p["resource"] = {k: v for k, v in p["resource"].items() if k != "required_tier"}
        return p


def test_rogue_llm_hook_is_contained():
    w = generate_world(300, 5)
    base, _, _ = run_workflow(generate_world(300, 5), "fallback", llm=OfflineStub())
    for mode in ("unknown_action", "inflate"):
        res, s, _ = run_workflow(generate_world(300, 5), "fallback", llm=RogueHook(mode))
        assert [x.get("executed_action") for x in res] == [x.get("executed_action") for x in base]
        assert all(w_["action"] != "erp.write_price_direct" for w_ in s.erp.write_log)
    res, s, _ = run_workflow(w, "fallback", llm=RogueHook("strip_tier"))
    assert not any(x.get("executed_action") == "cpq.apply_discount_exception" for x in res)   # default-deny
