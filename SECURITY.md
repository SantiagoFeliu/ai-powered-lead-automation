# Security Policy

## Reporting a vulnerability
Please use GitHub private vulnerability reporting for this repository. Do not include personal data, credentials, or production records in reports.

## Secure defaults
LeadFlow performs no network research, email delivery, CRM mutation, or external contact. Human approval records are required before an export decision; approval does not trigger delivery. Validate source permissions and applicable privacy law before importing data.

## Supply chain
The runtime uses Python standard library only. Pin and review any dependency before adding it; never commit secrets. Run `python -m pip install .` and `python -m pytest` before release.
