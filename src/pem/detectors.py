"""Step 1: detection. Pure, modular functions; each returns zero or more Finding dicts.
Detectors read only operational fields (never `truth_*` labels)."""
from __future__ import annotations

from .data import DISCOUNT_CEILING, FRESH_DAYS, MIN_COMP_CONF, World, deal_band, required_tier

GAP_THRESHOLD = 0.12
INVOICE_TOLERANCE = 0.005


def _finding(kind, key, **kw) -> dict:
    return {"kind": kind, "case_id": f"{kind}:{key}", **kw}


def detect_discount_exception(line: dict, w: World) -> list[dict]:
    """(a) total (stacked) discount beyond the authority matrix for segment x rep tier x deal size."""
    if line["ext_stage"] == "invoiced" or line["ext_contract_price"] is not None:
        return []
    rep = w.reps[line["ext_rep_id"]]
    band = deal_band(line["Sales"])
    limit = w.authority[(line["Customer Segment"], rep["tier"], band)]
    total = round(line["ext_base_discount"] + line["ext_promo_discount"], 4)
    if total <= limit + 1e-9:
        return []
    excess = round(total - limit, 4)
    return [_finding("discount_exception", line["Order Item Id"], line_id=line["Order Item Id"],
                     requested_discount=total, authorized_discount=limit, excess=excess,
                     stacked=line["ext_promo_discount"] > 0, band=band, rep_id=rep["rep_id"], rep_tier=rep["tier"],
                     required_tier=None if total > DISCOUNT_CEILING else required_tier(excess),
                     over_ceiling=total > DISCOUNT_CEILING)]


def detect_cost_erosion(line: dict, w: World) -> list[dict]:
    """(b) latest cost pushes an open quote/order (at its authorised price) below the category margin floor."""
    if line["ext_stage"] == "invoiced":
        return []
    pid = line["Product Card Id"]
    cost = w.latest_cost(pid)
    if cost is None:
        return [_finding("data_quality", line["Order Item Id"], line_id=line["Order Item Id"],
                         issue="no cost history for product", product_id=pid)]
    unit = line["Order Item Product Price"]
    disc = line["ext_base_discount"] + line["ext_promo_discount"]
    if line["ext_contract_price"] is None:
        rep = w.reps[line["ext_rep_id"]]
        disc = min(disc, w.authority[(line["Customer Segment"], rep["tier"], deal_band(line["Sales"]))])
    net = unit * (1 - disc)
    floor = w.products[pid]["floor"]
    margin = (net - cost) / net
    if margin >= floor - 1e-9:
        return []
    floor_price = round(cost / (1 - floor), 2)
    return [_finding("cost_erosion", line["Order Item Id"], line_id=line["Order Item Id"], unit_cost=cost,
                     net_unit=round(net, 2), margin=round(margin, 4), floor=floor, floor_price=floor_price,
                     uplift=round((floor_price - net) * line["Order Item Quantity"], 2))]


def detect_invoice_mismatch(line: dict, w: World) -> list[dict]:
    """(d) invoiced unit price differs from the entitled contract (if valid) or list-net price."""
    if line["ext_stage"] != "invoiced" or line["ext_invoiced_unit_price"] is None:
        return []
    entitled_unit = line["ext_contract_price"] or line["Product Price"]
    entitled = round(entitled_unit * (1 - line["Order Item Discount Rate"]), 2)
    inv = line["ext_invoiced_unit_price"]
    if abs(inv - entitled) <= INVOICE_TOLERANCE * entitled:
        return []
    return [_finding("invoice_mismatch", line["Order Item Id"], line_id=line["Order Item Id"], entitled_unit=entitled,
                     invoiced_unit=inv, direction="under" if inv < entitled else "over",
                     amount=round(abs(entitled - inv) * line["Order Item Quantity"], 2),
                     basis="contract" if line["ext_contract_price"] else "list")]


def detect_competitive_gaps(w: World) -> list[dict]:
    """(c) our list price above a FRESH, CONFIDENT synthetic competitor index by more than the threshold."""
    out = []
    for pid, c in sorted(w.competitor_index.items()):
        if c["as_of_days_ago"] > FRESH_DAYS or c["confidence"] < MIN_COMP_CONF:
            continue
        ours = w.products[pid]["list_price"]
        gap = (ours - c["comp_price"]) / c["comp_price"]
        if gap > GAP_THRESHOLD:
            out.append(_finding("competitive_gap", pid, product_id=pid, list_price=ours, comp_price=c["comp_price"],
                                gap=round(gap, 4), comp_confidence=c["confidence"], sources=c["sources"]))
    return out


LINE_DETECTORS = (detect_discount_exception, detect_cost_erosion, detect_invoice_mismatch)


def detect_all(w: World) -> list[dict]:
    findings = [f for line in w.lines for d in LINE_DETECTORS for f in d(line, w)]
    return findings + detect_competitive_gaps(w)
