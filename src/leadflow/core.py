from __future__ import annotations
import csv, hashlib, json, re, sqlite3, uuid, os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
ALLOWED_EVENTS = {"IMPORTED", "VALIDATED", "RESEARCHED", "SCORED", "AI_SCORED", "APPROVAL_REQUESTED", "APPROVAL_DECIDED", "EXPORT", "ERROR"}
MAX_IMPORT_BYTES = 2_000_000
MAX_ROWS = 10_000
REQUIRED_HEADERS = {"company"}
CSV_FORMULA = re.compile(r"^[=+@-]")
EXPORT_FIELDS = ["id","company","contact_name","email","website","source","status","tier","score","deterministic_tier","deterministic_score","ai_tier","ai_rationale","ai_provider","ai_model","created_at"]

class ValidationError(ValueError): pass

@dataclass(frozen=True)
class Lead:
    company: str
    contact_name: str = ""
    email: str = ""
    website: str = ""
    source: str = "manual"

def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()

def fingerprint(company: str, email: str, website: str) -> str:
    # Length-prefixed encoding prevents delimiter collision (e.g. a|b,c vs a,b|c).
    value = "".join(f"{len(x.strip().casefold())}:{x.strip().casefold()}" for x in (company, email, website))
    return hashlib.sha256(value.encode()).hexdigest()

def validate_lead(raw: dict[str, Any]) -> Lead:
    company = raw.get("company", "")
    email = raw.get("email", "")
    if not isinstance(company, str) or not isinstance(email, str): raise ValidationError("company and email must be text")
    company = company.strip()
    email = email.strip().lower()
    if not company: raise ValidationError("company is required")
    if email and not EMAIL.fullmatch(email): raise ValidationError("email is not valid")
    contact = raw.get("contact_name", ""); website = raw.get("website", ""); source = raw.get("source", "manual")
    if any(not isinstance(x, (str, int, float)) for x in (contact, website, source)): raise ValidationError("fields must be scalar text")
    return Lead(company, str(contact).strip(), email, str(website).strip(), str(source).strip() or "manual")

def score(lead: Lead, research: dict[str, Any] | None = None) -> tuple[str, int]:
    """Transparent baseline scoring; an optional AI adapter may enrich research, never decide outreach.
    Weights: website 15, email 10, contact name 10, authorized fit evidence up to 30, authorized intent
    evidence up to 35 (both research-derived; absent by default, so a bare import without research never
    exceeds 35 points and is always COLD until enriched or genuinely qualified)."""
    research = research or {}
    points = (15 if lead.website else 0) + (10 if lead.email else 0) + (10 if lead.contact_name else 0)
    points += min(30, max(0, int(research.get("fit_points", 0) or 0)))
    points += min(35, max(0, int(research.get("intent_points", 0) or 0)))
    return ("HOT" if points >= 70 else "WARM" if points >= 40 else "COLD", points)

def _csv_safe(value: Any) -> Any:
    # Neutralize spreadsheet formula injection at the export boundary only; stored values are untouched.
    if isinstance(value, str) and CSV_FORMULA.match(value.lstrip(" \t")): return "'" + value
    return value

