# Changelog

## 0.3.0 - 2026-12-01 (second pass: independent review findings on PR #1)
- Fixed: `consume_export_approvals` only re-checked identity (id + approver + not-yet-consumed), not
  expiry, `action`, or `approved` — an approval could in principle be consumed after expiring between
  validation and consumption. It now re-checks everything `validate_export_approvals` checked.
- Fixed: a failure partway through a multi-approval consume batch could, in principle, leave earlier
  approvals in that same batch persisted as consumed with later ones not. The batch is now wrapped in an
  explicit rollback-on-failure, verified by reopening a fresh connection to confirm nothing partial
  reaches disk.
- Fixed: a race between validation and consumption (another process consuming the same approval first)
  left a written CSV file on disk even though the command reported an error. The CLI now writes to a
  temp file and atomically replaces the target only once the whole operation has fully succeeded, and
  deletes the file if consumption is refused afterward — a reported failure never leaves an artifact.
- Fixed: the database migration step swallowed *every* `sqlite3.OperationalError` from its `ALTER TABLE`
  statements, not just "duplicate column name" (the one expected, ignorable outcome on a second run); a
  genuine schema or I/O problem could have been silently hidden. It now re-raises anything else.
- Fixed: the README's "What it solves" table claimed no network activity is implemented, which was false
  — the AI adapter makes real local HTTP calls to Ollama by design, as documented two sections later in
  the same file. Corrected.
- Added regression tests for each of the above, including one that reopens a fresh SQLite connection to
  verify nothing partial was actually committed to disk, not merely that an exception was raised.

## 0.3.0 - 2026-12-01 (first pass: v0.2.1 audit findings)
- Fixed: `Store` crashed with an uncaught `sqlite3.OperationalError` (not an `OSError` subclass) when the
  database file could not be opened; it now fails with a controlled, catchable error everywhere the CLI
  touches the database.
- Fixed: a single export approval authorized exporting the entire lead table instead of only the lead it
  was granted for. `export` now requires one `--approval-id` per lead and only ever returns the leads
  those specific approvals cover; `validate_export_approvals` is read-only and `export` is a thin CLI
  wrapper around it plus `consume_export_approvals`.
- Fixed: an approval was marked consumed as soon as it was validated, before the CSV file was actually
  written. A write failure (bad path, full disk, permissions) previously burned a one-time approval with
  nothing ever reaching disk. The approval is now consumed only after a successful write.
- Fixed: the loopback-only check on the Ollama adapter validated the *configured* endpoint but not where
  an HTTP redirect from that endpoint could point. Redirects are no longer followed, and no environment
  proxy (`HTTP_PROXY`/`HTTPS_PROXY`/etc.) is honored by either AI adapter.
- Fixed: AI provider responses were read with no size limit, letting a misbehaving or compromised local
  model force unbounded memory use. Responses over 64 KB are now rejected before being parsed.
- Fixed: databases created by v0.2.0/v0.2.1 whose approvals had no `expires_at` would become silently
  undecidable forever after upgrading, because the expiry comparison never matches `NULL`. Migration now
  backfills a fresh 24-hour window from the moment of upgrade.
- Fixed: `README.md` described scoring weights (25/25/20/30) that no longer matched the code
  (15/10/10/30/35 fit + intent); corrected throughout.
- Added regression tests for each defect above, several against real local HTTP servers rather than
  mocks, so the fix is exercised end-to-end rather than merely present in source.
- Scoring weights and CSV formula-injection handling are unchanged from 0.2.1 (website 15, email 10,
  contact 10, authorized fit up to 30, authorized intent up to 35).

## 0.1.0 - 2026-12-01
- Initial local-first lead import, validation, deduplication, transparent scoring, approval records, audit events, and synthetic demo.

## 0.2.1 - 2026-12-01
- Closed SQLite transaction, approval, CSV formula, provider-boundary, provenance, input-limit, and CLI error-handling findings.
- Added regression and security tests.

## 0.2.0 - 2026-12-01
- Added real Ollama classification with strict structured-response validation and provider/model audit metadata.
- Added opt-in HTTPS remote adapter, timeout/error handling, prompt-injection-resistant field delimiting, and controlled CLI errors with debug mode.
