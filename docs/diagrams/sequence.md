# Sequence: one case through gate and HITL

```mermaid
sequenceDiagram
  autonumber
  participant WF as Workflow
  participant T as Context tools
  participant RM as Remedy fn (+ optional LLM hook)
  participant G as Policy gate
  participant H as Approval service
  participant ERP as Mock ERP/CPQ
  participant A as Audit (hash chain)
  WF->>A: exception_detected
  WF->>T: retrieve_context(finding)
  T-->>WF: line, cost history, contract, authority, competitor
  WF->>A: context_retrieved
  WF->>RM: propose_remedy
  RM-->>WF: {action, value, confidence, resource}
  WF->>A: remedy_proposed
  WF->>G: evaluate(ctx)
  G-->>WF: ALLOW | REQUIRE_APPROVAL(role) | DENY (+rule ids, policy hash)
  WF->>A: policy_decision
  alt REQUIRE_APPROVAL
    WF->>H: request(role, requester)
    H->>H: SoD check (skip requester, reroute)
    H-->>WF: approved / rejected
    WF->>A: approval_requested, sod_blocked*, approval_decided
    opt rejected discount
      WF->>RM: fallback = cap at authority
      WF->>G: evaluate again
    end
  else DENY
    WF->>G: evaluate(case.escalate)
  end
  WF->>ERP: execute(Grant(action, rules, approver))
  ERP-->>WF: result (write logged + snapshotted)
  WF->>A: action_executed, case_closed
```
