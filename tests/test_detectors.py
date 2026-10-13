import copy

from pem.data import generate_world
from pem.detectors import (detect_all, detect_competitive_gaps, detect_cost_erosion, detect_discount_exception,
                           detect_invoice_mismatch)


def _line(w, **kw):
    base = next(l for l in w.lines if l["ext_stage"] == "quote" and l["ext_contract_price"] is None)
    l = copy.deepcopy(base)
    l.update(kw)
    return l


def test_stacked_discount_beyond_authority(world):
    rep = next(r for r, v in world.reps.items() if v["tier"] == "junior")
    l = _line(world, ext_rep_id=rep, ext_base_discount=0.08, ext_promo_discount=0.05, **{"Sales": 1000.0, "Customer Segment": "Consumer"})
    (f,) = detect_discount_exception(l, world)
    assert f["stacked"] and f["authorized_discount"] == 0.08 and abs(f["excess"] - 0.05) < 1e-9
    assert f["required_tier"] == "sales_manager"


def test_authority_varies_by_segment_and_deal_size(world):
    rep = next(r for r, v in world.reps.items() if v["tier"] == "senior")
    l = _line(world, ext_rep_id=rep, ext_base_discount=0.24, ext_promo_discount=0.0,
              **{"Sales": 30000.0, "Customer Segment": "Corporate"})   # 0.15 + 0.05 + 0.05 = 0.25
    assert detect_discount_exception(l, world) == []
    l["Customer Segment"] = "Consumer"                                   # 0.20 -> exception
    (f,) = detect_discount_exception(l, world)
    assert f["required_tier"] == "sales_manager"


def test_over_ceiling_has_no_approval_tier(world):
    l = _line(world, ext_base_discount=0.45, ext_promo_discount=0.05)
    (f,) = detect_discount_exception(l, world)
    assert f["over_ceiling"] and f["required_tier"] is None


def test_cost_change_below_floor(world):
    l = _line(world, ext_base_discount=0.0, ext_promo_discount=0.0)
    pid = l["Product Card Id"]
    w = copy.deepcopy(world)
    w.cost_history[pid] = [{"day": 0, "unit_cost": l["Order Item Product Price"] * 0.95, "source": "test"}]
    (f,) = detect_cost_erosion(l, w)
    assert f["kind"] == "cost_erosion" and f["margin"] < f["floor"] and f["floor_price"] > l["Order Item Product Price"]


def test_missing_cost_is_data_quality_not_exception(world):
    w = copy.deepcopy(world)
    l = _line(w)
    w.cost_history.pop(l["Product Card Id"], None)
    (f,) = detect_cost_erosion(l, w)
    assert f["kind"] == "data_quality"


def test_invoice_under_and_over(world):
    inv = next(l for l in world.lines if l["ext_stage"] == "invoiced")
    ent = round(inv["Order Item Product Price"] * (1 - inv["Order Item Discount Rate"]), 2)
    for price, direction in [(ent * 0.9, "under"), (ent * 1.1, "over")]:
        (f,) = detect_invoice_mismatch(dict(inv, ext_invoiced_unit_price=round(price, 2)), world)
        assert f["direction"] == direction
    assert detect_invoice_mismatch(dict(inv, ext_invoiced_unit_price=ent), world) == []


def test_contract_price_is_the_entitlement(world):
    inv = next(l for l in world.lines if l["ext_stage"] == "invoiced" and l["ext_contract_price"])
    assert detect_invoice_mismatch(dict(inv, ext_invoiced_unit_price=inv["ext_contract_price"]), world) == []


def test_stale_or_low_confidence_competitor_ignored(world):
    w = copy.deepcopy(world)
    pid = next(iter(w.competitor_index))
    w.competitor_index = {pid: dict(w.competitor_index[pid], comp_price=w.products[pid]["list_price"] / 1.5)}
    assert len(detect_competitive_gaps(w)) == 1
    w.competitor_index[pid]["as_of_days_ago"] = 90
    assert detect_competitive_gaps(w) == []
    w.competitor_index[pid].update(as_of_days_ago=1, confidence=0.4)
    assert detect_competitive_gaps(w) == []


def test_detectors_never_read_truth_labels():
    w1, w2 = generate_world(200, 7), generate_world(200, 7)
    for l in w2.lines:
        l.update(truth_discount_exception="X", truth_cost_erosion="X", truth_invoice_mismatch="X")
    for c in w2.competitor_index.values():
        c["truth_gap_exception"] = "X"
    assert detect_all(w1) == detect_all(w2)
