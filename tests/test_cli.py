import json, sqlite3, sys
from unittest.mock import patch
from leadflow.cli import main

def _run(db, *args):
    with patch.object(sys, "argv", ["leadflow", "--db", str(db), *args]):
        return main()

def test_cli_controlled_errors(tmp_path, capsys):
    assert _run(tmp_path/"x.db", "import", str(tmp_path/"missing")) == 2
    assert "error:" in capsys.readouterr().err

# Regression test for: opening an unopenable database path crashed with an uncaught
# sqlite3.OperationalError traceback instead of a controlled CLI error.
def test_cli_unopenable_database_is_a_controlled_error(tmp_path, capsys):
    bad_db = tmp_path/"not-a-dir"/"nested"/"x.db"
    assert _run(bad_db, "score") == 2
    assert "error:" in capsys.readouterr().err

def test_cli_full_workflow_single_lead(tmp_path, capsys):
    db = tmp_path/"x.db"; data = tmp_path/"x.json"
    data.write_text(json.dumps([{"company":"Acme"}]))
    assert _run(db, "import", str(data)) == 0
    assert _run(db, "score") == 0
    ident = sqlite3.connect(db).execute("select id from leads").fetchone()[0]
    assert _run(db, "request-approval", ident, "--action", "export") == 0
    approval = sqlite3.connect(db).execute("select id from approvals").fetchone()[0]
    assert _run(db, "decide", approval, "--approve", "--approver", "alice") == 0
    out = tmp_path/"o.csv"
    assert _run(db, "export", "--approval-id", approval, "--approver", "alice", "--out", str(out)) == 0
    assert out.read_text().count("\n") == 2  # header + one row

# Regression test for: a single --approval-id previously exported every lead in the database.
# Verified here through the real CLI entry point, with a two-lead database.
def test_cli_export_is_scoped_to_the_approved_lead_only(tmp_path):
    db = tmp_path/"x.db"; data = tmp_path/"x.json"
    data.write_text(json.dumps([{"company":"Acme"}, {"company":"Beta"}]))
    _run(db, "import", str(data)); _run(db, "score")
    acme_id = sqlite3.connect(db).execute("select id from leads where company='Acme'").fetchone()[0]
    _run(db, "request-approval", acme_id, "--action", "export")
    approval = sqlite3.connect(db).execute("select id from approvals").fetchone()[0]
    _run(db, "decide", approval, "--approve", "--approver", "alice")
    out = tmp_path/"o.csv"
    assert _run(db, "export", "--approval-id", approval, "--approver", "alice", "--out", str(out)) == 0
    content = out.read_text()
    assert "Acme" in content and "Beta" not in content

# Regression test for: the approval was marked consumed before the CSV file was actually written, so a
# write failure burned a one-time approval with nothing ever reaching disk. Here --out points at a path
# component that is a regular file, forcing a real NotADirectoryError during directory creation.
def test_cli_export_does_not_consume_approval_on_write_failure(tmp_path):
    db = tmp_path/"x.db"; data = tmp_path/"x.json"
    data.write_text(json.dumps([{"company":"Acme"}]))
    _run(db, "import", str(data))
    ident = sqlite3.connect(db).execute("select id from leads").fetchone()[0]
    _run(db, "request-approval", ident, "--action", "export")
    approval = sqlite3.connect(db).execute("select id from approvals").fetchone()[0]
    _run(db, "decide", approval, "--approve", "--approver", "alice")
    blocker = tmp_path/"blocker"; blocker.write_text("not a directory")
    bad_out = blocker/"sub"/"leads.csv"
    assert _run(db, "export", "--approval-id", approval, "--approver", "alice", "--out", str(bad_out)) == 2
    assert sqlite3.connect(db).execute("select consumed_at from approvals where id=?", (approval,)).fetchone()[0] is None
    good_out = tmp_path/"good.csv"
    assert _run(db, "export", "--approval-id", approval, "--approver", "alice", "--out", str(good_out)) == 0
    assert good_out.exists()