class Store:
    def __init__(self, path: str | Path):
        try:
            self.db = sqlite3.connect(path)
        except sqlite3.Error as exc:
            raise ValidationError(f"cannot open database: {exc}") from exc
        self.db.row_factory = sqlite3.Row
        try:
            self.db.executescript("""
            PRAGMA foreign_keys=ON;
            CREATE TABLE IF NOT EXISTS leads(id TEXT PRIMARY KEY, company TEXT NOT NULL, contact_name TEXT NOT NULL, email TEXT NOT NULL, website TEXT NOT NULL, source TEXT NOT NULL, fingerprint TEXT NOT NULL UNIQUE, status TEXT NOT NULL DEFAULT 'NEW', tier TEXT, score INTEGER, deterministic_tier TEXT, deterministic_score INTEGER, ai_tier TEXT, ai_rationale TEXT, ai_provider TEXT, ai_model TEXT, created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, lead_id TEXT NOT NULL REFERENCES leads(id), type TEXT NOT NULL, detail TEXT NOT NULL, actor TEXT NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS approvals(id TEXT PRIMARY KEY, lead_id TEXT NOT NULL REFERENCES leads(id), action TEXT NOT NULL, approved INTEGER NOT NULL DEFAULT 0, approver TEXT, scope TEXT NOT NULL DEFAULT 'internal', expires_at TEXT NOT NULL, consumed_at TEXT, created_at TEXT NOT NULL, decided_at TEXT);
            """)
            self.db.execute("PRAGMA busy_timeout=5000")
            self.db.execute("PRAGMA journal_mode=WAL")
            # Migrate databases created by v0.2.0 / v0.2.1 without losing existing rows. Only "duplicate
            # column name" is an expected, ignorable outcome (column already added by a previous run);
            # any other OperationalError (disk I/O, a locked file, corruption) must not be swallowed.
            for col, typ in [("deterministic_tier","TEXT"),("deterministic_score","INTEGER"),("ai_tier","TEXT"),("ai_rationale","TEXT"),("ai_provider","TEXT"),("ai_model","TEXT")]:
                try: self.db.execute(f"ALTER TABLE leads ADD COLUMN {col} {typ}")
                except sqlite3.OperationalError as exc:
                    if "duplicate column name" not in str(exc): raise
            for col, typ in [("scope","TEXT NOT NULL DEFAULT 'internal'"),("expires_at","TEXT"),("consumed_at","TEXT")]:
                try: self.db.execute(f"ALTER TABLE approvals ADD COLUMN {col} {typ}")
                except sqlite3.OperationalError as exc:
                    if "duplicate column name" not in str(exc): raise
            # v0.2.0/v0.2.1 approvals had no expiry. Backfill relative to *now* (not created_at, which may
            # be long past) so a pending approval isn't instantly re-expired by the very migration meant
            # to unlock it; this grants one more day to decide, starting from the upgrade.
            self.db.execute("UPDATE approvals SET expires_at=datetime('now','+1 day') WHERE expires_at IS NULL")
            self.db.commit()
        except sqlite3.Error as exc:
            self.db.close()
            raise ValidationError(f"cannot initialize database schema: {exc}") from exc

    def event(self, lead_id: str, typ: str, detail: dict[str, Any], actor: str="system") -> None:
        if typ not in ALLOWED_EVENTS: raise ValidationError("unsupported event type")
        self.db.execute("INSERT INTO events VALUES(?,?,?,?,?,?)", (str(uuid.uuid4()), lead_id, typ, json.dumps(detail, sort_keys=True), actor, utcnow()))

    def add(self, raw: dict[str, Any], actor: str="operator", commit: bool=True) -> tuple[str, bool]:
        lead = validate_lead(raw); fp = fingerprint(lead.company, lead.email, lead.website)
        row = self.db.execute("SELECT id FROM leads WHERE fingerprint=?", (fp,)).fetchone()
        if row: return row["id"], False
        ident = str(uuid.uuid4())
        self.db.execute("INSERT INTO leads(id,company,contact_name,email,website,source,fingerprint,status,created_at) VALUES(?,?,?,?,?,?,?,?,?)", (ident, lead.company, lead.contact_name, lead.email, lead.website, lead.source, fp, "NEW", utcnow()))
        self.event(ident, "IMPORTED", {"source": lead.source}, actor)
        if commit: self.db.commit()
        return ident, True

    def score_all(self, actor: str="operator") -> int:
        rows = self.db.execute("SELECT * FROM leads").fetchall()
        for row in rows:
            tier, pts = score(Lead(row["company"], row["contact_name"], row["email"], row["website"], row["source"]))
            self.db.execute("UPDATE leads SET deterministic_tier=?,deterministic_score=?,tier=?,score=?,status='REVIEW' WHERE id=?", (tier,pts,tier,pts,row["id"]))
            self.event(row["id"], "SCORED", {"tier":tier,"score":pts,"method":"deterministic"}, actor)
        self.db.commit(); return len(rows)

    def request_approval(self, lead_id: str, action: str, actor: str="operator", scope: str="internal", ttl_seconds: int=3600) -> str:
        if action not in {"export", "external_contact"}: raise ValidationError("action is not allowed")
        if scope not in {"internal", "downstream"} or ttl_seconds <= 0 or ttl_seconds > 86400: raise ValidationError("invalid approval scope or expiry")
        if not self.db.execute("SELECT 1 FROM leads WHERE id=?", (lead_id,)).fetchone(): raise ValidationError("lead does not exist")
        ident=str(uuid.uuid4()); now=datetime.now(timezone.utc); exp=(now+timedelta(seconds=ttl_seconds)).isoformat()
        self.db.execute("INSERT INTO approvals(id,lead_id,action,approved,approver,scope,expires_at,created_at) VALUES(?,?,?,?,?,?,?,?)", (ident,lead_id,action,0,None,scope,exp,now.isoformat()))
        self.event(lead_id,"APPROVAL_REQUESTED",{"approval_id":ident,"action":action,"scope":scope},actor); self.db.commit(); return ident

    def decide(self, approval_id: str, approved: bool, approver: str) -> None:
        if not approver.strip(): raise ValidationError("approver is required")
        cur=self.db.execute("UPDATE approvals SET approved=?,approver=?,decided_at=? WHERE id=? AND decided_at IS NULL AND datetime(expires_at)>datetime('now')", (int(approved),approver,utcnow(),approval_id))
        if cur.rowcount != 1: raise ValidationError("approval is missing, expired, or already decided")
        row=self.db.execute("SELECT lead_id FROM approvals WHERE id=?",(approval_id,)).fetchone()
        self.event(row["lead_id"],"APPROVAL_DECIDED",{"approval_id":approval_id,"approved":approved},approver); self.db.commit()

    def export(self, lead_ids: list[str] | None = None) -> list[dict[str, Any]]:
        # Export does not contact anyone; external actions are intentionally not implemented.
        # lead_ids=None returns every lead (used internally once an approval set has been validated
        # against the exact leads it covers); callers must never pass an unvalidated lead_ids list.
        query = f"SELECT {','.join(EXPORT_FIELDS)} FROM leads"
        params: tuple[Any, ...] = ()
        if lead_ids is not None:
            if not lead_ids: return []
            query += f" WHERE id IN ({','.join('?' * len(lead_ids))})"
            params = tuple(lead_ids)
        query += " ORDER BY created_at"
        rows = [dict(r) for r in self.db.execute(query, params)]
        for row in rows:
            for key, value in row.items(): row[key] = _csv_safe(value)
        return rows

    def validate_export_approvals(self, approval_ids: list[str], approver: str) -> tuple[list[dict[str, Any]], list[str]]:
        """Read-only: checks every approval id authorizes this approver to export exactly its own lead,
        and returns ONLY the leads those approvals cover (never the whole table). Does not mutate state,
        so a caller can write the export file first and consume the approvals only once that succeeds."""
        if not approval_ids: raise ValidationError("at least one approval id is required")
        lead_ids: list[str] = []
        for aid in approval_ids:
            row = self.db.execute(
                "SELECT lead_id FROM approvals WHERE id=? AND action='export' AND approved=1 AND approver=? AND consumed_at IS NULL AND datetime(expires_at)>datetime('now')",
                (aid, approver)).fetchone()
            if not row: raise ValidationError(f"export approval {aid} missing, expired, not approved for this approver, or already consumed")
            lead_ids.append(row["lead_id"])
        if len(set(lead_ids)) != len(lead_ids): raise ValidationError("the same lead is covered by more than one approval in this request")
        return self.export(lead_ids), approval_ids

    def consume_export_approvals(self, approval_ids: list[str], approver: str) -> None:
        """Marks approvals consumed. Call this ONLY after the export has actually been written; an export
        that fails to reach disk must never burn the one-time approval. Re-checks the same conditions
        validate_export_approvals checked (action, approved, approver, expiry) rather than trusting that
        nothing changed in between -- so a race against a decision reversal or expiry can't slip through.
        Nothing is committed until every approval in the batch succeeds: if any fails, every change made
        so far in this call is rolled back, so a partial batch never leaves some approvals consumed and
        others not."""
        now = utcnow()
        try:
            for aid in approval_ids:
                cur = self.db.execute(
                    "UPDATE approvals SET consumed_at=? WHERE id=? AND approver=? AND action='export' AND approved=1 AND consumed_at IS NULL AND datetime(expires_at)>datetime('now')",
                    (now, aid, approver))
                if cur.rowcount != 1: raise ValidationError(f"approval {aid} was already consumed, expired, or changed concurrently")
                row = self.db.execute("SELECT lead_id FROM approvals WHERE id=?", (aid,)).fetchone()
                self.event(row["lead_id"], "EXPORT", {"approval_id": aid}, approver)
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

    def close(self):
        try: self.db.close()
        except sqlite3.Error: pass

def import_file(store: Store, path: str | Path, actor: str="operator") -> tuple[int,int]:
    p=Path(path)
    try:
        size = p.stat().st_size
    except OSError as exc:
        raise ValidationError(f"cannot read input file: {exc}") from exc
    if size > MAX_IMPORT_BYTES: raise ValidationError("input exceeds size limit")
    if p.suffix.lower()==".json": rows = json.loads(p.read_text(encoding="utf-8"))
    else:
        with p.open(newline="", encoding="utf-8-sig") as fh:
            reader=csv.DictReader(fh)
            if not reader.fieldnames or not REQUIRED_HEADERS.issubset(set(reader.fieldnames)): raise ValidationError("CSV must include company header")
            rows=list(reader)
    if not isinstance(rows,list) or len(rows)>MAX_ROWS: raise ValidationError("input must be a bounded array or CSV rows")
    if any(not isinstance(row,dict) for row in rows): raise ValidationError("each record must be an object")
    added=duplicates=0
    try:
        with store.db:
            for row in rows:
                _, created=store.add(row, actor, commit=False); added += created; duplicates += not created
    except (sqlite3.Error, ValidationError):
        store.db.rollback(); raise
    return added, duplicates
