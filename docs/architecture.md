# Public Architecture

```mermaid
flowchart LR
  A[CSV or JSON input] --> B[Validation and deduplication]
  B --> C[(Local SQLite store)]
  C --> D[Transparent scoring]
  D --> E[Human review and approval record]
  E --> F[CSV export]
  X[Optional local or remote AI adapter] -. bounded enrichment only .-> D
```

No component sends messages, calls a CRM, or performs web scraping. Integrators must add authorized connectors behind their own explicit approval, rate-limit, and privacy controls.
