# Component diagram

```mermaid
flowchart TB
  subgraph Data["Data (SYNTHETIC unless --dataco-csv)"]
    O[DataCo-schema order lines]:::d
    CH[Cost history]:::d
    CT[Contract prices]:::d
    AM[Authority matrix]:::d
    CI[Competitor index]:::d
  end
  subgraph WF["pem.workflow (one linear graph)"]
    D[detectors.py<br/>4 pure detector fns]
    C[context.py<br/>read-only tools]
    R[remedies.py<br/>remedy mapping]
    L[llm.py<br/>optional hook / OfflineStub]
  end
  subgraph GOV["Governance (local, mirrors agcp)"]
    P[policy.py<br/>YAML gate, default-deny]
    H[hitl.py<br/>tiered approvals + SoD]
    A[audit.py<br/>hash chain + tracing]
    AD[adapters/agcp_adapter.py<br/>optional]
  end
  E[(erp.py<br/>mock ERP/CPQ<br/>grant-required writes, snapshots, rollback)]
  M[metrics.py<br/>KPIs vs baselines]
  O & CH & CT & AM & CI --> D --> C --> R --> L --> P
  P -->|REQUIRE_APPROVAL| H --> E
  P -->|ALLOW + Grant| E
  WF -.-> A
  GOV -.-> A
  AD -.->|same YAML| P
  E --> M
  classDef d fill:#eef,stroke:#88a
```
