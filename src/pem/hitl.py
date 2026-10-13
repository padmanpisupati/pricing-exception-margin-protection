"""Step 5: human-in-the-loop. Tiered routing (sales manager < pricing desk < finance), segregation of duties,
deterministic simulated approvers for the demo. Mirrors agcp.ApprovalService semantics (no self-approval,
approver rank >= required role)."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Callable

ROLES = ["sales_manager", "pricing_desk", "finance"]
SLA_HOURS = {"sales_manager": 4.0, "pricing_desk": 8.0, "finance": 16.0}


class SegregationOfDutiesError(PermissionError):
    pass


@dataclass
class ApprovalResult:
    approved: bool
    approver: str | None
    role: str
    reason: str
    hours: float
    sod_blocks: list[str] = field(default_factory=list)


def check_sod(requester: str | None, approver: str) -> None:
    if requester and requester == approver:
        raise SegregationOfDutiesError(f"{approver} cannot approve their own request")


def default_reviewer(role: str, proposal: dict, ctx: dict) -> tuple[bool, str]:
    """Simulated, label-blind reviewer policy (stand-in for a real approval UI)."""
    a = proposal["action"]
    if a == "cpq.apply_discount_exception":
        disc = proposal["resource"]["requested_discount"]
        cost = ctx.get("latest_cost")
        net = ctx["unit_price"] * (1 - disc)
        margin = (net - cost) / net if cost else -1
        need = {"sales_manager": 0.03, "pricing_desk": 0.05, "finance": 0.08}[role]
        ok = margin >= ctx["floor"] + need
        return ok, f"margin {margin:.1%} {'>=' if ok else '<'} floor+{need:.0%}"
    if a == "cpq.propose_price_list_update":
        ok = ctx.get("confidence", 0) >= 0.80 and proposal["resource"].get("sources", 1) >= 2
        return ok, "multi-source competitor evidence" if ok else "single low-confidence source; reject"
    return True, "verified against source documents"


class ApprovalService:
    def __init__(self, approvers: dict[str, list[str]], reviewer: Callable = default_reviewer):
        self.approvers, self.reviewer = approvers, reviewer

    def pick(self, role: str, case_id: str) -> list[str]:
        pool = list(self.approvers[role])
        start = int(hashlib.sha256(case_id.encode()).hexdigest(), 16) % len(pool)
        return pool[start:] + pool[:start]

    def request(self, case_id: str, role: str, requester: str | None, proposal: dict, ctx: dict) -> ApprovalResult:
        if role not in ROLES:
            raise ValueError(f"unknown approval role {role}")
        blocks, hours = [], SLA_HOURS[role]
        for approver in self.pick(role, case_id):
            try:
                check_sod(requester, approver)
            except SegregationOfDutiesError as e:
                blocks.append(str(e))
                hours += 2.0          # reroute delay
                continue
            ok, why = self.reviewer(role, proposal, ctx)
            return ApprovalResult(ok, approver, role, why, hours, blocks)
        return ApprovalResult(False, None, role, "no eligible approver (SoD)", hours, blocks)
