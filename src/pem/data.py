"""Data layer: DataCo-schema order lines + labelled synthetic pricing extensions.

Base schema follows the public Kaggle dataset "DataCo SMART SUPPLY CHAIN FOR BIG DATA ANALYSIS"
(shashwatwork/dataco-smart-supply-chain-for-big-data-analysis). Everything in this module is SYNTHETIC:
cost history, contract prices, authority matrix, sales reps and the competitor index are generated with a
fixed seed and carry ground-truth labels (`truth_*`) so the workflow can be scored. No real companies.
"""
from __future__ import annotations

import csv
import random
from dataclasses import dataclass, field
from pathlib import Path

SEGMENTS = ["Consumer", "Corporate", "Home Office"]            # DataCo "Customer Segment" values
CATEGORIES = {"Cleats": 0.20, "Fitness": 0.18, "Camping & Hiking": 0.22, "Electronics": 0.15,
              "Apparel": 0.25, "Golf": 0.20}                    # category -> margin floor
REP_TIERS = ["junior", "senior", "manager"]
BANDS = [("S", 0, 5000), ("M", 5000, 25000), ("L", 25000, float("inf"))]
STAGES = ["quote", "open_order", "invoiced"]
DISCOUNT_CEILING = 0.40
FRESH_DAYS, MIN_COMP_CONF = 30, 0.6

DATACO_COLUMNS = ["Order Id", "Order Item Id", "Customer Id", "Customer Segment", "Product Card Id",
                  "Product Name", "Category Name", "Product Price", "Order Item Quantity",
                  "Order Item Discount Rate", "Order Item Product Price", "Sales", "Order Item Total",
                  "Order Status", "Order Region", "order date (DateOrders)"]


def deal_band(value: float) -> str:
    return next(b for b, lo, hi in BANDS if lo <= value < hi)


def authority_matrix() -> dict[tuple[str, str, str], float]:
    """Max discount a rep may grant without approval, by (segment, rep tier, deal-size band)."""
    base = {"junior": 0.10, "senior": 0.15, "manager": 0.20}
    seg = {"Consumer": 0.0, "Corporate": 0.05, "Home Office": 0.0}
    band = {"S": -0.02, "M": 0.0, "L": 0.05}
    return {(s, t, b): round(base[t] + seg[s] + band[b], 4) for s in SEGMENTS for t in REP_TIERS for b in band}


def required_tier(excess: float) -> str:
    """Escalation ladder above the rep's own authority."""
    return "sales_manager" if excess <= 0.05 + 1e-9 else "pricing_desk" if excess <= 0.10 + 1e-9 else "finance"


@dataclass
class World:
    lines: list[dict]
    products: dict[int, dict]
    cost_history: dict[int, list[dict]]
    contracts: dict[tuple[int, int], dict]
    competitor_index: dict[int, dict]
    reps: dict[str, dict]
    authority: dict = field(default_factory=authority_matrix)
    approvers: dict[str, list[str]] = field(default_factory=dict)
    today: int = 0  # day index; dates are integer days for determinism

    def latest_cost(self, pid: int) -> float | None:
        h = self.cost_history.get(pid)
        return h[-1]["unit_cost"] if h else None

    def contract_for(self, cid: int, pid: int, day: int) -> dict | None:
        c = self.contracts.get((cid, pid))
        return c if c and c["valid_from"] <= day <= c["valid_to"] else None


