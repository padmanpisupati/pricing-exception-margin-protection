# ADR 0002: Policy-as-code gate, tiered HITL, and segregation of duties

**Status:** Accepted

## Decision
- Every proposed action is evaluated against `config/pricing_policy.yaml` (versioned, content-hashed).
  Undeclared actions and contexts that match no rule are **denied** (default-deny). Precedence: DENY > REQUIRE_APPROVAL > ALLOW.
- **Hard limits** (DENY): confidence < 0.6 on CPQ actions; discounts above the 40% ceiling; any reprice that would
  land below the margin floor; rollback by any role other than finance or pricing desk.
- **Autonomous envelope** (ALLOW): small reprices (≤ $2,500 uplift), protective holds (≤ $10k), small rebill
  (≤ $1,000) or credit-memo (≤ $500) flags, escalations.
- **Tiered HITL** (REQUIRE_APPROVAL): discount exceptions route by how far they exceed the authority matrix
  (≤ +5 pts: sales manager · ≤ +10 pts: pricing desk · beyond: finance). Price-list proposals always go to
  the pricing desk. Large holds, rebills and credit memos go to finance.
- **Segregation of duties:** the requesting rep can never approve their own discount. In the demo, some
  sales-manager approvers are also reps, so the router skips them and reroutes, at a 2h SLA cost.
- A **rejected** discount exception falls back once to "cap at authority" (reprice or hold), which is gated again.
  Any other rejection escalates.

## Why
Approval routing is where pricing controls usually fail: approvals are either too broad, which creates a
bottleneck, or too narrow, which creates leakage. Encoding the authority matrix and the tiers as data makes
them reviewable by finance and changeable without a code release. Every decision records the rule IDs and
the policy hash.

## Consequences
Thresholds are illustrative. Calibrate them to real approval capacity before go-live (see value-case.md, approval rate).
