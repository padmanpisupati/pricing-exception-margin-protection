import pytest

from pem.policy import ALLOW, DENY, REQUIRE_APPROVAL, PolicyError, YamlPolicyGate

G = YamlPolicyGate.from_yaml()
WF = {"id": "pricing-workflow", "role": "workflow"}


def ev(action, value=0, conf=0.95, resource=None, actor=WF):
    return G.evaluate({"action": action, "value": value, "confidence": conf, "actor": actor,
                       "resource": resource or {}, "params": {}})


def test_default_deny_undeclared_action():
    d = ev("erp.write_price_direct", 1)
    assert d.outcome == DENY and "not declared" in d.reason


def test_default_deny_no_matching_rule():
    d = ev("cpq.apply_discount_exception", 10, resource={"requested_discount": 0.2})  # no required_tier
    assert d.outcome == DENY and "no rule matched" in d.reason


@pytest.mark.parametrize("tier,rule", [("sales_manager", "PX-021"), ("pricing_desk", "PX-022"), ("finance", "PX-023")])
def test_discount_routed_by_tier(tier, rule):
    d = ev("cpq.apply_discount_exception", 100, resource={"required_tier": tier, "requested_discount": 0.3})
    assert d.outcome == REQUIRE_APPROVAL and d.rule_ids == (rule,) and d.approval["role"] == tier


def test_deny_beats_approval_over_ceiling():
    d = ev("cpq.apply_discount_exception", 100, resource={"required_tier": "finance", "requested_discount": 0.45})
    assert d.outcome == DENY and "PX-002" in d.rule_ids


def test_low_confidence_denied():
    assert ev("cpq.reprice_quote", 10, conf=0.3, resource={"new_margin_below_floor": False}).outcome == DENY


def test_reprice_below_floor_denied():
    assert ev("cpq.reprice_quote", 10, resource={"new_margin_below_floor": True}).outcome == DENY


@pytest.mark.parametrize("action,small,large", [("cpq.reprice_quote", 2500, 2500.01), ("erp.flag_rebill", 1000, 1000.5),
                                                ("erp.flag_credit_memo", 500, 501), ("erp.place_pricing_hold", 10000, 10001)])
def test_value_thresholds_exact_boundary(action, small, large):
    res = {"new_margin_below_floor": False}
    assert ev(action, small, resource=res).outcome == ALLOW
    assert ev(action, large, resource=res).outcome == REQUIRE_APPROVAL


def test_price_list_update_always_needs_pricing_desk():
    d = ev("cpq.propose_price_list_update", 1)
    assert d.outcome == REQUIRE_APPROVAL and d.approval["role"] == "pricing_desk"


def test_rollback_role_gate():
    assert ev("governance.rollback", actor=WF).outcome == DENY
    assert ev("governance.rollback", actor={"id": "fin-01", "role": "finance"}).outcome == ALLOW


def test_decision_carries_version_and_hash():
    d = ev("case.escalate")
    assert d.policy_version == "1.0.0" and len(d.policy_hash) == 64


def test_rule_change_changes_hash():
    raw = dict(G.raw, version="1.0.1")
    assert YamlPolicyGate(raw).hash != G.hash


@pytest.mark.parametrize("bad", [
    {"bundle": "x", "version": 1, "actions": []},
    {"bundle": "x", "version": 1, "actions": [], "rules": [{"id": "a", "effect": "MAYBE"}]},
    {"bundle": "x", "version": 1, "actions": [], "rules": [{"id": "a", "effect": "ALLOW", "when": {"value": {"approx": 1}}}]},
    {"bundle": "x", "version": 1, "actions": [], "rules": [{"id": "a", "effect": "ALLOW"}, {"id": "a", "effect": "DENY"}]},
])
def test_malformed_bundles_rejected(bad):
    with pytest.raises(PolicyError):
        YamlPolicyGate(bad)


def test_type_mismatch_fails_closed():
    d = ev("cpq.reprice_quote", "lots", resource={"new_margin_below_floor": False})
    assert d.outcome == DENY
