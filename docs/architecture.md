# Public Architecture

```mermaid
flowchart LR
  A[CSV or JSON input] --> B[Validation and deduplication]
  B --> C[(Local SQLite store)]
  C --> D[Transparent deterministic scoring]
  D --> G[Per-lead approval request, expiring]
  G --> H{Human decides}
  H -->|approved| V[Validate approval set: read-only]
  V --> W[Write CSV to disk]
  W -->|success| K[Consume approval, log EXPORT event]
  W -->|failure| G
  X[Optional local Ollama adapter] -. loopback only, size-capped,\nno redirects, no proxy .-> D
```

No component sends messages, calls a CRM, or performs web scraping. An approval only ever authorizes
exporting the single lead it names; exporting several leads means requesting, deciding, and passing one
approval id per lead. An approval is consumed only after the export file has actually been written —
never on request, decision, or validation alone — so a failed write never burns a one-time approval.
Integrators must add authorized connectors behind their own explicit approval, rate-limit, and privacy
controls.
