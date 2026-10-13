"""Step 3: propose a remedy. Pure functions mapping (finding, context) -> proposal.

proposal = {action, value, confidence, resource{...}, params{...}, rationale}
`value` is the money at stake used by the policy gate's thresholds.
"""
from __future__ import annotations

ESCALATE = "case.escalate"


def _escalate(f, ctx, why):
    return {"action": ESCALATE, "value": 0.0, "confidence": 1.0, "resource": {"kind": f["kind"]},
            "params": {"case_id": f["case_id"], "queue": "pricing_desk", "reason": why}, "rationale": why}


def remedy_discount(f, ctx, *, fallback=False):
    qty, unit = ctx["qty"], ctx["unit_price"]
    excess_value = round(f["excess"] * unit * qty, 2)
    if f["over_ceiling"] or fallback:
        if ctx["stage"] == "quote":
            target = round(unit * (1 - f["authorized_discount"]), 2)
            if ctx.get("latest_cost") is not None and _below_floor(ctx, f["authorized_discount"]):
                target = round(ctx["latest_cost"] / (1 - ctx["floor"]), 2)   # never reprice into a floor breach
            value = round((target - unit * (1 - f["requested_discount"])) * qty, 2)
            return {"action": "cpq.reprice_quote", "value": value, "confidence": ctx["confidence"],
                    "resource": {"line_id": f["line_id"], "new_margin_below_floor": _margin_below(ctx, target)},
                    "params": {"line_id": f["line_id"], "new_net_unit": target},
                    "rationale": f"discount {f['requested_discount']:.0%} > authority {f['authorized_discount']:.0%}; cap to authority"}
        return {"action": "erp.place_pricing_hold", "value": excess_value, "confidence": ctx["confidence"],
                "resource": {"line_id": f["line_id"]},
                "params": {"line_id": f["line_id"], "reason": "unauthorised discount on open order",
                           "target_discount": f["authorized_discount"]},
                "rationale": "open order carries unauthorised discount; hold for pricing review"}
    return {"action": "cpq.apply_discount_exception", "value": excess_value, "confidence": ctx["confidence"],
            "resource": {"line_id": f["line_id"], "required_tier": f["required_tier"],
                         "requested_discount": f["requested_discount"], "stacked": f["stacked"]},
            "params": {"line_id": f["line_id"], "discount": f["requested_discount"]},
            "requester": f["rep_id"],
            "rationale": f"{'stacked ' if f['stacked'] else ''}discount {f['requested_discount']:.0%} exceeds "
                         f"{f['rep_tier']} authority {f['authorized_discount']:.0%} by {f['excess']:.0%}; route to {f['required_tier']}"}


def _below_floor(ctx, discount) -> bool:
    if ctx.get("latest_cost") is None:
        return True
    net = ctx["unit_price"] * (1 - discount)
    return (net - ctx["latest_cost"]) / net < ctx["floor"] - 1e-9


def _margin_below(ctx, net_unit) -> bool:
    if ctx.get("latest_cost") is None:
        return True
    return (net_unit - ctx["latest_cost"]) / net_unit < ctx["floor"] - 1e-9


def remedy_cost(f, ctx):
    if ctx["stage"] == "quote":
        return {"action": "cpq.reprice_quote", "value": f["uplift"], "confidence": ctx["confidence"],
                "resource": {"line_id": f["line_id"], "new_margin_below_floor": False},
                "params": {"line_id": f["line_id"], "new_net_unit": f["floor_price"]},
                "rationale": f"cost now {f['unit_cost']}; margin {f['margin']:.1%} < floor {f['floor']:.0%}; reprice to floor {f['floor_price']}"}
    return {"action": "erp.place_pricing_hold", "value": f["uplift"], "confidence": ctx["confidence"],
            "resource": {"line_id": f["line_id"]},
            "params": {"line_id": f["line_id"], "reason": "below margin floor after cost change", "target_net_unit": f["floor_price"]},
            "rationale": f"confirmed order below floor ({f['margin']:.1%} < {f['floor']:.0%}); hold for pricing review"}


def remedy_gap(f, ctx):
    target = round(f["comp_price"] * 1.05, 2)
    cost = ctx["latest_cost"]
    if cost is None:
        return _escalate(f, ctx, "competitive gap but no cost history")
    floor_price = round(cost / (1 - ctx["floor"]), 2)
    if target < floor_price:
        return _escalate(f, ctx, f"matching competitor ({target}) would breach margin floor ({floor_price})")
    return {"action": "cpq.propose_price_list_update", "value": round(f["list_price"] - target, 2),
            "confidence": ctx["confidence"], "resource": {"product_id": f["product_id"], "sources": f["sources"]},
            "params": {"product_id": f["product_id"], "new_list_price": target},
            "rationale": f"list {f['list_price']} is {f['gap']:.0%} above competitor index {f['comp_price']}; propose {target}"}


def remedy_invoice(f, ctx):
    action = "erp.flag_rebill" if f["direction"] == "under" else "erp.flag_credit_memo"
    return {"action": action, "value": f["amount"], "confidence": ctx["confidence"],
            "resource": {"line_id": f["line_id"], "basis": f["basis"]},
            "params": {"line_id": f["line_id"], "amount": f["amount"], "direction": f["direction"]},
            "rationale": f"invoiced {f['invoiced_unit']} vs entitled {f['entitled_unit']} ({f['basis']}); {f['direction']}billed {f['amount']}"}


def propose_remedy(f: dict, ctx: dict) -> dict:
    if ctx.get("missing") or f["kind"] == "data_quality":
        return _escalate(f, ctx, f"missing context: {ctx.get('missing') or f.get('issue')}")
    return {"discount_exception": remedy_discount, "cost_erosion": remedy_cost,
            "competitive_gap": remedy_gap, "invoice_mismatch": remedy_invoice}[f["kind"]](f, ctx)
