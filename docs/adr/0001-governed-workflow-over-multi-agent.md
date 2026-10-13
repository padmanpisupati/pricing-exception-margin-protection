# ADR 0001: A governed workflow, not a multi-agent system

**Status:** Accepted · **Date:** 2026-10-13

## Context
Pricing exceptions (discounts beyond authority, cost erosion, competitor gaps, invoice mismatches) look like
four problems, so the obvious design is four specialist agents plus a supervisor. But all four:
- read the **same context** (order line, price list, cost history, contract, authority matrix);
- end in the **same small, closed set of actions** (reprice, approve exception, hold, propose list change,
  rebill/credit flag, escalate);
- must pass the **same control** (policy gate, tiered approval, audit) before any write.

The hard part is not reasoning. It is putting a deterministic control in front of an ERP/CPQ write.

## Decision
Run one **linear, governed workflow**:
`detect -> retrieve context -> propose remedy -> policy gate -> HITL (if required) -> execute | escalate`.
Detectors and remedies are **plain, modular functions**, one per exception type. An **optional single
LLM-with-tools hook** may refine a proposal. It runs behind an offline stub by default, its output is
validated against the closed action set, and it cannot raise the money at stake or skip the gate.
LangGraph is an optional engine for the same nodes. A plain-Python runner gives identical results (parity test).

## Why (the trade-off)
| Concern | Multi-agent supervisor | Governed workflow (chosen) |
|---|---|---|
| Cost | N model calls per case + coordination turns | 0 model calls by default; at most 1 per case with the hook |
| Latency | Sequential hand-offs, retries | Milliseconds per case offline; human SLAs dominate |
| Risk | Emergent routing; an agent can "decide" to act | Closed action set; writes need a policy-issued grant |
| Governability | Policy spread over prompts | One YAML bundle, versioned and hashed on every decision |
| Evaluability | Non-deterministic paths, hard to regress | Deterministic paths; every write traceable to a rule ID |
| Debugging | "Which agent said what?" | One correlation ID, one audit chain per case |

Coordination cost is higher than its benefit when the cases share context and actions. Specialisation
lives in the functions, not in separate agents.

## What would justify multi-agent later
Revisit only if one or more of these becomes true **and** an eval (Package 2 style) shows a gain:
1. **Open-ended investigation**, for example digging through unstructured deal notes, emails, and competitor
   documents where the next tool call genuinely depends on what was found.
2. **Negotiation loops** with an external party (a customer's procurement bot, a supplier) that need their own
   goals and memory.
3. **Separate ownership and trust boundaries.** Different teams own and deploy different capabilities with
   different data entitlements, and a single process cannot hold all of them.
4. **Parallel, independent long-running work** such as a quarterly price-list re-optimisation across
   thousands of SKUs, where fan-out actually saves wall-clock time.
5. **Measured quality ceiling.** The single-hook workflow plateaus on a labelled eval set, and a specialist
   decomposition beats it on accuracy without raising guardrail violations or cost per case beyond budget.

Even then the policy gate, HITL and audit stay **outside** the agents, exactly as here.

## Consequences
+ Cheap, fast, deterministic, easy to audit and to regression-test.
+ New exception types are a detector function, a remedy function, and a YAML rule.
− Less flexible on messy, unstructured cases. Those are **escalated** to humans by design.
