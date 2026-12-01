# LeadFlow Automation

**A local-first, human-approved foundation for B2B lead operations.** It turns messy prospect lists into validated, deduplicated, transparently scored records—without sending messages, scraping sites, or requiring a paid AI model.

> Built for teams that need less manual cleanup, fewer forgotten follow-ups, data control, and an audit trail before any downstream action.

## What it solves

| Operational friction | LeadFlow response |
| --- | --- |
| Duplicate or incomplete imports | Deterministic validation and deduplication |
| Unclear prioritization | Explainable HOT / WARM / COLD baseline scoring |
| Lost accountability | Immutable-style event log and one-time approval decision |
| Vendor and data lock-in | Local SQLite storage and CSV/JSON interoperability |
| Unsafe automation | No research, messaging, CRM write, or network activity is implemented |

## Quick start

Requires Python 3.11+.

```bash
python -m venv .venv
. .venv/bin/activate
python -m pip install . pytest
leadflow --db demo.db import examples/synthetic_leads.csv
leadflow --db demo.db score
leadflow --db demo.db ai-score --model qwen2.5:1.5b
leadflow --db demo.db request-approval <lead-id> --action export
leadflow --db demo.db decide <approval-id> --approve --approver reviewer
leadflow --db demo.db export --approval-id <approval-id> --approver reviewer --out output/leads.csv
```

Expected import: `{"added": 2, "duplicates": 1}`. The included dataset is synthetic and safe to use for a demonstration.

## How it works

1. Import CSV or JSON records (company is required; email is validated when provided).
2. Deduplicate with a stable SHA-256 fingerprint over normalized company, email, and website.
3. Score locally: website (25), email (25), contact name (20), optional authorized fit evidence (up to 30).
4. Optionally call Ollama locally for a separate structured HOT/WARM/COLD result and rationale. The provider and model are recorded in the audit event; invalid responses, timeouts, and connection failures are errors, not silent fallbacks.
5. Review results and create an explicit approval record for a future export/contact workflow.
6. Export locally only with a non-expired, single-use human approval. **An approved record never sends a message.**

See [the public architecture](docs/architecture.md).

## AI and research integrations

This release is valuable without AI. Ollama is the default local provider (`LEADFLOW_AI_ENDPOINT`, `LEADFLOW_AI_MODEL`); it uses the existing local service and does not download models. A generic remote adapter is available to integrators only when explicitly constructed with an HTTPS endpoint and key; it is not enabled by default. Prompts delimit fields as untrusted data and explicitly reject instructions inside them. Strict JSON validation accepts only a tier and bounded rationale. No AI result can approve or execute an external action.

## Safety and privacy

- External actions are fail-closed: this project has no delivery or scraping implementation.
- Store only data you are entitled to process; apply retention, consent, and deletion policies in your deployment.
- Use synthetic data in demos and bug reports.
- Treat third-party source terms, robots directives, rate limits, and privacy law as integration requirements.
- Review [SECURITY.md](SECURITY.md) before deployment.

## Limitations and roadmap

Implemented: local import, validation, deduplication, audit events, deterministic scoring, real Ollama inference, strict AI response validation, approvals, export, tests, and CI.

Not implemented: authentication, multi-user access, web research connectors, CRM synchronization, messaging, legal-compliance automation, or production hosting. These are intentional boundaries, not implied capabilities. Remote-provider compatibility is an adapter surface, not a verified provider integration.

## Development

```bash
python -m pytest -q
python -m compileall -q src
```

Contributions are welcome—see [CONTRIBUTING.md](CONTRIBUTING.md). Licensed under [MIT](LICENSE).
