"""Optional single LLM-with-tools hook + FinOps telemetry. The workflow never depends on it.

`OfflineStub` is the default: deterministic, zero network calls, zero API cost, returns the
rule-based proposal unchanged plus a templated rationale.

Optional live adapters (`AnthropicHook`, `OpenAIHook`) use Python's standard library
(`urllib.request`)—no extra SDK dependency required—to refine rationales or summarize
unstructured contract/email notes when `--llm anthropic` or `--llm openai` is explicitly
enabled. Every response is still constrained by `validate_proposal()` and routed through the
exact same YAML policy gate; a model can never widen the action space, inflate value, or skip
governance.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Protocol

ALLOWED_ACTIONS = {
    "cpq.reprice_quote",
    "cpq.apply_discount_exception",
    "erp.place_pricing_hold",
    "cpq.propose_price_list_update",
    "erp.flag_rebill",
    "erp.flag_credit_memo",
    "case.escalate",
}

# Reference list pricing ($ per 1M tokens) for FinOps telemetry estimates.
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "offline-stub": (0.0, 0.0),
    "claude-sonnet-4-20250514": (3.00, 15.00),
    "claude-3-5-haiku-latest": (0.80, 4.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
}


@dataclass
class FinOpsTracker:
    """Tracks model calls, token usage, latency, and estimated USD spend per workflow run."""

    provider: str = "offline"
    model: str = "offline-stub"
    calls: int = 0
    fallbacks: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: float = 0.0

    def record(self, *, input_tokens: int = 0, output_tokens: int = 0, latency_ms: float = 0.0,
               fallback: bool = False) -> None:
        self.calls += 1
        if fallback:
            self.fallbacks += 1
        self.input_tokens += max(0, int(input_tokens))
        self.output_tokens += max(0, int(output_tokens))
        self.latency_ms += max(0.0, float(latency_ms))

    @property
    def estimated_cost_usd(self) -> float:
        in_rate, out_rate = MODEL_PRICING_PER_1M.get(self.model, (3.00, 15.00))
        return round((self.input_tokens * in_rate + self.output_tokens * out_rate) / 1_000_000, 6)

    def summary(self, cases: int | None = None) -> dict[str, Any]:
        avg_ms = round(self.latency_ms / self.calls, 2) if self.calls else 0.0
        cost_per_case = round(self.estimated_cost_usd / cases, 6) if cases else 0.0
        return {
            "provider": self.provider,
            "model": self.model,
            "calls": self.calls,
            "fallbacks": self.fallbacks,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "total_latency_ms": round(self.latency_ms, 2),
            "avg_latency_ms": avg_ms,
            "estimated_cost_usd": self.estimated_cost_usd,
            "cost_per_case_usd": cost_per_case,
        }


class LLMHook(Protocol):
    def refine(self, finding: dict, context: dict, proposal: dict) -> dict: ...


class OfflineStub:
    name = "offline-stub"

    def __init__(self, tracker: FinOpsTracker | None = None):
        self.tracker = tracker or FinOpsTracker(provider="offline", model=self.name)

    def refine(self, finding: dict, context: dict, proposal: dict) -> dict:
        t0 = time.perf_counter()
        p = dict(proposal)
        p["rationale"] = f"[{self.name}] {finding['kind']}: {proposal.get('rationale', '')}".strip()
        self.tracker.record(latency_ms=(time.perf_counter() - t0) * 1e3)
        return p


def _build_prompt(finding: dict, context: dict, proposal: dict) -> str:
    payload = {
        "finding_kind": finding.get("kind"),
        "case_id": finding.get("case_id"),
        "proposed_action": proposal.get("action"),
        "value": proposal.get("value"),
        "current_rationale": proposal.get("rationale"),
        "context_missing": context.get("missing", []),
        "unstructured_notes": context.get("notes", ""),
    }
    return (
        "You are a pricing-governance assistant reviewing a rule-generated ERP/CPQ remedy.\n"
        "Respond with strict JSON only: {\"action\": \"<one of allowed actions>\", "
        "\"rationale\": \"<concise 1-sentence executive rationale>\"}.\n"
        f"Allowed actions: {sorted(ALLOWED_ACTIONS)}.\n"
        f"Case: {json.dumps(payload, default=str)}"
    )


def _extract_json(text: str) -> dict[str, Any]:
    raw = text.strip()
    if "```" in raw:
        parts = [p for p in raw.split("```") if p.strip()]
        for part in parts:
            cleaned = part.lstrip("json").strip()
            if cleaned.startswith("{"):
                raw = cleaned
                break
    start, end = raw.find("{"), raw.rfind("}")
    if start != -1 and end != -1 and end > start:
        raw = raw[start:end + 1]
    return json.loads(raw)


class _LiveHTTPBase:
    """Shared resilient wrapper for live HTTP LLM hooks (always falls back cleanly to OfflineStub)."""

    provider = "live"

    def __init__(self, *, model: str, api_key: str | None = None, timeout: float = 15.0,
                 tracker: FinOpsTracker | None = None, transport=None):
        self.model = model
        self.name = f"{self.provider}:{model}"
        self.api_key = api_key
        self.timeout = timeout
        self.tracker = tracker or FinOpsTracker(provider=self.provider, model=model)
        self._transport = transport or urllib.request.urlopen
        self._fallback = OfflineStub()

    def _call_api(self, prompt: str) -> tuple[str, int, int]:
        raise NotImplementedError

    def refine(self, finding: dict, context: dict, proposal: dict) -> dict:
        if not self.api_key:
            self.tracker.record(fallback=True)
            out = self._fallback.refine(finding, context, proposal)
            out["rationale"] += f" | {self.provider} key absent; fell back to offline-stub"
            return out

        t0 = time.perf_counter()
        try:
            text, in_tok, out_tok = self._call_api(_build_prompt(finding, context, proposal))
            ms = (time.perf_counter() - t0) * 1e3
            self.tracker.record(input_tokens=in_tok, output_tokens=out_tok, latency_ms=ms)
            parsed = _extract_json(text)
            refined = dict(proposal)
            if isinstance(parsed.get("action"), str):
                refined["action"] = parsed["action"]
            if isinstance(parsed.get("rationale"), str) and parsed["rationale"].strip():
                refined["rationale"] = f"[{self.name}] {parsed['rationale'].strip()}"
            return refined
        except (urllib.error.URLError, TimeoutError, ValueError, KeyError, json.JSONDecodeError) as exc:
            ms = (time.perf_counter() - t0) * 1e3
            self.tracker.record(latency_ms=ms, fallback=True)
            out = self._fallback.refine(finding, context, proposal)
            out["rationale"] += f" | {self.provider} fallback ({type(exc).__name__})"
            return out


class AnthropicHook(_LiveHTTPBase):
    """Opt-in Claude hook using the Anthropic Messages REST API via stdlib urllib."""

    provider = "anthropic"
    ENDPOINT = "https://api.anthropic.com/v1/messages"

    def __init__(self, *, model: str = "claude-3-5-haiku-latest", api_key: str | None = None,
                 timeout: float = 15.0, tracker: FinOpsTracker | None = None, transport=None):
        super().__init__(
            model=model,
            api_key=api_key if api_key is not None else os.environ.get("ANTHROPIC_API_KEY"),
            timeout=timeout,
            tracker=tracker,
            transport=transport,
        )

    def _call_api(self, prompt: str) -> tuple[str, int, int]:
        body = json.dumps({
            "model": self.model,
            "max_tokens": 180,
            "temperature": 0.0,
            "messages": [{"role": "user", "content": prompt}],
        }).encode("utf-8")
        req = urllib.request.Request(
            self.ENDPOINT,
            data=body,
            headers={
                "x-api-key": self.api_key or "",
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            method="POST",
        )
        with self._transport(req, timeout=self.timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        usage = data.get("usage") or {}
        return text, int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0))


class OpenAIHook(_LiveHTTPBase):
    """Opt-in OpenAI hook using the Chat Completions REST API via stdlib urllib."""

    provider = "openai"
    ENDPOINT = "https://api.openai.com/v1/chat/completions"

    def __init__(self, *, model: str = "gpt-4o-mini", api_key: str | None = None,
                 timeout: float = 15.0, tracker: FinOpsTracker | None = None, transport=None):
        super().__init__(
            model=model,
            api_key=api_key if api_key is not None else os.environ.get("OPENAI_API_KEY"),
            timeout=timeout,
            tracker=tracker,
            transport=transport,
        )

    def _call_api(self, prompt: str) -> tuple[str, int, int]:
        body = json.dumps({
            "model": self.model,
            "max_tokens": 180,
            "temperature": 0.0,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "user", "content": prompt}],
        }).encode("utf-8")
        req = urllib.request.Request(
            self.ENDPOINT,
            data=body,
            headers={
                "Authorization": f"Bearer {self.api_key or ''}",
                "content-type": "application/json",
            },
            method="POST",
        )
        with self._transport(req, timeout=self.timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        text = data["choices"][0]["message"]["content"]
        usage = data.get("usage") or {}
        return text, int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))


def make_llm_hook(mode: str = "offline", *, model: str | None = None,
                  tracker: FinOpsTracker | None = None):
    """Factory returning an LLMHook configured for offline (default), anthropic, or openai."""
    if mode == "offline":
        return OfflineStub(tracker=tracker)
    if mode == "anthropic":
        return AnthropicHook(model=model or "claude-3-5-haiku-latest", tracker=tracker)
    if mode == "openai":
        return OpenAIHook(model=model or "gpt-4o-mini", tracker=tracker)
    raise ValueError(f"Unsupported LLM mode: {mode}")


def validate_proposal(original: dict, refined: dict) -> dict:
    """Keep the hook inside its lane: action must be in the closed set and value cannot be inflated."""
    if refined.get("action") not in ALLOWED_ACTIONS:
        return {**original, "rationale": original.get("rationale", "") + " | hook output rejected: unknown action"}
    if abs(float(refined.get("value", 0))) > abs(float(original.get("value", 0))) * 1.0001 + 0.01:
        return {**original, "rationale": original.get("rationale", "") + " | hook output rejected: value inflated"}
    return refined
