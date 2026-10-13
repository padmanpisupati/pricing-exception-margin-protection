"""KPI computation against ground truth (see docs/value-case.md for the precise definitions).

Ground truth comes from the generator's `truth_*` labels and the synthetic world (authority matrix, latest
cost, contracts, true market gap). Workflow results are read from the mock system's WRITE LOG and case
outcomes, not from what any step claims it did.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass

from .data import World, deal_band

RULES_DISCOUNT_FLAT = 0.15
RULES_GAP = 0.05
ANALYST_CAPACITY_PER_DAY = 25
REVIEW_WINDOW_DAYS = 5


@dataclass
class Truth:
    units: dict              # unit_key -> bool (is a real exception)
    leakage: dict            # unit_key -> money leaked if unremedied
    overbilling: dict        # unit_key -> money overbilled
    entitled_revenue: float


def _limit(line, w):
    return w.authority[(line["Customer Segment"], w.reps[line["ext_rep_id"]]["tier"], deal_band(line["Sales"]))]


def ground_truth(w: World) -> Truth:
    units, leak, over = {}, {}, {}
    realized = 0.0
    for l in w.lines:
        lid, qty, unit = l["Order Item Id"], l["Order Item Quantity"], l["Order Item Product Price"]
        disc = l["ext_base_discount"] + l["ext_promo_discount"]
        realized += l["Order Item Total"]
        if l["ext_stage"] != "invoiced":
            if l["ext_contract_price"] is None:
                k = ("discount_exception", lid)
                units[k] = bool(l["truth_discount_exception"])
                if units[k]:
                    leak[k] = round((disc - _limit(l, w)) * unit * qty, 2)
            k = ("cost_erosion", lid)
            units[k] = bool(l["truth_cost_erosion"])
            if units[k]:
                cap = disc if l["ext_contract_price"] is not None else min(disc, _limit(l, w))
                cost, floor = w.latest_cost(l["Product Card Id"]), w.products[l["Product Card Id"]]["floor"]
                leak[k] = round((cost / (1 - floor) - unit * (1 - cap)) * qty, 2)
        else:
            k = ("invoice_mismatch", lid)
            units[k] = l["truth_invoice_mismatch"] is not None
            ent = round(unit * (1 - l["Order Item Discount Rate"]), 2)
            if l["truth_invoice_mismatch"] == "under":
                leak[k] = round((ent - l["ext_invoiced_unit_price"]) * qty, 2)
            elif l["truth_invoice_mismatch"] == "over":
                over[k] = round((l["ext_invoiced_unit_price"] - ent) * qty, 2)
    for pid, c in w.competitor_index.items():
        units[("competitive_gap", pid)] = bool(c["truth_gap_exception"])
    return Truth(units, leak, over, round(realized + sum(leak.values()), 2))


def _classification(flags: set, truth: Truth) -> dict:
    tp = sum(1 for k, v in truth.units.items() if v and k in flags)
    fp = sum(1 for k, v in truth.units.items() if not v and k in flags)
    fn = sum(1 for k, v in truth.units.items() if v and k not in flags)
    tn = sum(1 for k, v in truth.units.items() if not v and k not in flags)
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn,
            "false_positive_rate": round(fp / (fp + tn), 4) if fp + tn else 0.0,
            "precision": round(tp / (tp + fp), 4) if tp + fp else None,
            "recall": round(tp / (tp + fn), 4) if tp + fn else None}


def _kpis(truth: Truth, flags: set, protected: dict, recovered: dict, blocked: set, sanctioned: set,
          overbill_fixed: dict, hours: list[float], approvals: tuple[int, int] | None, extra: dict) -> dict:
    margin_keys = [k for k in truth.leakage if k[0] in ("discount_exception", "cost_erosion")]
    remaining = sum(v for k, v in truth.leakage.items()
                    if k not in protected and k not in recovered and k not in sanctioned)
    disc_true = [k for k, v in truth.units.items() if v and k[0] == "discount_exception"]
    out = {
        "margin_protected": round(sum(protected.values()), 2),
        "margin_at_risk": round(sum(truth.leakage[k] for k in margin_keys), 2),
        "revenue_recovered": round(sum(recovered.values()), 2),
        "underbilling_total": round(sum(v for k, v in truth.leakage.items() if k[0] == "invoice_mismatch"), 2),
        "unauthorized_discounts_blocked": len(blocked),
        "unauthorized_discounts_blocked_value": round(sum(truth.leakage[k] for k in blocked), 2),
        "unauthorized_discounts_total": len(disc_true),
        "sanctioned_via_approval": len(sanctioned),
        "unauthorized_discounts_executed": len(disc_true) - len(blocked) - len(sanctioned),
        "overbilling_corrected": round(sum(overbill_fixed.values()), 2),
        "price_leakage_rate": round(remaining / truth.entitled_revenue, 5),
        "cycle_time_hours_mean": round(statistics.mean(hours), 2) if hours else None,
        "cycle_time_hours_p50": round(statistics.median(hours), 2) if hours else None,
        "approval_rate": round(approvals[0] / approvals[1], 4) if approvals and approvals[1] else None,
        **_classification(flags, truth), **extra,
    }
    return out


def score_no_control(w: World, truth: Truth) -> dict:
    return _kpis(truth, set(), {}, {}, set(), set(), {}, [], None, {"cases": 0})


def score_rules_only(w: World, truth: Truth) -> dict:
    """Naive control: static rules feed a manual analyst queue (FIFO, fixed capacity, review window)."""
    flags = []
    for l in w.lines:
        lid, disc = l["Order Item Id"], l["ext_base_discount"] + l["ext_promo_discount"]
        if l["ext_stage"] != "invoiced" and disc > RULES_DISCOUNT_FLAT:
            flags.append(("discount_exception", lid))
        if l["ext_stage"] == "invoiced":
            list_net = round(l["Product Price"] * (1 - l["Order Item Discount Rate"]), 2)
            if abs(l["ext_invoiced_unit_price"] - list_net) > 0.005 * list_net:   # ignores contracts
                flags.append(("invoice_mismatch", lid))
    for pid, c in sorted(w.competitor_index.items()):                         # ignores freshness/confidence
        if (w.products[pid]["list_price"] - c["comp_price"]) / c["comp_price"] > RULES_GAP:
            flags.append(("competitive_gap", pid))
    capacity = ANALYST_CAPACITY_PER_DAY * REVIEW_WINDOW_DAYS
    reviewed = flags[:capacity]
    hours = [24.0 * (i // ANALYST_CAPACITY_PER_DAY + 1) for i in range(len(reviewed))]
    protected, recovered, over = {}, {}, {}
    for k in reviewed:   # optimistic: an analyst fixes every real exception they reach, correctly
        if truth.units.get(k) and k in truth.leakage:
            (recovered if k[0] == "invoice_mismatch" else protected)[k] = truth.leakage[k]
        if k in truth.overbilling:
            over[k] = truth.overbilling[k]
    blocked = {k for k in protected if k[0] == "discount_exception"}
    return _kpis(truth, set(flags), protected, recovered, blocked, set(), over, hours, None,
                 {"cases": len(flags), "backlog_unreviewed": len(flags) - len(reviewed)})


def score_workflow(results: list[dict], erp, truth: Truth) -> dict:
    flags, protected, recovered, blocked, sanctioned, over, hours = set(), {}, {}, set(), set(), {}, []
    executed = {(e["case_id"], e["action"]) for e in erp.write_log}
    req = appr = esc = sod = 0
    for st in results:
        f = st["finding"]
        if f["kind"] == "data_quality":
            esc += 1
            hours.append(st["hours"])
            continue
        key = (f["kind"], f.get("line_id", f.get("product_id")))
        flags.add(key)
        hours.append(st["hours"])
        act = st.get("executed_action")
        if act and (f["case_id"], act) not in executed:
            raise AssertionError(f"outcome claims {act} for {f['case_id']} but write log disagrees")
        if st.get("hitl_rounds"):
            req += st["hitl_rounds"]
            a = st.get("approval") or {}
            # count every round: a superseded approval record was a rejection
            appr += 1 if (a.get("approved") and not a.get("superseded")) else 0
            sod += a.get("sod_blocks", 0)
        if act == "case.escalate":
            esc += 1
        if key in truth.leakage:
            if act in ("cpq.reprice_quote", "erp.place_pricing_hold"):
                protected[key] = truth.leakage[key]
            elif act == "erp.flag_rebill":
                recovered[key] = truth.leakage[key]
            elif act == "cpq.apply_discount_exception":
                sanctioned.add(key)
        if f["kind"] == "discount_exception" and truth.units.get(key) and act != "cpq.apply_discount_exception":
            blocked.add(key)
        if act == "erp.flag_credit_memo" and key in truth.overbilling:
            over[key] = truth.overbilling[key]
    n = len(results)
    return _kpis(truth, flags, protected, recovered, blocked, sanctioned, over, hours, (appr, req),
                 {"cases": n, "approval_requests": req, "escalations": esc, "sod_blocks": sod,
                  "touchless_rate": round(sum(1 for s in results if not s.get("hitl_rounds")
                                              and s.get("executed_action") != "case.escalate") / n, 4) if n else None})
