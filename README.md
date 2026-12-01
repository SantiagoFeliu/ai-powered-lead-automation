<p align="center">
  <img src="docs/assets/banner.png" alt="LeadFlow Automation — local-first B2B lead workflow, human approval is not optional" width="100%">
</p>

# LeadFlow Automation

**A local-first, human-approved foundation for B2B lead operations.** It turns messy prospect lists into validated, deduplicated, transparently scored records — without sending messages, scraping sites, or requiring a paid AI model.

> Built for teams that need less manual cleanup, fewer forgotten follow-ups, data control, and an audit trail before any downstream action.

## What it solves

| Operational friction | LeadFlow response |
| --- | --- |
| Duplicate or incomplete imports | Deterministic validation and deduplication |
| Unclear prioritization | Explainable HOT / WARM / COLD baseline scoring |
| Lost accountability | Immutable-style event log and per-lead, one-time, expiring approval |
| Vendor and data lock-in | Local SQLite storage and CSV/JSON interoperability |
| Unsafe automation | No research, messaging, or CRM write is implemented; the only network activity is an opt-in call to your own local Ollama (or an explicitly configured HTTPS adapter) |

## Quick start

Requires Python 3.11+.

```bash
python -m venv .venv
. .venv/bin/activate
python -m pip install . pytest
leadflow --db demo.db import examples/synthetic_leads.csv
leadflow --db demo.db score
leadflow --db demo.db ai-score --model qwen2.5:1.5b   # optional, needs a local Ollama
leadflow --db demo.db request-approval <lead-id> --action export
leadflow --db demo.db decide <approval-id> --approve --approver reviewer
leadflow --db demo.db export --approval-id <approval-id> --approver reviewer --out output/leads.csv
```

Expected import: `{"added": 2, "duplicates": 1}`. The included dataset is synthetic and safe to use for a demonstration.

Exporting more than one lead in the same file means requesting and deciding one approval per lead, then passing `--approval-id` once for each of them on the same `export` call — a single approval only ever authorizes the lead it was granted for, never the whole table.

## How it works

1. Import CSV or JSON records (company is required; email is validated when provided; input size and row count are bounded).
2. Deduplicate with a stable, delimiter-safe SHA-256 fingerprint over normalized company, email, and website.
3. Score locally and deterministically: website (15 pts), email (10 pts), contact name (10 pts), plus optional authorized fit evidence (up to 30 pts) and intent evidence (up to 35 pts) supplied by your own integration — never by the AI adapter. 70+ is HOT, 40+ is WARM, otherwise COLD. A bare import with none of the optional evidence tops out at 35 (COLD) by design: the deterministic score never guesses at a sale.
4. Optionally call Ollama locally for a separate structured HOT/WARM/COLD result and rationale, recorded alongside — never in place of — the deterministic score. The provider and model are recorded in the audit event. Invalid responses, oversized responses, timeouts, redirects, and connection failures are all errors, not silent fallbacks.
5. Review results and request one expiring, single-use approval per lead for a future export/contact workflow.
6. Export locally, only for leads with a non-expired, non-consumed approval decided by that approver. The approval is consumed only once the file has actually been written — a failed write never burns it. Export requires a new destination path; existing files are never overwritten. **An approved record never sends a message.**

See [the public architecture](docs/architecture.md).

## AI and research integrations

This release is valuable without AI. Ollama is the default local provider (`LEADFLOW_AI_ENDPOINT`, `LEADFLOW_AI_MODEL`); it uses the existing local service and does not download models. Requests go only to the configured loopback endpoint: no HTTP redirect is followed and no environment proxy is honored, so a compromised or misconfigured local service cannot silently hand the request to another host. Responses over 64 KB are rejected before parsing, bounding how much a misbehaving model can make the process buffer. A generic remote adapter is available to integrators only when explicitly constructed with an HTTPS endpoint and a non-empty key; it is not enabled by default. Prompts delimit every field as untrusted data and explicitly instruct the model to ignore instructions found inside them. Strict JSON validation accepts only a `tier` and a bounded `rationale` — nothing else the model returns is trusted or stored. No AI result can approve or execute an external action.

## Safety and privacy

- External actions are fail-closed: this project has no delivery or scraping implementation.
- Store only data you are entitled to process; apply retention, consent, and deletion policies in your deployment.
- Use synthetic data in demos and bug reports.
- Treat third-party source terms, robots directives, rate limits, and privacy law as integration requirements.
- Review [SECURITY.md](SECURITY.md) before deployment.

## Limitations and roadmap

Implemented: local import, validation, deduplication, audit events, deterministic scoring, real Ollama inference with size/redirect/proxy guards, strict AI response validation, per-lead expiring approvals with write-then-consume export, migration from earlier database versions, tests, and CI across Python 3.11–3.13.

Not implemented: authentication, multi-user access, web research connectors, CRM synchronization, messaging, legal-compliance automation, or production hosting. These are intentional boundaries, not implied capabilities. Remote-provider compatibility is an adapter surface, not a verified provider integration. There is no protection against two operators racing to consume the same approval at the exact same instant (`consume_export_approvals` fails closed if that happens, but see [SECURITY.md](SECURITY.md)); this is a single-operator CLI tool, not a multi-user service.

## Development

```bash
python -m pytest -q
python -m compileall -q src
```

Contributions are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md). Licensed under [MIT](LICENSE).