# Independent-audit regression test (Gemini review of PR #1): a concurrent consumer winning the race
# right after validation (but before our own consume_export_approvals call) must not leave a CSV file on
# disk next to a reported error -- a failed command must leave no artifact behind, exactly as a failed
# write must not burn the approval (the test above). We simulate the race by patching Store.export (the
# read used inside validation) to sneak in a concurrent consumption of the very approval being exported.
def test_cli_export_leaves_no_file_when_consume_loses_a_race(tmp_path):
    import leadflow.core as core
    db = tmp_path/"x.db"; data = tmp_path/"x.json"
    data.write_text(json.dumps([{"company":"Acme"}]))
    _run(db, "import", str(data))
    ident = sqlite3.connect(db).execute("select id from leads").fetchone()[0]
    _run(db, "request-approval", ident, "--action", "export")
    approval = sqlite3.connect(db).execute("select id from approvals").fetchone()[0]
    _run(db, "decide", approval, "--approve", "--approver", "alice")
    out = tmp_path/"race.csv"
    orig_export = core.Store.export
    def racy_export(self, lead_ids=None):
        result = orig_export(self, lead_ids)
        self.db.execute("UPDATE approvals SET consumed_at=? WHERE id=?", (core.utcnow(), approval))
        self.db.commit()
        return result
    with patch.object(core.Store, "export", racy_export):
        assert _run(db, "export", "--approval-id", approval, "--approver", "alice", "--out", str(out)) == 2
    assert not out.exists(), "a reported export failure must never leave a file on disk"
    # no stray .tmp file left behind either
    assert list(tmp_path.glob(".leadflow-*.tmp")) == []

def test_cli_commands_and_remote_success(tmp_path):
    from leadflow.ai import RemoteJSONProvider, AIResult
    db = tmp_path/"x.db"; data = tmp_path/"x.json"
    data.write_text(json.dumps([{"company":"Acme"}]))
    _run(db, "import", str(data)); _run(db, "score")
    with patch("leadflow.cli.OllamaProvider.classify", return_value=AIResult("WARM","Reason enough.","ollama","m")):
        assert _run(db, "ai-score") == 0
    ident = sqlite3.connect(db).execute("select id from leads").fetchone()[0]
    _run(db, "request-approval", ident, "--action", "export")
    approval = sqlite3.connect(db).execute("select id from approvals").fetchone()[0]
    _run(db, "decide", approval, "--approve", "--approver", "alice")
    assert _run(db, "export", "--approval-id", approval, "--approver", "alice", "--out", str(tmp_path/"o.csv")) == 0
    with patch("leadflow.ai._opener.open") as mocked:
        class Resp:
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def read(self, n=-1): return b'{"tier":"WARM","rationale":"remote result is bounded"}'
        mocked.return_value = Resp()
        lead = __import__("leadflow.core", fromlist=["Lead"]).Lead("A")
        result = RemoteJSONProvider("https://allowed.test","m","k").classify(lead)
        assert result.provider == "remote"


def test_export_preserves_existing_destination_and_approval(tmp_path):
    from leadflow.core import Store
    db = tmp_path/"x.db"
    with sqlite3.connect(db): pass
    s = Store(db)
    ident, _ = s.add({"company":"Acme"})
    approval = s.request_approval(ident,"export")
    s.decide(approval,True,"alice")
    s.close()
    out = tmp_path/"existing.csv"
    out.write_bytes(b"original content")
    assert _run(db,"export","--approval-id",approval,"--approver","alice","--out",str(out)) == 2
    assert out.read_bytes() == b"original content"
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT consumed_at FROM approvals WHERE id=?",(approval,)).fetchone()[0] is None
    assert not list(tmp_path.glob(".leadflow-*.tmp"))
    assert _run(db,"export","--approval-id",approval,"--approver","alice","--out",str(tmp_path/"new.csv")) == 0


def test_export_cleans_temp_on_publish_failure(tmp_path):
    from leadflow.core import Store
    db = tmp_path/"x.db"
    s = Store(db)
    ident, _ = s.add({"company":"Acme"})
    approval = s.request_approval(ident,"export")
    s.decide(approval,True,"alice")
    s.close()
    out = tmp_path/"new.csv"
    with patch("leadflow.cli.os.link",side_effect=OSError("publish failed")):
        assert _run(db,"export","--approval-id",approval,"--approver","alice","--out",str(out)) == 2
    assert not out.exists()
    assert not list(tmp_path.glob(".leadflow-*.tmp"))
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT consumed_at FROM approvals WHERE id=?",(approval,)).fetchone()[0] is None


def test_malformed_ai_tier_is_controlled():
    import pytest
    from leadflow.ai import _validate, AIResponseError
    for tier in ([], {}, None, 1):
        with pytest.raises(AIResponseError):
            _validate({"tier": tier, "rationale": "Valid rationale."}, "ollama", "m")


def test_invalid_company_and_email_types(tmp_path):
    import pytest
    from leadflow.core import validate_lead, ValidationError
    for row in ({"company": None}, {"company": []}, {"company": "Acme", "email": None}):
        with pytest.raises(ValidationError):
            validate_lead(row)


def test_invalid_utf8_import_is_controlled(tmp_path):
    data = tmp_path / "bad.csv"
    data.write_bytes(b"company\n\xff\n")
    assert _run(tmp_path / "x.db", "import", str(data)) == 2
