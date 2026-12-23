# Pricing Exception & Margin Protection: a governed workflow

[![CI](https://github.com/padmanpisupati/pricing-exception-margin-protection/actions/workflows/ci.yml/badge.svg)](https://github.com/padmanpisupati/pricing-exception-margin-protection/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)

> **Enterprise Agentic ERP Reference Suite:**
> [1. Order Exceptions](https://github.com/padmanpisupati/order-exception-agents) ·
> [2. Eval & Regression Gate](https://github.com/padmanpisupati/order-exception-eval-harness) ·
> [3. Governance Control Plane](https://github.com/padmanpisupati/agentic-governance-control-plane) ·
> [4. Risk-Aware ATP Promising](https://github.com/padmanpisupati/demand-aware-order-promising) ·
> **5. Pricing & Margin Protection**

> **Executive Takeaway (For CIOs, CFOs & Quote-to-Cash Leaders):**
> Margin erodes silently across CPQ, CLM, and ERP between quoting and invoicing. This reference pattern
> shows how a deterministic, policy-gated workflow protects gross margin and enforces delegation of
> authority—with **zero ungranted ERP writes**, built-in **Segregation of Duties**, optional
> Claude/OpenAI rationale refinement with **FinOps cost tracking**, and full auditability—without
> introducing multi-agent routing risk.

> **All results are SYNTHETIC**, generated on the public DataCo Smart Supply Chain *schema*. No real
> company, customer, or pricing data is used.

## The problem (30 seconds)
Margin leaks quietly between the quote and the invoice: stacked discounts beyond a rep's authority, supplier
cost increases that push already-quoted deals below the margin floor, list prices that drift away from the
market, and invoices that don't match the contract. Typical controls are either **none** or a **static rule
queue** that floods analysts with false positives and is resolved days later, after the quote has converted.

## Architecture

![Pricing Exception and Margin Protection Architecture](docs/assets/architecture.svg)

<details>
<summary>Mermaid diagram source</summary>

```mermaid
flowchart LR
  D[Detect<br/>discount · cost erosion · competitor gap · invoice mismatch] --> C[Retrieve context<br/>read-only tools]
  C --> R[Propose remedy<br/>pure fns + optional LLM hook + FinOps]
  R --> G{Policy gate<br/>YAML, default-deny}
  G -- ALLOW --> X[(Mock ERP / CPQ<br/>grant-required write)]
  G -- REQUIRE_APPROVAL --> H[HITL by tier<br/>sales mgr · pricing desk · finance<br/>+ SoD check]
  H -- approve --> X
  H -- reject --> F[Fallback: cap at authority] --> G
  G -- DENY --> E[Escalate]
  D & C & R & G & H & X & E -.-> A[(Hash-chained audit + tracing)]
```

</details>

**Remedies:** reprice to floor or authority · discount approval request · pricing-review hold · price-list update proposal · rebill or credit-memo flag · escalate.

**Why a workflow?** All four exception types share the same context, the same small action set, and the same
control. A supervisor plus specialist agents would add model calls, latency, and non-deterministic routing,
with no gain in decision quality. The workflow costs **0 model calls by default** (with an opt-in
Claude/OpenAI hook plus FinOps token/cost telemetry in `out/finops.json`) and is deterministic, so every
write traces to a rule ID. See [ADR 0001](docs/adr/0001-governed-workflow-over-multi-agent.md) for the exact
conditions that *would* justify multi-agent later.

## KPIs (defined precisely in [docs/value-case.md](docs/value-case.md))
| KPI | Business meaning |
|---|---|
| Margin protected | Leakage prevented on open quotes and orders (unauthorised discount + cost erosion) |
| Revenue recovered | Underbilling corrected through rebill flags |
| Unauthorized discounts blocked | Discounts beyond authority that never executed unapproved |
| Price leakage rate | Remaining leakage ÷ entitled revenue |
| Cycle time | Detection → resolution (simulated SLAs) |
| Approval rate | Share of HITL requests approved (capacity and calibration signal) |
| False-positive rate | Wasted reviews on clean lines |

## Results (SYNTHETIC: seed 42, 600 lines, 60 products, same world for all three)
| KPI | No control | Rules-only flag queue | **Governed workflow** |
|---|---|---|---|
| Margin protected ($), of 154,653 at risk | 0 | 70,797 | **137,166** |
| Revenue recovered: underbilling ($), of 13,146 | 0 | 13,146 | 13,146 |
| Unauthorized discounts that went through (of 55) | 55 | 2 | **0** (37 blocked, 18 approved by the right tier) |
| Price leakage rate | 2.84% | 1.42% | **0.10%** |
| Cycle time, mean | n/a | 72 h | **10 h** |
| Approval rate | n/a | n/a | 55% |
| False-positive rate | 0 | 6.97% | **0.44%** |

Also: 40% of cases touchless, 0 writes without a policy grant, audit chain valid (1,154 records), rollback drill restores state.
**Honest read:** recall is an upper bound because the labels and detectors share the same business rules. The
rules-only queue's real weaknesses are that it never sees cost erosion, it flags contract customers and stale
competitor prices, and it resolves items days later. Details and caveats are in [docs/value-case.md](docs/value-case.md).

## Components
| Path | Role |
|---|---|
| `src/pem/detectors.py` | 4 pure detector functions (authority matrix by segment × rep tier × deal size, incl. stacked; cost vs floor; competitor index with freshness/confidence; invoice vs contract/list) |
| `src/pem/context.py` · `remedies.py` · `llm.py` | Read-only context tools · remedy mapping · `OfflineStub` default + opt-in `AnthropicHook` / `OpenAIHook` + `FinOpsTracker` (validated, still gated) |
| `src/pem/policy.py` + `config/pricing_policy.yaml` | Versioned, hashed policy-as-code; default-deny; DENY > REQUIRE_APPROVAL > ALLOW |
| `src/pem/hitl.py` | Tiered approvals, segregation of duties (no self-approval, reroute) |
| `src/pem/audit.py` | Append-only SHA-256 hash chain; tracing hooks (in-memory or OpenTelemetry) |
| `src/pem/erp.py` | Mock ERP/CPQ: writes only with a matching `Grant`; snapshots; policy-checked rollback |
| `src/pem/workflow.py` | Linear graph; LangGraph engine **or** plain fallback runner (parity-tested) |
| `src/pem/metrics.py` · `demo.py` | KPIs vs ground truth, scored from the write log; baselines; FinOps + results reports |
| `src/pem/adapters/agcp_adapter.py` | Optional: same YAML on Package 3's `agcp` engine plus signed-checkpoint audit |
| `docs/adr/` · `docs/assets/` · `docs/diagrams/` | 4 ADRs · executive SVG · component, sequence (gate + HITL), approval state machine |

## How to run
```bash
python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
make demo            # -> out/results.md, out/results.json, out/finops.json, out/audit.jsonl
make test            # or: PYTHONPATH=src python -m pytest -q
PYTHONPATH=src python -m pem.demo --engine fallback                 # no LangGraph needed
AGCP_SRC=../agentic-governance-control-plane/src PYTHONPATH=src python -m pem.demo --governance agcp

# Optional live LLM rationale refinement + real token/cost FinOps telemetry (still policy-gated):
ANTHROPIC_API_KEY=sk-ant-... PYTHONPATH=src python -m pem.demo --llm anthropic --lines 100
OPENAI_API_KEY=sk-...        PYTHONPATH=src python -m pem.demo --llm openai --lines 100
```

## Data
Schema: [DataCo SMART SUPPLY CHAIN FOR BIG DATA ANALYSIS](https://www.kaggle.com/datasets/shashwatwork/dataco-smart-supply-chain-for-big-data-analysis)
(Kaggle, `shashwatwork`). Cost history, contracts, authority matrix, reps and the competitor index are **labelled
synthetic** generators. A loader for the real file is included (`--dataco-csv`). See [docs/data.md](docs/data.md).

## Built vs next
| Built | Next |
|---|---|
| 4 detectors, 6 remedies, gated writes, tiered HITL + SoD, fallback on rejection | Real-data labelled eval set (Package 2 harness) |
| Versioned YAML policy, default-deny, policy hash on each decision | Policy change workflow with dual control |
| Hash-chained audit, tracing hooks, policy-checked rollback | Durable approval store with expiry and escalation (use the agcp backend) |
| LangGraph + fallback engines with parity test; agcp adapter; opt-in Claude/OpenAI + FinOps telemetry | CPQ/ERP connectors behind the same `Grant` interface |
| KPI definitions and synthetic baselines | Below-market gaps (money left on the table); price elasticity; rebate and accrual leakage |

## License & Disclaimer
MIT licensed. Reference implementation: not production-hardened. The demo signing key, simulated approvers and SLAs are placeholders.

*Disclaimer: Independent personal reference architecture built exclusively on synthetic and public-schema data. Views and implementations are solely those of the author and do not represent any current or former employer or client.*
