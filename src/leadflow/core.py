from __future__ import annotations
import csv, hashlib, json, re, sqlite3, uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
ALLOWED_EVENTS = {"IMPORTED", "VALIDATED", "RESEARCHED", "SCORED", "FOLLOW_UP", "EXPORT"}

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
    value = "|".join(x.strip().lower() for x in (company, email, website))
    return hashlib.sha256(value.encode()).hexdigest()

def validate_lead(raw: dict[str, Any]) -> Lead:
    company = str(raw.get("company", "")).strip()
    email = str(raw.get("email", "")).strip().lower()
    if not company: raise ValidationError("company is required")
    if email and not EMAIL.fullmatch(email): raise ValidationError("email is not valid")
    return Lead(company, str(raw.get("contact_name", "")).strip(), email, str(raw.get("website", "")).strip(), str(raw.get("source", "manual")).strip() or "manual")

def score(lead: Lead, research: dict[str, Any] | None = None) -> tuple[str, int]:
    """Transparent baseline scoring; an optional AI adapter may enrich research, never decide outreach."""
    research = research or {}
    points = (25 if lead.website else 0) + (25 if lead.email else 0) + (20 if lead.contact_name else 0)
    points += min(30, int(research.get("fit_points", 0) or 0))
    return ("HOT" if points >= 70 else "WARM" if points >= 40 else "COLD", points)

class Store:
    def __init__(self, path: str | Path):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS leads(id TEXT PRIMARY KEY, company TEXT NOT NULL, contact_name TEXT NOT NULL, email TEXT NOT NULL, website TEXT NOT NULL, source TEXT NOT NULL, fingerprint TEXT NOT NULL UNIQUE, status TEXT NOT NULL DEFAULT NEW, tier TEXT, score INTEGER, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, lead_id TEXT NOT NULL REFERENCES leads(id), type TEXT NOT NULL, detail TEXT NOT NULL, actor TEXT NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS approvals(id TEXT PRIMARY KEY, lead_id TEXT NOT NULL REFERENCES leads(id), action TEXT NOT NULL, approved INTEGER NOT NULL DEFAULT 0, approver TEXT, created_at TEXT NOT NULL, decided_at TEXT);
        """)
        self.db.commit()
    def event(self, lead_id: str, typ: str, detail: dict[str, Any], actor: str="system") -> None:
        if typ not in ALLOWED_EVENTS: raise ValidationError("unsupported event type")
        self.db.execute("INSERT INTO events VALUES(?,?,?,?,?,?)", (str(uuid.uuid4()), lead_id, typ, json.dumps(detail, sort_keys=True), actor, utcnow()))
    def add(self, raw: dict[str, Any], actor: str="operator") -> tuple[str, bool]:
        lead = validate_lead(raw); fp = fingerprint(lead.company, lead.email, lead.website)
        row = self.db.execute("SELECT id FROM leads WHERE fingerprint=?", (fp,)).fetchone()
        if row: return row["id"], False
        ident = str(uuid.uuid4())
        self.db.execute("INSERT INTO leads VALUES(?,?,?,?,?,?,?,?,?,?,?)", (ident, lead.company, lead.contact_name, lead.email, lead.website, lead.source, fp, "NEW", None, None, utcnow()))
        self.event(ident, "IMPORTED", {"source": lead.source}, actor); self.db.commit(); return ident, True
    def score_all(self, actor: str="operator") -> int:
        rows = self.db.execute("SELECT * FROM leads").fetchall()
        for row in rows:
            tier, pts = score(Lead(row["company"], row["contact_name"], row["email"], row["website"], row["source"]))
            self.db.execute("UPDATE leads SET tier=?,score=?,status='REVIEW' WHERE id=?", (tier,pts,row["id"]))
            self.event(row["id"], "SCORED", {"tier":tier,"score":pts}, actor)
        self.db.commit(); return len(rows)
    def request_approval(self, lead_id: str, action: str, actor: str="operator") -> str:
        if action not in {"export", "external_contact"}: raise ValidationError("action is not allowed")
        ident=str(uuid.uuid4()); self.db.execute("INSERT INTO approvals VALUES(?,?,?,?,?,?,?)", (ident,lead_id,action,0,None,utcnow(),None)); self.db.commit(); return ident
    def decide(self, approval_id: str, approved: bool, approver: str) -> None:
        if not approver.strip(): raise ValidationError("approver is required")
        cur=self.db.execute("UPDATE approvals SET approved=?,approver=?,decided_at=? WHERE id=? AND decided_at IS NULL", (int(approved),approver,utcnow(),approval_id))
        if cur.rowcount != 1: raise ValidationError("approval is missing or already decided")
        self.db.commit()
    def export(self) -> list[dict[str, Any]]:
        # Export does not contact anyone; external actions are intentionally not implemented.
        return [dict(r) for r in self.db.execute("SELECT id,company,contact_name,email,website,source,status,tier,score,created_at FROM leads ORDER BY created_at")]
    def close(self): self.db.close()

def import_file(store: Store, path: str | Path, actor: str="operator") -> tuple[int,int]:
    p=Path(path); rows = json.loads(p.read_text()) if p.suffix.lower()==".json" else list(csv.DictReader(p.open(newline="", encoding="utf-8")))
    if not isinstance(rows,list): raise ValidationError("input must be an array or CSV rows")
    added=duplicates=0
    for row in rows:
        _, created=store.add(row, actor); added += created; duplicates += not created
    return added, duplicates
