"""Append-only, SHA-256 hash-chained audit log + tracing hooks (mirrors agcp.AuditLog / agcp.tracing)."""
from __future__ import annotations

import hashlib
import json
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

GENESIS = "0" * 64


def _canon(o) -> bytes:
    return json.dumps(o, sort_keys=True, separators=(",", ":"), default=str).encode()


def record_hash(rec: dict) -> str:
    return hashlib.sha256(_canon({k: v for k, v in rec.items() if k != "hash"})).hexdigest()


class AuditSink(Protocol):
    def append(self, event: str, *, correlation_id: str | None, actor: str | None = None,
               action: str | None = None, data: dict | None = None) -> dict: ...
    def records(self) -> list[dict]: ...
    def verify_ok(self) -> bool: ...


class HashChainAudit:
    """In-memory chain, optionally mirrored to JSONL. Same record shape as agcp (seq, prev_hash, hash)."""

    def __init__(self, path: str | Path | None = None, clock=None):
        self._recs: list[dict] = []
        self.path = Path(path) if path else None
        self.clock = clock  # callable -> iso string; deterministic in tests
        self._tick = 0
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text("")

    def append(self, event, *, correlation_id, actor=None, action=None, data=None) -> dict:
        self._tick += 1
        ts = self.clock() if self.clock else f"T+{self._tick:06d}"
        rec = {"seq": len(self._recs) + 1, "ts": ts, "event": event, "correlation_id": correlation_id,
               "actor": actor, "action": action, "data": data or {},
               "prev_hash": self._recs[-1]["hash"] if self._recs else GENESIS}
        rec["hash"] = record_hash(rec)
        self._recs.append(rec)
        if self.path:
            with self.path.open("a") as f:
                f.write(json.dumps(rec, sort_keys=True, default=str) + "\n")
        return rec

    def records(self) -> list[dict]:
        return [dict(r) for r in self._recs]

    @staticmethod
    def verify(records: list[dict]) -> tuple[bool, int | None, str]:
        prev = GENESIS
        for i, r in enumerate(records, 1):
            if r.get("seq") != i:
                return False, i, "sequence gap or reordering"
            if r.get("prev_hash") != prev:
                return False, i, "prev_hash mismatch"
            if record_hash(r) != r.get("hash"):
                return False, i, "content does not match hash"
            prev = r["hash"]
        return True, None, "ok"

    def verify_ok(self) -> bool:
        return self.verify(self._recs)[0]


# ----------------------------------------------------------------------------- tracing hooks
@dataclass
class Span:
    name: str
    attrs: dict
    start: float = field(default_factory=time.perf_counter)
    duration_ms: float = 0.0


class RecordingTracer:
    """Records spans in memory. Swap for OTelTracer when opentelemetry is installed."""

    def __init__(self):
        self.spans: list[Span] = []

    @contextmanager
    def span(self, name: str, **attrs):
        s = Span(name, attrs)
        try:
            yield s
        finally:
            s.duration_ms = (time.perf_counter() - s.start) * 1000
            self.spans.append(s)


class OTelTracer:  # pragma: no cover - exercised only when opentelemetry is installed
    def __init__(self):
        from opentelemetry import trace
        self._t = trace.get_tracer("pem")

    @contextmanager
    def span(self, name: str, **attrs):
        with self._t.start_as_current_span(name) as s:
            for k, v in attrs.items():
                s.set_attribute(k, str(v))
            yield s


def get_tracer():
    try:
        import opentelemetry  # noqa: F401
        return OTelTracer()
    except Exception:
        return RecordingTracer()
