import argparse, csv, json
from pathlib import Path
from .core import Store, import_file

def main():
 p=argparse.ArgumentParser(prog="leadflow", description="Local-first lead workflow; external outreach is never performed."); p.add_argument("--db",default="leadflow.db")
 s=p.add_subparsers(dest="cmd",required=True); a=s.add_parser("import"); a.add_argument("file"); s.add_parser("score")
 e=s.add_parser("export"); e.add_argument("--out",default="leads.csv"); r=s.add_parser("request-approval"); r.add_argument("lead_id"); r.add_argument("--action",choices=["export","external_contact"],required=True)
 d=s.add_parser("decide"); d.add_argument("approval_id"); d.add_argument("--approve",action="store_true"); d.add_argument("--approver",required=True)
 args=p.parse_args(); store=Store(args.db)
 try:
  if args.cmd=="import": print(json.dumps(dict(zip(("added","duplicates"),import_file(store,args.file)))))
  elif args.cmd=="score": print(json.dumps({"scored":store.score_all()}))
  elif args.cmd=="export":
   rows=store.export(); out=Path(args.out); out.parent.mkdir(parents=True,exist_ok=True)
   with out.open("w",newline="",encoding="utf-8") as f: csv.DictWriter(f,fieldnames=rows[0].keys() if rows else ["id"]).writeheader(); (csv.DictWriter(f,fieldnames=rows[0].keys()).writerows(rows) if rows else None)
   print(json.dumps({"exported":len(rows),"path":str(out)}))
  elif args.cmd=="request-approval": print(json.dumps({"approval_id":store.request_approval(args.lead_id,args.action)}))
  else: store.decide(args.approval_id,args.approve,args.approver); print(json.dumps({"approved":args.approve}))
 finally: store.close()
if __name__ == "__main__": main()
