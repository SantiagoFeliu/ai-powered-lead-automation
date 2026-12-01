import argparse, csv, json, os, sqlite3, sys
from pathlib import Path
from .core import Store, import_file, ValidationError, Lead
from .ai import OllamaProvider, AIProviderError

def main() -> int:
 p=argparse.ArgumentParser(prog='leadflow',description='Local-first lead workflow; external outreach is never performed.'); p.add_argument('--db',default='leadflow.db'); p.add_argument('--debug',action='store_true')
 s=p.add_subparsers(dest='cmd',required=True); a=s.add_parser('import'); a.add_argument('file'); s.add_parser('score'); ai=s.add_parser('ai-score'); ai.add_argument('--model'); ai.add_argument('--timeout',type=float,default=30)
 e=s.add_parser('export'); e.add_argument('--out',default='leads.csv'); e.add_argument('--approval-id',dest='approval_ids',action='append',required=True,help='repeatable: one per lead being exported'); e.add_argument('--approver',required=True)
 r=s.add_parser('request-approval'); r.add_argument('lead_id'); r.add_argument('--action',choices=['export','external_contact'],required=True)
 d=s.add_parser('decide'); d.add_argument('approval_id'); d.add_argument('--approve',action='store_true'); d.add_argument('--approver',required=True); args=p.parse_args()
 try: store=Store(args.db)
 except ValidationError as exc: print(f'error: {exc}',file=sys.stderr); return 2
 try:
  if args.cmd=='import': print(json.dumps(dict(zip(('added','duplicates'),import_file(store,args.file)))))
  elif args.cmd=='score': print(json.dumps({'scored':store.score_all()}))
  elif args.cmd=='ai-score':
   results=[]; provider=OllamaProvider(args.model,timeout=args.timeout)
   for row in store.db.execute('SELECT * FROM leads'):
    result=provider.classify(Lead(row['company'],row['contact_name'],row['email'],row['website'],row['source'])); store.db.execute("UPDATE leads SET ai_tier=?,ai_rationale=?,ai_provider=?,ai_model=?,status='AI_REVIEW' WHERE id=?",(result.tier,result.rationale,result.provider,result.model,row['id'])); store.event(row['id'],'AI_SCORED',result.__dict__,'ai'); results.append(result.__dict__)
   store.db.commit(); print(json.dumps({'provider':'ollama','results':results}))
  elif args.cmd=='export':
   # Read-only validation first: only the leads these specific approvals cover are ever selected.
   rows,approval_ids=store.validate_export_approvals(args.approval_ids,args.approver)
   out=Path(args.out); out.parent.mkdir(parents=True,exist_ok=True); fields=list(rows[0].keys()) if rows else ['id']
   # Write to a temp file in the same directory, then atomically replace the target: a crash or
   # concurrent reader mid-write can never see a truncated/partial CSV at the final path.
   tmp=out.with_name(out.name+f'.{os.getpid()}.tmp')
   with tmp.open('w',newline='',encoding='utf-8') as f: w=csv.DictWriter(f,fieldnames=fields); w.writeheader(); w.writerows(rows)
   os.replace(tmp,out)
   try:
    # Approvals are only burned once the file has actually been written to disk.
    store.consume_export_approvals(approval_ids,args.approver)
   except Exception:
    # The approval was never actually authorized to hit disk this time (it was already consumed or
    # changed concurrently), so a reported failure must not leave an exported file behind either.
    out.unlink(missing_ok=True)
    raise
   print(json.dumps({'exported':len(rows),'path':str(out)}))
  elif args.cmd=='request-approval': print(json.dumps({'approval_id':store.request_approval(args.lead_id,args.action)}))
  else: store.decide(args.approval_id,args.approve,args.approver); print(json.dumps({'approved':args.approve}))
 except (ValidationError,AIProviderError,FileNotFoundError,json.JSONDecodeError,csv.Error,OSError,sqlite3.Error) as exc:
  print(f'error: {exc}',file=sys.stderr)
  if args.debug: raise
  return 2
 finally: store.close()
 return 0
if __name__=='__main__': raise SystemExit(main())
