# Approval state machine

```mermaid
stateDiagram-v2
  [*] --> Proposed
  Proposed --> Gated: policy_decision
  Gated --> Executed: ALLOW (Grant issued)
  Gated --> Denied: DENY
  Denied --> Escalated: case.escalate (PX-014)
  Gated --> PendingApproval: REQUIRE_APPROVAL (tier = sales_manager | pricing_desk | finance)
  PendingApproval --> Rerouted: approver == requester (SoD)
  Rerouted --> PendingApproval: next eligible approver (+2h)
  Rerouted --> Rejected: no eligible approver
  PendingApproval --> Approved
  PendingApproval --> Rejected
  Approved --> Executed: Grant carries approver id
  Rejected --> Fallback: discount exception, first rejection
  Fallback --> Gated: cap at authority (reprice / hold)
  Rejected --> Escalated: otherwise
  Executed --> RolledBack: governance.rollback (finance / pricing desk only)
  Executed --> [*]
  Escalated --> [*]
  RolledBack --> [*]
```
