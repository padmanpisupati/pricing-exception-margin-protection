"""Local policy gate: versioned YAML rules, default-deny, DENY > REQUIRE_APPROVAL > ALLOW.

Mirrors the rule format and semantics of the `agcp` PolicyEngine (Package 3) so the same YAML file runs
on either engine (see adapters/agcp_adapter.py and tests/test_agcp_adapter.py for the parity check).
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import yaml

ALLOW, REQUIRE_APPROVAL, DENY = "ALLOW", "REQUIRE_APPROVAL", "DENY"
_PREC = {DENY: 3, REQUIRE_APPROVAL: 2, ALLOW: 1}
_OPS = {
    "eq": lambda a, b: a == b, "ne": lambda a, b: a != b,
    "gt": lambda a, b: a is not None and a > b, "gte": lambda a, b: a is not None and a >= b,
    "lt": lambda a, b: a is not None and a < b, "lte": lambda a, b: a is not None and a <= b,
    "in": lambda a, b: a in b, "not_in": lambda a, b: a not in b,
    "exists": lambda a, b: (a is not None) == bool(b),
}
DEFAULT_POLICY = Path(__file__).resolve().parents[2] / "config" / "pricing_policy.yaml"


class PolicyError(ValueError):
    pass


@dataclass(frozen=True)
class Decision:
    outcome: str
    action: str
    rule_ids: tuple[str, ...]
    reason: str
    policy_version: str
    policy_hash: str
    approval: dict | None = None

    def to_dict(self) -> dict:
        return {"outcome": self.outcome, "action": self.action, "rules": list(self.rule_ids),
                "reason": self.reason, "policy_version": self.policy_version,
                "policy_hash": self.policy_hash[:16], "approval": self.approval}


class PolicyGate(Protocol):
    version: str

    def evaluate(self, ctx: dict) -> Decision: ...


def _get(ctx: dict, dotted: str) -> Any:
    cur: Any = ctx
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return None
        cur = cur[part]
    return cur


def _match(value, cond) -> bool:
    if not isinstance(cond, dict):
        return value == cond
    try:
        return all(_OPS[op](value, arg) for op, arg in cond.items())
    except TypeError:
        return False  # fail closed: rule does not match


@dataclass
class YamlPolicyGate:
    raw: dict
    roles: list[str] = field(init=False)

    def __post_init__(self):
        for k in ("bundle", "version", "actions", "rules"):
            if k not in self.raw:
                raise PolicyError(f"policy bundle missing '{k}'")
        ids = set()
        for r in self.raw["rules"]:
            if r["id"] in ids:
                raise PolicyError(f"duplicate rule id {r['id']}")
            ids.add(r["id"])
            if r.get("effect") not in _PREC:
                raise PolicyError(f"rule {r['id']}: bad effect {r.get('effect')}")
            for key, cond in (r.get("when") or {}).items():
                if key != "action" and isinstance(cond, dict) and set(cond) - set(_OPS):
                    raise PolicyError(f"rule {r['id']}: unknown operator(s) {sorted(set(cond) - set(_OPS))}")
        self.version = str(self.raw["version"])
        self.actions = frozenset(self.raw["actions"])
        self.hash = hashlib.sha256(json.dumps(self.raw, sort_keys=True, separators=(",", ":"),
                                              default=str).encode()).hexdigest()
        self.roles = list((self.raw.get("approval_routing") or {}).get("roles", []))

    @classmethod
    def from_yaml(cls, path: str | Path = DEFAULT_POLICY) -> "YamlPolicyGate":
        return cls(yaml.safe_load(Path(path).read_text()))

    def rank(self, role: str) -> int:
        return self.roles.index(role) if role in self.roles else -1

    def evaluate(self, ctx: dict) -> Decision:
        action = ctx.get("action", "")

        def mk(outcome, rules, reason):
            appr = None
            reqs = [r.get("approval") or {} for r in rules if r["effect"] == REQUIRE_APPROVAL]
            if reqs:
                appr = max(reqs, key=lambda a: self.rank(a.get("role", "")))
            return Decision(outcome, action, tuple(r["id"] for r in rules), reason, self.version, self.hash, appr)

        if action not in self.actions:
            return mk(DENY, [], "default-deny: action not declared in policy bundle")
        matched = []
        for r in self.raw["rules"]:
            ok = True
            for key, cond in (r.get("when") or {}).items():
                if key == "action":
                    specs = cond if isinstance(cond, list) else [cond]
                    ok = any(fnmatch.fnmatchcase(action, s) for s in specs)
                else:
                    ok = _match(_get(ctx, key), cond)
                if not ok:
                    break
            if ok:
                matched.append(r)
        if not matched:
            return mk(DENY, [], "default-deny: no rule matched")
        top = max(_PREC[r["effect"]] for r in matched)
        outcome = next(o for o, p in _PREC.items() if p == top)
        winners = [r for r in matched if r["effect"] == outcome]
        return mk(outcome, winners, "; ".join(r.get("description", r["id"]) for r in winners))
