from __future__ import annotations
import csv, hashlib, json, re, sqlite3, uuid, os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
ALLOWED_EVENTS = {"IMPORTED", "VALIDATED", "RESEARCHED", "SCORED", "AI_SCORED", "APPROVAL_REQUESTED", "APPROVAL_DECIDED", "EXPORT", "ERROR"}
MAX_IMPORT_BYTES = 2_000_000
MAX_ROWS = 10_000
REQUIRED_HEADERS = {"company"}
CSV_FORMULA = re.compile(r"^[=+@-]")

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
    company = str(raw.get("company", "")).strip()
    email = str(raw.get("email", "")).strip().lower()
    if not company: raise ValidationError("company is required")
    if email and not EMAIL.fullmatch(email): raise ValidationError("email is not valid")
    contact = raw.get("contact_name", ""); website = raw.get("website", ""); source = raw.get("source", "manual")
    if any(not isinstance(x, (str, int, float)) for x in (contact, website, source)): raise ValidationError("fields must be scalar text")
    return Lead(company, str(contact).strip(), email, str(website).strip(), str(source).strip() or "manual")

def score(lead: Lead, research: dict[str, Any] | None = None) -> tuple[str, int]:
    """Transparent baseline scoring; an optional AI adapter may enrich research, never decide outreach."""
    research = research or {}
    points = (15 if lead.website else 0) + (10 if lead.email else 0) + (10 if lead.contact_name else 0)
    points += min(30, max(0, int(research.get("fit_points", 0) or 0)))
    points += min(35, max(0, int(research.get("intent_points", 0) or 0)))
    return ("HOT" if points >= 70 else "WARM" if points >= 40 else "COLD", points)

class Store:
    def __init__(self, path: str | Path):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS leads(id TEXT PRIMARY KEY, company TEXT NOT NULL, contact_name TEXT NOT NULL, email TEXT NOT NULL, website TEXT NOT NULL, source TEXT NOT NULL, fingerprint TEXT NOT NULL UNIQUE, status TEXT NOT NULL DEFAULT 'NEW', tier TEXT, score INTEGER, deterministic_tier TEXT, deterministic_score INTEGER, ai_tier TEXT, ai_rationale TEXT, ai_provider TEXT, ai_model TEXT, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, lead_id TEXT NOT NULL REFERENCES leads(id), type TEXT NOT NULL, detail TEXT NOT NULL, actor TEXT NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS approvals(id TEXT PRIMARY KEY, lead_id TEXT NOT NULL REFERENCES leads(id), action TEXT NOT NULL, approved INTEGER NOT NULL DEFAULT 0, approver TEXT, scope TEXT NOT NULL DEFAULT 'internal', expires_at TEXT NOT NULL, consumed_at TEXT, created_at TEXT NOT NULL, decided_at TEXT);
        """)
        self.db.execute("PRAGMA busy_timeout=5000")
        self.db.execute("PRAGMA journal_mode=WAL")
        # Migrate databases created by v0.2.0.
        for col, typ in [("deterministic_tier","TEXT"),("deterministic_score","INTEGER"),("ai_tier","TEXT"),("ai_rationale","TEXT"),("ai_provider","TEXT"),("ai_model","TEXT")]:
            try: self.db.execute(f"ALTER TABLE leads ADD COLUMN {col} {typ}")
            except sqlite3.OperationalError: pass
        for col, typ in [("scope","TEXT NOT NULL DEFAULT 'internal'"),("expires_at","TEXT"),("consumed_at","TEXT")]:
            try: self.db.execute(f"ALTER TABLE approvals ADD COLUMN {col} {typ}")
            except sqlite3.OperationalError: pass
        self.db.commit()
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
        from datetime import timedelta
        ident=str(uuid.uuid4()); now=datetime.now(timezone.utc); exp=(now+timedelta(seconds=ttl_seconds)).isoformat()
        self.db.execute("INSERT INTO approvals(id,lead_id,action,approved,approver,scope,expires_at,created_at) VALUES(?,?,?,?,?,?,?,?)", (ident,lead_id,action,0,None,scope,exp,now.isoformat())); self.event(lead_id,"APPROVAL_REQUESTED",{"approval_id":ident,"action":action,"scope":scope},actor); self.db.commit(); return ident
    def decide(self, approval_id: str, approved: bool, approver: str) -> None:
        if not approver.strip(): raise ValidationError("approver is required")
        cur=self.db.execute("UPDATE approvals SET approved=?,approver=?,decided_at=? WHERE id=? AND decided_at IS NULL AND datetime(expires_at)>datetime('now')", (int(approved),approver,utcnow(),approval_id))
        if cur.rowcount != 1: raise ValidationError("approval is missing or already decided")
        row=self.db.execute("SELECT lead_id FROM approvals WHERE id=?",(approval_id,)).fetchone(); self.event(row["lead_id"],"APPROVAL_DECIDED",{"approval_id":approval_id,"approved":approved},approver); self.db.commit()
    def export(self) -> list[dict[str, Any]]:
        # Export does not contact anyone; external actions are intentionally not implemented.
        rows=[dict(r) for r in self.db.execute("SELECT id,company,contact_name,email,website,source,status,tier,score,deterministic_tier,deterministic_score,ai_tier,ai_rationale,ai_provider,ai_model,created_at FROM leads ORDER BY created_at")]
        # Spreadsheet-safe representation at the export boundary; stored values remain unchanged.
        for row in rows:
            for key, value in row.items():
                if isinstance(value, str) and CSV_FORMULA.match(value): row[key]="'"+value
        return rows
    def export_authorized(self, approval_id: str, approver: str) -> list[dict[str, Any]]:
        row=self.db.execute("SELECT * FROM approvals WHERE id=? AND action='export' AND approved=1 AND approver=? AND consumed_at IS NULL AND datetime(expires_at)>datetime('now')",(approval_id,approver)).fetchone()
        if not row: raise ValidationError("export approval missing, expired, scope-invalid, or already consumed")
        rows=self.export(); self.db.execute("UPDATE approvals SET consumed_at=? WHERE id=? AND consumed_at IS NULL",(utcnow(),approval_id)); self.event(row["lead_id"],"EXPORT",{"approval_id":approval_id,"count":len(rows)},approver); self.db.commit(); return rows
    def close(self):
        try: self.db.close()
        except sqlite3.Error: pass

def import_file(store: Store, path: str | Path, actor: str="operator") -> tuple[int,int]:
    p=Path(path)
    if p.stat().st_size > MAX_IMPORT_BYTES: raise ValidationError("input exceeds size limit")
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