def generate_world(n_lines: int = 600, seed: int = 42) -> World:
    rnd = random.Random(seed)
    today = 365
    # ---- products, cost history (with injected cost shocks) ------------------------------------
    products, cost_history = {}, {}
    for i in range(60):
        pid = 1000 + i
        cat = rnd.choice(list(CATEGORIES))
        price = round(rnd.uniform(20, 600), 2)
        cost0 = round(price * rnd.uniform(0.45, 0.62), 2)
        shock = rnd.random() < 0.20
        hist = [{"day": 0, "unit_cost": cost0, "source": "standard_cost_roll"}]
        if shock:
            hist.append({"day": today - rnd.randint(3, 20),
                         "unit_cost": round(cost0 * rnd.uniform(1.18, 1.40), 2), "source": "supplier_increase"})
        else:
            hist.append({"day": today - rnd.randint(60, 200),
                         "unit_cost": round(cost0 * rnd.uniform(0.98, 1.04), 2), "source": "standard_cost_roll"})
        products[pid] = {"product_id": pid, "name": f"Product {pid}", "category": cat, "list_price": price,
                         "floor": CATEGORIES[cat], "truth_cost_shock": shock}
        cost_history[pid] = hist
    missing_cost = rnd.sample(sorted(products), 2)          # data-quality edge case -> must escalate
    for pid in missing_cost:
        cost_history.pop(pid)

    # ---- competitor index: fresh/stale, reliable/noisy sources ----------------------------------
    comp = {}
    for pid, p in products.items():
        r = rnd.random()
        true_gap = rnd.uniform(0.13, 0.30) if r < 0.15 else rnd.uniform(-0.10, 0.08)
        market = p["list_price"] / (1 + true_gap)
        noisy = rnd.random() < 0.25
        stale = rnd.random() < 0.15
        reported = market * (rnd.uniform(0.80, 0.92) if noisy else rnd.uniform(0.99, 1.01))
        comp[pid] = {"product_id": pid, "competitor": rnd.choice(["Competitor A", "Competitor B", "Competitor C"]),
                     "comp_price": round(reported, 2), "as_of_days_ago": rnd.randint(31, 120) if stale else rnd.randint(0, 20),
                     "confidence": round(rnd.uniform(0.60, 0.75) if noisy else rnd.uniform(0.82, 0.97), 2),
                     "sources": 1 if noisy else rnd.randint(2, 4),
                     "truth_gap_exception": true_gap > 0.12}

    # ---- reps, approvers (manager reps are also sales-manager approvers -> SoD edge) ------------
    reps = {}
    for i in range(24):
        tier = REP_TIERS[i % 3]
        reps[f"rep-{i:02d}"] = {"rep_id": f"rep-{i:02d}", "tier": tier}
    managers = [r for r, v in reps.items() if v["tier"] == "manager"]
    approvers = {"sales_manager": managers[:4] + ["sm-01", "sm-02"],
                 "pricing_desk": ["pd-01", "pd-02"], "finance": ["fin-01", "fin-02"]}

    # ---- customers + contracts ------------------------------------------------------------------
    customers = {cid: rnd.choice(SEGMENTS) for cid in range(1, 151)}
    contract_customers = set(rnd.sample(sorted(customers), 45))
    contracts = {}
    for cid in contract_customers:
        for pid in rnd.sample(sorted(products), 12):
            expired = rnd.random() < 0.10
            contracts[(cid, pid)] = {"customer_id": cid, "product_id": pid,
                                     "contract_price": round(products[pid]["list_price"] * rnd.uniform(0.85, 0.95), 2),
                                     "valid_from": today - 300, "valid_to": today - 40 if expired else today + 200}

    # ---- order lines ----------------------------------------------------------------------------
    auth = authority_matrix()
    lines = []
    for n in range(n_lines):
        cid = rnd.choice(sorted(customers))
        seg = customers[cid]
        pid = rnd.choice(sorted(products))
        p = products[pid]
        qty = rnd.randint(1, 60)
        rep = rnd.choice(sorted(reps))
        stage = rnd.choices(STAGES, weights=[0.4, 0.3, 0.3])[0]
        day = today - rnd.randint(0, 25)
        contract = contracts.get((cid, pid))
        valid_contract = contract if contract and contract["valid_from"] <= day <= contract["valid_to"] else None
        gross = p["list_price"] * qty
        band = deal_band(gross)
        limit = auth[(seg, reps[rep]["tier"], band)]
        base_d, promo_d, truth_disc = 0.0, 0.0, False
        unit_list = valid_contract["contract_price"] if valid_contract else p["list_price"]
        if not valid_contract and stage != "invoiced":
            r = rnd.random()
            if r < 0.16:                                     # discount beyond authority (often stacked)
                total = min(limit + rnd.uniform(0.01, 0.24), 0.55)
                promo_d = 0.05 if rnd.random() < 0.5 else 0.0
                base_d, truth_disc = round(total - promo_d, 3), True
            else:                                            # within authority (some high but legit)
                base_d = round(rnd.uniform(0, limit), 3)
                promo_d = 0.0
            if truth_disc and base_d + promo_d <= limit + 1e-9:
                truth_disc = False
        elif not valid_contract:
            base_d = round(rnd.uniform(0, limit), 3)
        disc = round(base_d + promo_d, 3)
        net_unit = round(unit_list * (1 - disc), 2)
        invoiced_unit, truth_inv = None, None
        if stage == "invoiced":
            invoiced_unit = net_unit
            if rnd.random() < 0.12:
                invoiced_unit = round(net_unit * (rnd.uniform(1.06, 1.18) if rnd.random() < 0.35 else rnd.uniform(0.82, 0.94)), 2)
                truth_inv = "under" if invoiced_unit < net_unit else "over"
            elif valid_contract is None and contract is not None:
                pass  # expired contract billed at list: correct, benign edge case
        cost = cost_history.get(pid, [{"unit_cost": None}])[-1]["unit_cost"]
        capped_unit = unit_list * (1 - min(disc, limit if not valid_contract else disc))
        truth_cost = bool(stage != "invoiced" and cost is not None
                          and (capped_unit - cost) / capped_unit < p["floor"] - 1e-9)
        lines.append({
            "Order Id": 70000 + n // 2, "Order Item Id": 180000 + n, "Customer Id": cid, "Customer Segment": seg,
            "Product Card Id": pid, "Product Name": p["name"], "Category Name": p["category"],
            "Product Price": p["list_price"], "Order Item Quantity": qty, "Order Item Discount Rate": disc,
            "Order Item Product Price": unit_list, "Sales": round(unit_list * qty, 2),
            "Order Item Total": round(net_unit * qty, 2),
            "Order Status": {"quote": "PENDING", "open_order": "PROCESSING", "invoiced": "COMPLETE"}[stage],
            "Order Region": rnd.choice(["Region North", "Region South", "Region East", "Region West"]),
            "order date (DateOrders)": day,
            # ---- synthetic extensions (prefixed ext_) ----
            "ext_stage": stage, "ext_rep_id": rep, "ext_base_discount": base_d, "ext_promo_discount": promo_d,
            "ext_contract_price": valid_contract["contract_price"] if valid_contract else None,
            "ext_invoiced_unit_price": invoiced_unit,
            # ---- ground-truth labels (never read by the workflow) ----
            "truth_discount_exception": truth_disc, "truth_cost_erosion": truth_cost,
            "truth_invoice_mismatch": truth_inv,
        })
    return World(lines, products, cost_history, contracts, comp, reps, auth, approvers, today)


