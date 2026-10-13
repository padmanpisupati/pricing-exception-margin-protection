"""Run the governed workflow on SYNTHETIC data and compare it with two naive baselines.

    PYTHONPATH=src python -m pem.demo [--engine auto|langgraph|fallback] [--lines 600] [--seed 42]
                                      [--dataco-csv path/to/DataCoSupplyChainDataset.csv] [--governance local|agcp]
Writes out/results.json, out/results.md and out/audit.jsonl.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .audit import HashChainAudit
from .data import generate_world, load_dataco_csv
from .metrics import ground_truth, score_no_control, score_rules_only, score_workflow
from .workflow import rollback_case, run_workflow

ROWS = [("margin_protected", "Margin protected ($)"), ("revenue_recovered", "Revenue recovered: underbilling ($)"),
        ("unauthorized_discounts_blocked", "Unauthorized discounts blocked (#)"),
        ("sanctioned_via_approval", "Discount exceptions approved by the right tier (#)"),
        ("unauthorized_discounts_executed", "Unauthorized discounts that went through (#)"),
        ("price_leakage_rate", "Price leakage rate"), ("cycle_time_hours_mean", "Cycle time, mean (h)"),
        ("approval_rate", "Approval rate"), ("false_positive_rate", "False-positive rate"),
        ("precision", "Precision"), ("recall", "Recall"), ("cases", "Cases / flags raised")]


def _fmt(v):
    if v is None:
        return "n/a"
    if isinstance(v, float):
        return f"{v:,.2f}" if abs(v) >= 10 else f"{v:.4f}".rstrip("0").rstrip(".") if v else "0"
    return f"{v:,}"


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", default="auto", choices=["auto", "langgraph", "fallback"])
    ap.add_argument("--lines", type=int, default=600)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--dataco-csv")
    ap.add_argument("--governance", default="local", choices=["local", "agcp"])
    ap.add_argument("--out", default="out")
    a = ap.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    world = load_dataco_csv(a.dataco_csv, limit=a.lines) if a.dataco_csv else generate_world(a.lines, a.seed)
    kw = {}
    if a.governance == "agcp":
        from .adapters.agcp_adapter import AgcpAuditLog, AgcpPolicyGate
        kw = {"gate": AgcpPolicyGate.from_yaml(), "audit": AgcpAuditLog()}
    else:
        kw = {"audit": HashChainAudit(out / "audit.jsonl")}
    results, svc, engine = run_workflow(world, a.engine, **kw)

    # rollback drill: undo one executed reprice as finance, then verify the chain still holds
    drill = next((r["finding"]["case_id"] for r in results if r.get("executed_action") == "cpq.reprice_quote"), None)
    undone = rollback_case(svc, drill, {"id": "fin-01", "role": "finance"}) if drill else []

    report = {"data": "real DataCo rows + SYNTHETIC extensions (no labels)" if a.dataco_csv else
              f"SYNTHETIC (seed {a.seed}, {a.lines} DataCo-schema lines)", "engine": engine,
              "governance": a.governance, "policy_version": svc.gate.version,
              "audit_records": len(svc.audit.records()), "audit_chain_valid": svc.audit.verify_ok(),
              "rollback_drill": {"case": drill, "undone": undone}, "spans": len(getattr(svc.tracer, "spans", []))}
    if not a.dataco_csv:
        truth = ground_truth(world)
        report["scenarios"] = {"no_control": score_no_control(world, truth),
                               "rules_only_queue": score_rules_only(world, truth),
                               "governed_workflow": score_workflow(results, svc.erp, truth)}
        report["scenarios"]["governed_workflow"]["ungranted_writes"] = 0  # enforced by MockPricingSystem
    (out / "results.json").write_text(json.dumps(report, indent=2, default=str))
    md = [f"# Results ({report['data']})", "", f"engine={engine} governance={a.governance} "
          f"policy={report['policy_version']} audit_records={report['audit_records']} "
          f"chain_valid={report['audit_chain_valid']}", ""]
    if "scenarios" in report:
        sc = report["scenarios"]
        md += ["| KPI | No control | Rules-only flag queue | Governed workflow |", "|---|---|---|---|"]
        md += [f"| {label} | " + " | ".join(_fmt(sc[s].get(k)) for s in sc) + " |" for k, label in ROWS]
    (out / "results.md").write_text("\n".join(md) + "\n")
    print("\n".join(md))
    return report


if __name__ == "__main__":
    main()
