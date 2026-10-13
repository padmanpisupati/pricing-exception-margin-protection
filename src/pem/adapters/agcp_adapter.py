"""OPTIONAL adapter to Package 3's governance library `agcp` (agentic-governance-control-plane, 0.1.x).

This package never requires agcp. When it is importable (installed, or its src dir given via AGCP_SRC),
`build_governance("agcp")` returns an agcp-backed policy gate and audit log that satisfy the same local
interfaces (pem.policy.PolicyGate, pem.audit.AuditSink). The SAME YAML bundle runs on both engines;
tests/test_agcp_adapter.py checks decision parity and end-to-end outcome parity.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from ..audit import HashChainAudit
from ..policy import DEFAULT_POLICY, Decision, YamlPolicyGate


def _import_agcp():
    src = os.environ.get("AGCP_SRC")
    if src and src not in sys.path and Path(src).is_dir():
        sys.path.insert(0, src)
    import agcp  # noqa: WPS433
    return agcp


def available() -> bool:
    try:
        a = _import_agcp()
        return all(hasattr(a, n) for n in ("PolicyEngine", "PolicyBundle", "AuditLog"))
    except Exception:
        return False


class AgcpPolicyGate:
    def __init__(self, bundle_path: str | Path = DEFAULT_POLICY):
        agcp = _import_agcp()
        self.bundle = agcp.PolicyBundle.from_yaml(bundle_path)
        self.engine = agcp.PolicyEngine(self.bundle)
        self.version, self.hash = self.bundle.version, self.bundle.hash
        self.roles = list(self.bundle.raw.get("approval_routing", {}).get("roles", []))

    @classmethod
    def from_yaml(cls, path: str | Path = DEFAULT_POLICY) -> "AgcpPolicyGate":
        return cls(path)

    def evaluate(self, ctx: dict) -> Decision:
        d = self.engine.evaluate(ctx)
        reqs = [r.approval or {} for r in d.matched_rules if r.effect.value == "REQUIRE_APPROVAL"]
        rank = lambda a: self.roles.index(a.get("role")) if a.get("role") in self.roles else -1  # noqa: E731
        appr = max(reqs, key=rank) if reqs else None
        return Decision(d.outcome.value, d.action, tuple(d.rule_ids), d.reason, d.policy_version, d.policy_hash, appr)


class AgcpAuditLog:
    """pem AuditSink backed by agcp.AuditLog (hash chain + HMAC-signed checkpoints, DEMO key)."""

    def __init__(self, path: str | Path | None = None, checkpoint_every: int | None = 50):
        agcp = _import_agcp()
        sink = agcp.JsonlSink(path) if path else agcp.InMemorySink()
        self.log = agcp.AuditLog(sink, checkpoint_every=checkpoint_every)

    def append(self, event, *, correlation_id, actor=None, action=None, data=None) -> dict:
        return self.log.append(event, correlation_id=correlation_id, actor=actor, action=action, data=data)

    def records(self) -> list[dict]:
        return self.log.records()

    def verify_ok(self) -> bool:
        return bool(self.log.verify().ok)


def build_governance(prefer: str = "local", audit_path: str | Path | None = None) -> dict:
    """Return {'gate','audit','backend'}; falls back to the local implementation when agcp is absent."""
    if prefer == "agcp" and available():
        return {"gate": AgcpPolicyGate(), "audit": AgcpAuditLog(audit_path), "backend": "agcp"}
    return {"gate": YamlPolicyGate.from_yaml(), "audit": HashChainAudit(audit_path), "backend": "local"}
