# ADR 0004: Deterministic detectors and remedies; LLM optional and contained

**Status:** Accepted

## Decision
- The four detectors and the remedy mapping are **pure functions** over operational fields. They never read
  ground-truth labels (a test enforces this) and they return structured findings and proposals with a
  `value` (money at stake) and a `confidence`.
- Context retrieval is a read-only "tool" layer. Missing critical context (for example no cost history) leads to
  **escalation**, not a guess.
- An `LLMHook` may refine a proposal, for example to choose between a reprice and a hold, or to write the
  approver-facing rationale. The default is `OfflineStub` (no network, deterministic). `validate_proposal()`
  rejects unknown actions and inflated values. Whatever is left still goes through the policy gate.
  A rogue-hook test proves containment: an unknown action, an inflated value, or a stripped approval tier
  all end in the same writes or in default-deny.

## Why
Pricing controls are audited. Deterministic first-line logic is explainable to finance and auditors and is
cheap to regression-test. The LLM adds value at the edges (rationale, unstructured evidence) without becoming a single point of failure.

## Consequences
Detectors share their rule logic with the synthetic generator's labels, so detection scores on synthetic data
are an **upper bound** (see value-case.md caveats). Real-data evaluation needs independently labelled cases.
