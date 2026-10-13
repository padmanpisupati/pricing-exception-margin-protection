"""Step 2: retrieve context (read-only 'tools' over the mock ERP/CPQ master data)."""
from __future__ import annotations

from .data import World


def retrieve_context(f: dict, w: World) -> dict:
    ctx: dict = {"kind": f["kind"]}
    if "line_id" in f:
        line = w._by_id[f["line_id"]] if hasattr(w, "_by_id") else next(l for l in w.lines if l["Order Item Id"] == f["line_id"])
        pid = line["Product Card Id"]
        ctx.update(stage=line["ext_stage"], segment=line["Customer Segment"], qty=line["Order Item Quantity"],
                   list_price=line["Product Price"], unit_price=line["Order Item Product Price"],
                   discount=line["Order Item Discount Rate"], rep_id=line["ext_rep_id"], customer_id=line["Customer Id"],
                   product_id=pid, value=line["Order Item Total"])
    else:
        pid = f["product_id"]
        ctx.update(product_id=pid, comp=dict(w.competitor_index[pid]))
    p = w.products[pid]
    hist = w.cost_history.get(pid)
    ctx.update(floor=p["floor"], category=p["category"], cost_history=list(hist) if hist else None,
               latest_cost=hist[-1]["unit_cost"] if hist else None)
    needs_cost = f["kind"] in ("discount_exception", "cost_erosion", "competitive_gap")
    missing = ["latest_cost"] if needs_cost and ctx.get("latest_cost") is None else []
    ctx["missing"] = missing
    ctx["confidence"] = 0.3 if missing else (
        round(ctx["comp"]["confidence"], 2) if f["kind"] == "competitive_gap" else 0.95)
    return ctx
