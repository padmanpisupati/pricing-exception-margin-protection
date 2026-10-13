import csv

import pytest

from pem.data import DATACO_COLUMNS, generate_world, load_dataco_csv, write_sample
from pem.demo import main
from pem.workflow import run_workflow


def _sig(res):
    return [(r["finding"]["case_id"], r["outcome"], r.get("executed_action"), round(r["hours"], 3),
             (r.get("approval") or {}).get("approver")) for r in res]


def test_langgraph_fallback_parity():
    pytest.importorskip("langgraph")
    a, sa, na = run_workflow(generate_world(600, 42), "fallback")
    b, sb, nb = run_workflow(generate_world(600, 42), "langgraph")
    assert (na, nb) == ("fallback", "langgraph")
    assert _sig(a) == _sig(b)
    assert sa.erp.write_log == sb.erp.write_log
    assert [r["event"] for r in sa.audit.records()] == [r["event"] for r in sb.audit.records()]


def test_dataco_schema_and_labels_present(world):
    assert set(DATACO_COLUMNS) <= set(world.lines[0])
    assert any(l["truth_discount_exception"] for l in world.lines)
    assert any(l["truth_cost_erosion"] for l in world.lines)
    assert any(l["truth_invoice_mismatch"] for l in world.lines)
    assert all(p["name"] == f"Product {pid}" for pid, p in world.products.items())   # no real names


def test_generator_deterministic():
    assert generate_world(100, 9).lines == generate_world(100, 9).lines


def test_sample_roundtrip(tmp_path, world):
    p = write_sample(world, tmp_path / "s.csv")
    assert sum(1 for _ in csv.DictReader(p.open())) == len(world.lines)


def test_real_file_loader_on_dataco_shaped_csv(tmp_path):
    p = tmp_path / "DataCoSupplyChainDataset.csv"
    rows = [{"Order Id": 1, "Order Item Id": i, "Customer Id": 5, "Customer Segment": "Consumer",
             "Product Card Id": 365, "Product Name": "anything", "Category Name": "Cleats", "Product Price": 59.99,
             "Order Item Quantity": 2, "Order Item Discount Rate": 0.1, "Order Item Product Price": 59.99,
             "Sales": 119.98, "Order Item Total": 107.98, "Order Status": s, "Order Region": "R",
             "order date (DateOrders)": "1/31/2018 22:56"} for i, s in enumerate(["COMPLETE", "PENDING", "PROCESSING"])]
    with p.open("w", newline="", encoding="latin-1") as f:
        w = csv.DictWriter(f, fieldnames=DATACO_COLUMNS); w.writeheader(); w.writerows(rows)
    world = load_dataco_csv(p)
    assert [l["ext_stage"] for l in world.lines] == ["invoiced", "quote", "open_order"]
    assert world.lines[0]["Product Name"] == "Product 365"          # real names are not carried through
    res, s, _ = run_workflow(world, "fallback")
    assert s.audit.verify_ok()


def test_demo_end_to_end(tmp_path):
    r = main(["--engine", "fallback", "--lines", "300", "--out", str(tmp_path)])
    assert r["audit_chain_valid"] and r["rollback_drill"]["undone"]
    assert (tmp_path / "results.md").exists() and (tmp_path / "audit.jsonl").exists()
    assert set(r["scenarios"]) == {"no_control", "rules_only_queue", "governed_workflow"}
