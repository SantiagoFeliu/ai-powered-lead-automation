import sqlite3
from leadflow.core import Store, ValidationError, import_file, score, Lead, utcnow

def test_validation_dedupe_score_and_audit(tmp_path):
 s=Store(tmp_path/"x.db"); lead={"company":"Acme","email":"a@example.test","website":"https://acme.example.test","contact_name":"Ana"}
 ident, made=s.add(lead); assert made; assert s.add(lead)[1] is False
 assert s.score_all()==1; row=s.export()[0]; assert row["tier"]=="COLD" and row["deterministic_score"]==35
 events=s.db.execute("select type from events").fetchall(); assert [x[0] for x in events]==["IMPORTED","SCORED"]

def test_human_approval_is_one_time(tmp_path):
 s=Store(tmp_path/"x.db"); ident,_=s.add({"company":"Acme"}); approval=s.request_approval(ident,"export"); s.decide(approval,True,"reviewer")
 try: s.decide(approval,True,"reviewer"); assert False
 except ValidationError: assert True

# Regression test for: a single approval previously authorized exporting the ENTIRE table, not just
# the lead it was granted for. This uses a multi-lead database specifically so the bug has a chance to
# surface -- the old test used a single-lead database and passed even with the defect present.
def test_export_scope_is_limited_to_the_approved_lead_only(tmp_path):
 s=Store(tmp_path/"x.db")
 a_id,_=s.add({"company":"Acme"}); b_id,_=s.add({"company":"Beta"})
 approval=s.request_approval(a_id,"export"); s.decide(approval,True,"alice")
 rows,_=s.validate_export_approvals([approval],"alice")
 assert [r["id"] for r in rows]==[a_id], "export must contain only the leads covered by the supplied approvals"

def test_export_bulk_with_multiple_approvals_covers_exactly_those_leads(tmp_path):
 s=Store(tmp_path/"x.db")
 a_id,_=s.add({"company":"Acme"}); b_id,_=s.add({"company":"Beta"}); c_id,_=s.add({"company":"Gamma"})
 app_a=s.request_approval(a_id,"export"); app_b=s.request_approval(b_id,"export")
 s.decide(app_a,True,"alice"); s.decide(app_b,True,"alice")
 rows,_=s.validate_export_approvals([app_a,app_b],"alice")
 assert {r["id"] for r in rows}=={a_id,b_id}
 assert c_id not in {r["id"] for r in rows}

def test_export_rejects_duplicate_lead_across_approvals(tmp_path):
 s=Store(tmp_path/"x.db"); ident,_=s.add({"company":"Acme"})
 app1=s.request_approval(ident,"export"); app2=s.request_approval(ident,"export")
 s.decide(app1,True,"alice"); s.decide(app2,True,"alice")
 try: s.validate_export_approvals([app1,app2],"alice"); assert False
 except ValidationError: pass
 s.close()

# Regression test for: the approval was marked consumed as soon as validate/export ran, even if the
# file never reached disk. Here we validate (read-only) and deliberately never call
# consume_export_approvals -- simulating a failed write -- and confirm the approval is still usable.
def test_approval_is_not_consumed_unless_export_actually_succeeds(tmp_path):
 s=Store(tmp_path/"x.db"); ident,_=s.add({"company":"Acme"})
 approval=s.request_approval(ident,"export"); s.decide(approval,True,"alice")
 rows,ids=s.validate_export_approvals([approval],"alice")
 assert len(rows)==1
 # Simulated write failure: consume_export_approvals is intentionally never called.
 rows2,_=s.validate_export_approvals([approval],"alice")
 assert len(rows2)==1, "an approval must remain usable until the export actually succeeds"
 s.consume_export_approvals([approval],"alice")
 try: s.validate_export_approvals([approval],"alice"); assert False
 except ValidationError: pass

# Independent-audit regression test (Gemini review of PR #1): consume_export_approvals only checked
# id + approver + consumed_at IS NULL, not expiry/action/approved -- so an approval that expired, or was
# never actually approved, could still be marked consumed between validation and consumption. Here we
# validate successfully, let the approval expire in the meantime (simulating a very slow write), and
# confirm consume now refuses it instead of silently accepting a stale approval.
def test_consume_rechecks_expiry_not_just_identity(tmp_path):
 s=Store(tmp_path/"x.db"); ident,_=s.add({"company":"Acme"})
 approval=s.request_approval(ident,"export",ttl_seconds=1); s.decide(approval,True,"alice")
 rows,ids=s.validate_export_approvals([approval],"alice")
 assert len(rows)==1
 s.db.execute("UPDATE approvals SET expires_at=datetime('now','-1 second') WHERE id=?",(approval,)); s.db.commit()
 try: s.consume_export_approvals(ids,"alice"); assert False
 except ValidationError: pass
 assert s.db.execute("select consumed_at from approvals where id=?",(approval,)).fetchone()[0] is None

