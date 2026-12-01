# Security Policy

## Reporting a vulnerability
Please use GitHub private vulnerability reporting for this repository. Do not include personal data, credentials, or production records in reports.

## Secure defaults
LeadFlow performs no network research, email delivery, CRM mutation, or external contact. Human approval records are required before an export decision; approval does not trigger delivery. Validate source permissions and applicable privacy law before importing data.

## Supply chain
The runtime uses Python standard library only. Pin and review any dependency before adding it; never commit secrets. Run `python -m pip install .` and `python -m pytest` before release.

Exports require a named, time-limited, single-use approval scoped to the exact lead it was granted for — one approval never authorizes exporting other leads, and it is consumed only after the file is actually written, not merely requested or validated. Spreadsheet formulas are neutralized only in the exported representation; stored values are not changed. Ollama is loopback-only, and neither AI adapter follows HTTP redirects or honors environment proxy settings, so the request can only ever reach the endpoint you configured. AI responses are capped at 64 KB before parsing. Remote adapters require explicit HTTPS authorization and are not enabled by default.

## Known limitation

`consume_export_approvals` is not protected against two concurrent operators attempting to consume the
same approval at the same instant; it fails closed (only one succeeds) but this project does not
implement multi-user coordination beyond that. Treat it as a single-operator CLI tool.
