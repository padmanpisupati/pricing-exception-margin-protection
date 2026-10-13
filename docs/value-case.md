# Value case and KPI definitions

All figures in this repo come from **SYNTHETIC data** (seed 42, 600 DataCo-schema lines, 60 products). They
show mechanics and relative behaviour, **not** real-world savings. Money is in synthetic currency units ($).

## Units of evaluation
A *unit* is one (exception type, object) pair that could be flagged: discount (open quote/order lines without
a contract), cost erosion (open quote/order lines), invoice mismatch (invoiced lines), and competitive gap
(products). That gives 1,052 units, 134 of them true exceptions. Data-quality escalations (missing cost
history) are reported separately and are not scored as flags.

## KPIs
| KPI | Precise definition |
|---|---|
| **Margin protected** | Sum, over true discount-exception and cost-erosion units whose case ended in an executed `cpq.reprice_quote` or `erp.place_pricing_hold`, of the true leakage. Discount leakage = (requested − authorised discount) × unit price × qty. Cost leakage = (cost ÷ (1 − floor) − authorised net unit) × qty. Holds count as protected on the assumption the line is repriced before release. |
| **Revenue recovered (underbilling corrected)** | Sum of (entitled − invoiced unit price) × qty over true underbilled invoice units with an executed `erp.flag_rebill`. Entitled = valid contract price, otherwise list × (1 − discount). Overbilling corrected through credit memos is reported separately and is **not** counted as revenue. |
| **Unauthorized discounts blocked** | Count (and value) of true discount exceptions where the requested discount was **not** executed. Discounts approved by the correct tier are reported as *sanctioned via approval*. *Unauthorized discounts that went through* = total − blocked − sanctioned. |
| **Price leakage rate** | Remaining leakage ÷ entitled revenue. Remaining leakage = leakage on true units not protected, recovered, or sanctioned. Entitled revenue = realised order totals + total true leakage. |
| **Cycle time** | Simulated hours from detection to a terminal state: 0.05h per automated step, plus approver SLA (sales manager 4h, pricing desk 8h, finance 16h; +2h per SoD reroute), plus 24h for an escalation. Rules-only queue: an item reviewed on day *k* of the queue has cycle time 24·k h. |
| **Approval rate** | Approved HITL rounds ÷ all HITL rounds. A fallback after a rejection counts as a second round. |
| **False-positive rate** | FP ÷ (FP + TN) over units. Precision and recall are reported alongside. |

## Baselines (same synthetic world)
1. **No control**: every price executes as entered. Nothing is detected.
2. **Rules-only flag queue**: static rules (discount > 15%, invoice ≠ list-net *ignoring contracts*, list > competitor
   + 5% *ignoring freshness and confidence*, no cost check) feed an analyst queue: FIFO, 25 reviews per day, 5-day window.
   Optimistic assumption: the analyst fixes every real exception they reach, correctly.
3. **Governed workflow** (this repo).

## Results (SYNTHETIC, seed 42; `out/results.md`)
| KPI | No control | Rules-only queue | Governed workflow |
|---|---|---|---|
| Margin protected ($), of 154,653 at risk | 0 | 70,797 | **137,166** |
| Revenue recovered: underbilling ($), of 13,146 | 0 | 13,146 | 13,146 |
| Unauthorized discounts blocked / sanctioned / went through (of 55) | 0 / 0 / 55 | 53 / 0 / 2 | 37 / 18 / **0** |
| Price leakage rate | 2.84% | 1.42% | **0.10%** |
| Cycle time, mean (h) | n/a | 72.0 | **10.1** (p50 8.1) |
| Approval rate | n/a | n/a | 55% (76 rounds) |
| False-positive rate | 0 | 6.97% | **0.44%** |
| Precision / recall | n/a / 0 | 0.56 / 0.61 | 0.97 / 1.00 |

Other workflow outputs: 154 cases, 40% touchless, 28 escalations (16 data quality; 6 competitor gaps, of which 2
would breach the floor if matched and 4 were rejected by the pricing desk; 6 discounts), 0 writes without a grant, audit chain valid, and a
rollback drill that restores state.

## How to read this honestly
- **Recall of 1.00 is an upper bound.** The generator's labels and the detectors encode the same business rules.
  Real data will have rule ambiguity, late cost postings and dirty contracts. Measure precision and recall
  on independently labelled real cases before quoting numbers.
- The rules-only queue "blocks" almost as many discounts. Its gaps are in **cost erosion (not detected at all)**,
  **false positives on contract customers and stale competitor data**, and **queue latency**.
- The remaining gap to the margin at risk comes from escalations, which are left to humans and conservatively counted as unprotected.
- The 4 workflow false positives come from noisy, single-source competitor prices. The pricing desk rejects them
  at approval and they are escalated, so no list-price proposal is recorded for them.
- Cycle times are simulated SLAs, not measurements.
