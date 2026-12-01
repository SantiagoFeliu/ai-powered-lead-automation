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
