"""Mock ERP / CPQ system of record. Every write requires a Grant issued by the policy gate/HITL step.

Writes are logged (the eval source of truth), snapshotted, and reversible via compensations (rollback).
"""
from __future__ import annotations

import copy
from dataclasses import dataclass


class UngrantedWrite(PermissionError):
    pass


@dataclass(frozen=True)
class Grant:
    case_id: str
    action: str
    decision_rules: tuple
    approved_by: str | None = None


class MockPricingSystem:
    def __init__(self, world):
        self.lines = {l["Order Item Id"]: {"stage": l["ext_stage"], "net_unit": round(l["Order Item Total"] / l["Order Item Quantity"], 2),
                                         "hold": None, "flags": []} for l in world.lines}
        self.price_list = {pid: p["list_price"] for pid, p in world.products.items()}
        self.proposals: list[dict] = []
        self.escalations: list[dict] = []
        self.write_log: list[dict] = []
        self._snapshots: list[tuple[str, str, dict]] = []   # (case_id, action, before-state)

    # ---------------------------------------------------------------- guarded writes
    def execute(self, grant: Grant | None, action: str, params: dict) -> dict:
        if not isinstance(grant, Grant) or grant.action != action:
            raise UngrantedWrite(f"write {action} attempted without a matching policy grant")
        fn = getattr(self, "_" + action.replace(".", "_"))
        before = copy.deepcopy(self._state_for(params))
        result = fn(params)
        self._snapshots.append((grant.case_id, action, before))
        self.write_log.append({"case_id": grant.case_id, "action": action, "params": dict(params),
                               "rules": list(grant.decision_rules), "approved_by": grant.approved_by})
        return result

    def _state_for(self, p):
        if "line_id" in p:
            return {"line_id": p["line_id"], "line": self.lines[p["line_id"]]}
        if "product_id" in p:
            return {"product_id": p["product_id"], "n_proposals": len(self.proposals)}
        return {"n_escalations": len(self.escalations)}

    def _cpq_reprice_quote(self, p):
        self.lines[p["line_id"]]["net_unit"] = p["new_net_unit"]
        return {"repriced": p["line_id"], "net_unit": p["new_net_unit"]}

    def _cpq_apply_discount_exception(self, p):
        self.lines[p["line_id"]]["flags"].append(f"approved_discount:{p['discount']}")
        return {"approved_discount": p["discount"]}

    def _erp_place_pricing_hold(self, p):
        self.lines[p["line_id"]]["hold"] = p["reason"]
        return {"hold": p["line_id"]}

    def _cpq_propose_price_list_update(self, p):
        self.proposals.append(dict(p))   # proposal only: the list itself changes in a later, separate release
        return {"proposal": p["product_id"]}

    def _erp_flag_rebill(self, p):
        self.lines[p["line_id"]]["flags"].append(f"rebill:{p['amount']}")
        return {"rebill": p["amount"]}

    def _erp_flag_credit_memo(self, p):
        self.lines[p["line_id"]]["flags"].append(f"credit_memo:{p['amount']}")
        return {"credit_memo": p["amount"]}

    def _case_escalate(self, p):
        self.escalations.append(dict(p))
        return {"escalated": p["case_id"]}

    # ---------------------------------------------------------------- compensation
    def rollback(self, grant: Grant, case_id: str) -> list[str]:
        """Restore pre-write state for every write of `case_id`, newest first. Requires a rollback grant."""
        if not isinstance(grant, Grant) or grant.action != "governance.rollback":
            raise UngrantedWrite("rollback attempted without a policy grant")
        undone = []
        for i in range(len(self._snapshots) - 1, -1, -1):
            cid, action, before = self._snapshots[i]
            if cid != case_id:
                continue
            if "line" in before:
                self.lines[before["line_id"]] = before["line"]
            elif "n_proposals" in before:
                del self.proposals[before["n_proposals"]:]
            else:
                del self.escalations[before["n_escalations"]:]
            self._snapshots.pop(i)
            undone.append(action)
        self.write_log.append({"case_id": case_id, "action": "governance.rollback", "params": {"undone": undone},
                               "rules": list(grant.decision_rules), "approved_by": grant.approved_by})
        return undone
