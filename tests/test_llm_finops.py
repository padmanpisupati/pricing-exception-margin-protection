"""Tests for opt-in LLM hooks (offline, Anthropic, OpenAI) and FinOps telemetry."""
from __future__ import annotations

import io
import json
import urllib.error

from pem.llm import AnthropicHook, FinOpsTracker, OpenAIHook, make_llm_hook, validate_proposal


class _FakeResponse:
    def __init__(self, payload: dict):
        self._buf = io.BytesIO(json.dumps(payload).encode("utf-8"))

    def read(self):
        return self._buf.read()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _sample():
    finding = {"case_id": "PX-1", "kind": "discount_exception"}
    context = {"missing": [], "notes": "Customer cited competing renewal quote."}
    proposal = {"action": "cpq.apply_discount_exception", "value": 1200.0, "rationale": "Discount exceeds rep cap"}
    return finding, context, proposal


def test_offline_hook_tracks_zero_cost():
    hook = make_llm_hook("offline")
    finding, context, proposal = _sample()
    out = hook.refine(finding, context, proposal)
    assert "[offline-stub]" in out["rationale"]
    summary = hook.tracker.summary(cases=1)
    assert summary["calls"] == 1
    assert summary["estimated_cost_usd"] == 0.0
    assert summary["fallbacks"] == 0


def test_anthropic_hook_parses_usage_and_respects_validate_proposal():
    finding, context, proposal = _sample()

    def fake_transport(req, timeout=15.0):
        assert req.get_header("X-api-key") == "sk-ant-test"
        return _FakeResponse({
            "content": [{"type": "text", "text": json.dumps({
                "action": "cpq.apply_discount_exception",
                "rationale": "Route to sales manager; competing renewal quote noted.",
            })}],
            "usage": {"input_tokens": 300, "output_tokens": 45},
        })

    hook = AnthropicHook(model="claude-3-5-haiku-latest", api_key="sk-ant-test", transport=fake_transport)
    refined = validate_proposal(proposal, hook.refine(finding, context, proposal))
    assert refined["action"] == "cpq.apply_discount_exception"
    assert "anthropic:claude-3-5-haiku-latest" in refined["rationale"]
    s = hook.tracker.summary(cases=1)
    assert s["input_tokens"] == 300
    assert s["output_tokens"] == 45
    assert s["estimated_cost_usd"] > 0


def test_openai_hook_falls_back_cleanly_on_network_error_or_missing_key():
    finding, context, proposal = _sample()
    no_key = OpenAIHook(api_key="")
    out_missing = no_key.refine(finding, context, proposal)
    assert "fell back to offline-stub" in out_missing["rationale"]
    assert no_key.tracker.fallbacks == 1

    def broken_transport(req, timeout=15.0):
        raise urllib.error.URLError("offline")

    net_fail = OpenAIHook(api_key="sk-test", transport=broken_transport)
    out_fail = net_fail.refine(finding, context, proposal)
    assert "openai fallback" in out_fail["rationale"]
    assert net_fail.tracker.fallbacks == 1


def test_validate_proposal_blocks_rogue_action_and_value_inflation():
    _, _, orig = _sample()
    bad_action = validate_proposal(orig, {**orig, "action": "erp.wire_funds"})
    assert bad_action["action"] == orig["action"]
    assert "unknown action" in bad_action["rationale"]

    inflated = validate_proposal(orig, {**orig, "value": 99999.0})
    assert inflated["value"] == orig["value"]
    assert "value inflated" in inflated["rationale"]