def write_sample(world: World, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(world.lines[0]))
        w.writeheader()
        w.writerows(world.lines)
    return path


def load_dataco_csv(path: str | Path, limit: int | None = 2000, seed: int = 42) -> World:
    """Load the REAL Kaggle DataCo file (DataCoSupplyChainDataset.csv, latin-1) and attach synthetic pricing
    extensions. Real rows supply segment, product, price, quantity, discount and status; cost history,
    contracts, reps, authority matrix and competitor index remain synthetic and labelled as such."""
    synth = generate_world(n_lines=1, seed=seed)
    rnd = random.Random(seed)
    lines, products = [], {}
    with Path(path).open(encoding="latin-1", newline="") as f:
        for i, row in enumerate(csv.DictReader(f)):
            if limit and i >= limit:
                break
            pid = int(row["Product Card Id"])
            price = float(row["Product Price"])
            cat = row["Category Name"]
            products.setdefault(pid, {"product_id": pid, "name": f"Product {pid}", "category": cat,
                                      "list_price": price, "floor": CATEGORIES.get(cat, 0.20), "truth_cost_shock": None})
            status = row["Order Status"].upper()
            stage = "invoiced" if status in ("COMPLETE", "CLOSED") else "open_order" if status in ("PROCESSING", "PENDING_PAYMENT") else "quote"
            disc = float(row["Order Item Discount Rate"])
            qty = int(row["Order Item Quantity"])
            lines.append({**{k: row.get(k) for k in DATACO_COLUMNS}, "Product Card Id": pid, "Product Price": price,
                          "Order Item Quantity": qty, "Order Item Discount Rate": disc,
                          "Order Item Product Price": price, "Product Name": f"Product {pid}",
                          "Order Id": int(row["Order Id"]), "Order Item Id": int(row["Order Item Id"]),
                          "Customer Id": int(row["Customer Id"]), "Sales": round(price * qty, 2),
                          "Order Item Total": round(price * (1 - disc) * qty, 2),
                          "order date (DateOrders)": synth.today - rnd.randint(0, 25),
                          "ext_stage": stage, "ext_rep_id": rnd.choice(sorted(synth.reps)), "ext_base_discount": disc,
                          "ext_promo_discount": 0.0, "ext_contract_price": None,
                          "ext_invoiced_unit_price": round(price * (1 - disc), 2) if stage == "invoiced" else None,
                          "truth_discount_exception": None, "truth_cost_erosion": None, "truth_invoice_mismatch": None})
    cost_history = {pid: [{"day": 0, "unit_cost": round(p["list_price"] * rnd.uniform(0.45, 0.62), 2),
                           "source": "SYNTHETIC"}] for pid, p in products.items()}
    comp = {pid: {"product_id": pid, "competitor": "Competitor A", "comp_price": round(p["list_price"] * rnd.uniform(0.85, 1.1), 2),
                  "as_of_days_ago": rnd.randint(0, 40), "confidence": 0.8, "sources": 2, "truth_gap_exception": None}
            for pid, p in products.items()}
    return World(lines, products, cost_history, {}, comp, synth.reps, synth.authority, synth.approvers, synth.today)
