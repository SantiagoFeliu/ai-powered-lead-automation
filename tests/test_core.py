import csv
from leadflow.core import Store, ValidationError, import_file, score, Lead

def test_validation_dedupe_score_and_audit(tmp_path):
 s=Store(tmp_path/"x.db"); lead={"company":"Acme","email":"a@example.test","website":"https://acme.example.test","contact_name":"Ana"}
 ident, made=s.add(lead); assert made; assert s.add(lead)[1] is False
 assert s.score_all()==1; row=s.export()[0]; assert row["tier"]=="HOT" and row["score"]==70
 events=s.db.execute("select type from events").fetchall(); assert [x[0] for x in events]==["IMPORTED","SCORED"]

def test_human_approval_is_one_time(tmp_path):
 s=Store(tmp_path/"x.db"); ident,_=s.add({"company":"Acme"}); approval=s.request_approval(ident,"export"); s.decide(approval,True,"reviewer")
 try: s.decide(approval,True,"reviewer"); assert False
 except ValidationError: assert True

def test_rejects_bad_email(tmp_path):
 s=Store(tmp_path/"x.db")
 try: s.add({"company":"Acme","email":"bad"}); assert False
 except ValidationError: assert True
