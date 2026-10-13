"""The optional agcp path, tested both ways: present (parity) and absent (clean local fallback)."""
import pytest

from pem.adapters import agcp_adapter
from pem.data import generate_world
from pem.policy import YamlPolicyGate
from pem.workflow import run_workflow

needs_agcp = pytest.mark.skipif(not agcp_adapter.available(), reason="agcp not importable (set AGCP_SRC)")


def test_falls_back_to_local_when_agcp_absent(monkeypatch):
    monkeypatch.setattr(agcp_adapter, "available", lambda: False)
    g = agcp_adapter.build_governance("agcp")
    assert g["backend"] == "local" and isinstance(g["gate"], YamlPolicyGate)
    res, s, _ = run_workflow(generate_world(150, 2), "fallback", gate=g["gate"], audit=g["audit"])
    assert s.audit.verify_ok() and res


@needs_agcp
def test_decision_parity_local_vs_agcp():
    local, remote = YamlPolicyGate.from_yaml(), agcp_adapter.AgcpPolicyGate()
    assert local.hash == remote.hash and local.version == remote.version
    ctxs = []
    res, _, _ = run_workflow(generate_world(600, 42), "fallback")
    for st in res:
        p = st["proposal"]
        ctxs.append({"action": p["action"], "value": p["value"], "confidence": p["confidence"],
                     "actor": {"id": "pricing-workflow", "role": "workflow"}, "resource": p["resource"], "params": p["params"]})
    ctxs += [{"action": "erp.write_price_direct"}, {"action": "governance.rollback", "actor": {"role": "finance"}},
             {"action": "cpq.apply_discount_exception", "value": 1, "confidence": 0.9, "resource": {"requested_discount": 0.5, "required_tier": "finance"}}]
    for c in ctxs:
        a, b = local.evaluate(c), remote.evaluate(c)
        assert (a.outcome, a.rule_ids, a.approval) == (b.outcome, b.rule_ids, b.approval), c


@needs_agcp
def test_end_to_end_parity_and_agcp_audit():
    g = agcp_adapter.build_governance("agcp")
    assert g["backend"] == "agcp"
    a, sa, _ = run_workflow(generate_world(600, 42), "fallback")
    b, sb, _ = run_workflow(generate_world(600, 42), "fallback", gate=g["gate"], audit=g["audit"])
    assert [(x["finding"]["case_id"], x.get("executed_action")) for x in a] == \
           [(x["finding"]["case_id"], x.get("executed_action")) for x in b]
    assert sa.erp.write_log == sb.erp.write_log
    assert sb.audit.verify_ok() and any(r["event"] == "checkpoint" for r in sb.audit.records())


@needs_agcp
def test_agcp_audit_detects_tampering():
    log = agcp_adapter.AgcpAuditLog(checkpoint_every=None)
    for i in range(3):
        log.append("e", correlation_id=str(i), data={"i": i})
    recs = log.records(); recs[1]["data"] = {"i": 42}
    assert not log.log.verify(recs).ok