# Independent-audit regression test: if one approval in a multi-approval consume batch fails (expired,
# already consumed, revoked), none of the OTHERS in the same call may end up persisted as consumed
# either -- the whole batch must be all-or-nothing on disk, not just in the Python call stack.
def test_consume_batch_is_all_or_nothing_on_disk(tmp_path):
 s=Store(tmp_path/"x.db")
 a_id,_=s.add({"company":"Acme"}); b_id,_=s.add({"company":"Beta"})
 app_a=s.request_approval(a_id,"export"); app_b=s.request_approval(b_id,"export")
 s.decide(app_a,True,"alice"); s.decide(app_b,True,"alice")
 s.validate_export_approvals([app_a,app_b],"alice")
 # Sabotage app_b so it fails mid-batch, after app_a would already have been updated in-process.
 s.db.execute("UPDATE approvals SET consumed_at=? WHERE id=?",(utcnow(),app_b)); s.db.commit()
 try: s.consume_export_approvals([app_a,app_b],"alice"); assert False
 except ValidationError: pass
 s.close()
 # Reopen a FRESH connection to the same file: anything left uncommitted must not be on disk.
 fresh=sqlite3.connect(tmp_path/"x.db")
 assert fresh.execute("select consumed_at from approvals where id=?",(app_a,)).fetchone()[0] is None, \
  "a failure partway through a consume batch must not leave earlier approvals persisted as consumed"

def test_csv_formula_neutralized_only_on_export(tmp_path):
 s=Store(tmp_path/"x.db"); ident,_=s.add({"company":"=SUM(1,1)"}); approval=s.request_approval(ident,"export"); s.decide(approval,True,"alice")
 rows,_=s.validate_export_approvals([approval],"alice"); assert rows[0]["company"].startswith("'")
 assert s.db.execute("select company from leads where id=?",(ident,)).fetchone()[0].startswith("=")

def test_atomic_import_and_limits(tmp_path):
 p=tmp_path/"bad.json"; p.write_text('[{"company":"Good"},{"email":"bad"}]')
 s=Store(tmp_path/"x.db")
 try: import_file(s,p); assert False
 except ValidationError: pass
 assert s.db.execute("select count(*) from leads").fetchone()[0] == 0

def test_fingerprint_delimiter_collision_avoided():
 from leadflow.core import fingerprint
 assert fingerprint("a|b","c","") != fingerprint("a","b|c","")

def test_rejects_bad_email(tmp_path):
 s=Store(tmp_path/"x.db")
 try: s.add({"company":"Acme","email":"bad"}); assert False
 except ValidationError: assert True

# Regression test for: Store(path) crashed with an uncaught sqlite3.OperationalError (not an OSError
# subclass) when the database file could not be opened, instead of failing with a controlled error.
def test_store_open_failure_is_a_controlled_validation_error(tmp_path):
 unwritable_parent = tmp_path/"does-not-exist"/"nested"
 try:
  Store(unwritable_parent/"x.db"); assert False
 except ValidationError:
  pass

# Regression test for: approvals created before v0.2.1 (migrated databases) had no expires_at, and the
# decide()/export queries compare against expires_at with SQL semantics where NULL never satisfies a
# comparison -- silently locking every in-flight pre-existing approval forever after an upgrade.
def test_migration_backfills_expiry_for_legacy_approvals(tmp_path):
 path = tmp_path/"legacy.db"
 db = sqlite3.connect(path)
 db.executescript("""
 CREATE TABLE leads(id TEXT PRIMARY KEY, company TEXT NOT NULL, contact_name TEXT NOT NULL, email TEXT NOT NULL, website TEXT NOT NULL, source TEXT NOT NULL, fingerprint TEXT NOT NULL UNIQUE, status TEXT NOT NULL DEFAULT 'NEW', tier TEXT, score INTEGER, created_at TEXT NOT NULL);
 CREATE TABLE events(id TEXT PRIMARY KEY, lead_id TEXT NOT NULL REFERENCES leads(id), type TEXT NOT NULL, detail TEXT NOT NULL, actor TEXT NOT NULL, created_at TEXT NOT NULL);
 CREATE TABLE approvals(id TEXT PRIMARY KEY, lead_id TEXT NOT NULL REFERENCES leads(id), action TEXT NOT NULL, approved INTEGER NOT NULL DEFAULT 0, approver TEXT, created_at TEXT NOT NULL, decided_at TEXT);
 """)
 db.execute("INSERT INTO leads VALUES('L1','Acme','','','','manual','fp1','NEW',NULL,NULL,'2026-01-01T00:00:00+00:00')")
 db.execute("INSERT INTO approvals VALUES('A1','L1','export',0,NULL,'2026-01-01T00:00:00+00:00',NULL)")
 db.commit(); db.close()
 s = Store(path)
 # Must still be decidable after migration, not locked out by a NULL/past expires_at.
 s.decide("A1", True, "alice")
 row = s.db.execute("select approved from approvals where id='A1'").fetchone()
 assert row["approved"] == 1

# Independent-audit regression test: the migration step used a blanket `except sqlite3.OperationalError:
# pass` around every ALTER TABLE, which would silently swallow a real schema problem (not just "column
# already exists"). Here we force a DIFFERENT OperationalError and confirm it now propagates instead of
# being hidden.
def test_migration_does_not_silently_swallow_unrelated_schema_errors(tmp_path, monkeypatch):
 path = tmp_path/"broken.db"
 class FlakyConnection(sqlite3.Connection):
  def execute(self, sql, *a, **kw):
   if sql.startswith("ALTER TABLE leads ADD COLUMN deterministic_tier"):
    raise sqlite3.OperationalError("disk I/O error")
   return super().execute(sql, *a, **kw)
 real_connect = sqlite3.connect
 monkeypatch.setattr(sqlite3, "connect", lambda *a, **kw: real_connect(path, factory=FlakyConnection))
 try:
  Store(path); assert False, "an unrelated OperationalError must not be silently swallowed"
 except ValidationError as exc:
  assert "disk I/O error" in str(exc)
