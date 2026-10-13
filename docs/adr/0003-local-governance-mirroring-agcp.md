# ADR 0003: Self-contained governance that mirrors agcp, plus an optional adapter

**Status:** Accepted

## Context
Package 3 (`agcp`, agentic-governance-control-plane) is the reusable governance library. This package must
run on its own (clone, `pip install -r requirements.txt`, run) and must not fork agcp.

## Decision
- Local, minimal implementations with **the same interfaces and semantics**:
  `pem.policy.YamlPolicyGate` (same YAML rule format and operators as `agcp.PolicyEngine`),
  `pem.audit.HashChainAudit` (same record shape: seq, prev_hash, SHA-256 hash), `pem.hitl.ApprovalService`
  (role rank and no self-approval), and tracing hooks (`RecordingTracer`, `OTelTracer` when OpenTelemetry is installed).
- `pem.adapters.agcp_adapter`: when agcp is importable (installed, or `AGCP_SRC=<path>/src`), the **same YAML bundle**
  runs on `agcp.PolicyEngine` and audit goes to `agcp.AuditLog` (adding HMAC-signed checkpoints).
- Tests cover **both ways**: decision parity over every workflow context, end-to-end outcome and write-log parity,
  agcp tamper detection, and a clean local fallback when agcp is absent.
- **Writes only after the gate:** the mock ERP/CPQ refuses any write without a `Grant` for that exact action.
  Every write is snapshotted. `rollback_case()` restores state newest-first and is itself policy-checked and audited.

## Consequences
Two implementations to keep aligned. The parity tests are the contract. In production, prefer the agcp
backend (durable stores, signed checkpoints, approval expiry and escalation).
