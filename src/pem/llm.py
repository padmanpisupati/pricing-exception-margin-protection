"""Optional single LLM-with-tools hook. The workflow never depends on it.

`OfflineStub` is the default: deterministic, no network, returns the rule-based proposal unchanged plus
a templated rationale. A real model can be plugged in via `LLMHook` (e.g. a function-calling model given the
read-only tools in context.py). Whatever it returns is still validated by `validate_proposal` and then goes
through the same policy gate; the model can never widen the action space or skip the gate.
"""
from __future__ import annotations

from typing import Protocol

ALLOWED_ACTIONS = {"cpq.reprice_quote", "cpq.apply_discount_exception", "erp.place_pricing_hold",
                   "cpq.propose_price_list_update", "erp.flag_rebill", "erp.flag_credit_memo", "case.escalate"}


class LLMHook(Protocol):
    def refine(self, finding: dict, context: dict, proposal: dict) -> dict: ...


class OfflineStub:
    name = "offline-stub"

    def refine(self, finding: dict, context: dict, proposal: dict) -> dict:
        p = dict(proposal)
        p["rationale"] = f"[{self.name}] {finding['kind']}: {proposal.get('rationale', '')}".strip()
        return p


def validate_proposal(original: dict, refined: dict) -> dict:
    """Keep the hook inside its lane: action must be in the closed set and value cannot be inflated."""
    if refined.get("action") not in ALLOWED_ACTIONS:
        return {**original, "rationale": original.get("rationale", "") + " | hook output rejected: unknown action"}
    if abs(float(refined.get("value", 0))) > abs(float(original.get("value", 0))) * 1.0001 + 0.01:
        return {**original, "rationale": original.get("rationale", "") + " | hook output rejected: value inflated"}
    return refined
