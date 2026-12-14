from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path
import os,json,base64,tempfile,webbrowser,threading,io,secrets
from core import Store,read_pdf,num,calculate_import
import safety_import as guard
import finance
import analytics
import performance
import supply
import logistics
ROOT=Path(os.getenv('LOCALAPPDATA',str(Path.home())))/'BlessingShoes'; ROOT.mkdir(parents=True,exist_ok=True)
HERE=Path(__file__).resolve().parent
TOKEN=secrets.token_hex(24)
class Handler(BaseHTTPRequestHandler):
 def send(self,data,typ='application/json',status=200,filename=None):
  if not isinstance(data,bytes):data=json.dumps(data,ensure_ascii=False).encode()
  self.send_response(status);self.send_header('Content-Type',typ);self.send_header('Content-Length',str(len(data)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Content-Security-Policy',"default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'")
  if filename:self.send_header('Content-Disposition',f'attachment; filename="{filename}"')
  self.end_headers();self.wfile.write(data)
 def do_GET(self):
  files={'/':'index.html','/ui.js':'ui.js','/supply_ui.js':'supply_ui.js','/logistics_ui.js':'logistics_ui.js','/finance_ui.js':'finance_ui.js','/style.css':'style.css','/translations.json':'translations.json'}
  if self.path in files:
   f=files[self.path];data=(HERE/f).read_bytes();self.send(data,{'html':'text/html; charset=utf-8','js':'application/javascript','css':'text/css','json':'application/json'}[f.split('.')[-1]]);return
  if self.path=='/token':self.send({'token':TOKEN});return
  self.send({},status=404)
 def do_POST(self):
  if self.headers.get('X-Token')!=TOKEN or self.headers.get('Origin') not in (None,f'http://127.0.0.1:{self.server.server_port}'):self.send({'error':'Forbidden'},status=403);return
  s=None
  try:
   n=int(self.headers.get('Content-Length',0));assert 0<n<50_000_000,'File too large';a=json.loads(self.rfile.read(n));s=Store(ROOT/'warehouse.sqlite3');db=s.db;guard.setup(db);k=self.path[5:]
   if k.startswith('logistics_'):result=logistics.action(db,k,a)
   elif k.startswith('supply_'):result=supply.action(db,k,a)
   elif k.startswith('bank_'):
    finance.setup(db);analytics.setup(db);performance.setup(db)
    if k=='bank_export':self.send(analytics.export(db,a),'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',filename='bank_transactions.xlsx');return
    if k=='bank_performance':result=performance.report(db,a)
    elif k=='bank_reconciliation':result=performance.reconcile(db)
    elif k=='bank_link':result=performance.link(db,a)
    else:result=analytics.action(db,k,a)
   elif k=='state':
    result=dict(stock=guard.stock(s),ops=[dict(r) for r in db.execute('SELECT * FROM ops ORDER BY id DESC')],docs=[{**dict(r),'ref':r['logical_ref'] or r['ref']} for r in db.execute('SELECT * FROM docs ORDER BY id DESC')],recipes=[dict(r) for r in db.execute('SELECT * FROM recipes ORDER BY name')],path=str(ROOT),drafts=[dict(r) for r in db.execute("SELECT id,ref,created FROM drafts WHERE stage='draft' ORDER BY created DESC")],cancellations=[dict(r) for r in db.execute("SELECT * FROM cancellations")],audit=[dict(r) for r in db.execute("SELECT * FROM audit ORDER BY id DESC")])
   elif k=='product':result=s.product(*(a[x] for x in ['sku','name','hs','unit']))
   elif k=='sale':result=s.sale(a['product'],a['qty'],a['revenue'],a['note'])
   elif k=='process':result=s.process(a['name'],a['inputs'],a['outputs'],a['extra'])
   elif k=='recipe':
    if not a['name'].strip():raise ValueError('Name required')
    with db:db.execute('INSERT OR REPLACE INTO recipes VALUES(?,?)',(a['name'],json.dumps([a['inputs'],a['outputs'],a['extra']])))
    result=True
   elif k=='calculate':result=calculate_import(a['rows'],a.get('extra','0'),a.get('include_vat',False))
   elif k=='draft_load':result=guard.get(db,a['id'])
   elif k=='draft_delete':
    b=guard.get(db,a['id'])
    with db:db.execute("UPDATE drafts SET stage='discarded' WHERE id=?",(a['id'],));guard.audit(db,'draft_deleted',b['ref'])
    result=True
   elif k=='cancel_receipt':guard.cancel(s,a['id'],a['reason']);result=True
   elif k=='receipt':
    if a.get('reviewed') is not True:raise ValueError('REVIEW_REQUIRED')
    if a.get('draft_id'):
     b=guard.get(db,a['draft_id']);b['meta'].update(extra=a.get('meta',{}).get('extra','0'),include_vat=a.get('meta',{}).get('include_vat',False));a=b
    elif a.get('meta',{}).get('validated') or any('invoice' in r for r in a['rows']):raise ValueError('INVALID_DRAFT')
    guard.duplicate(db,a['ref'])
    a['rows']=calculate_import(a['rows'],a.get('meta',{}).get('extra','0'),a.get('meta',{}).get('include_vat',False))
    rows=[]
    with db:
     for index,r in enumerate(a['rows']):
      if not r.get('product'):
       previous=guard.prior_product(db,a['ref'],r,index) if a.get('draft_id') else None
       if previous:r['product']=previous['id']
      if not r.get('product'):
       sku=r.get('sku') or 'IMP-'+r['hs']+'-'+str(db.execute('SELECT COALESCE(MAX(id),0)+1 FROM products').fetchone()[0]);p=db.execute('SELECT * FROM products WHERE sku=?',(sku,)).fetchone()
       if p and (p['unit']!=r['unit'] or p['hs']!=r['hs']):raise ValueError('SKU/unit/HS mismatch')
       r['product']=p['id'] if p else db.execute('INSERT INTO products(sku,name,hs,unit,import_created) VALUES(?,?,?,?,?)',(sku,r['name'],r['hs'],r['unit'],int(bool(a.get('draft_id'))))).lastrowid
      rows.append(r)
     s.receipt(rows,a['ref'],{**a.get('meta',{}),'approved_rows':rows})
     if a.get('draft_id'):db.execute("UPDATE drafts SET stage='approved' WHERE id=?",(a['draft_id'],))
     guard.audit(db,'receipt_approved',a['ref'])
    result=True
   elif k=='pdf':
    with tempfile.TemporaryDirectory() as d:
     p=Path(d)/'document.pdf';p.write_bytes(base64.b64decode(a['data']));ref,meta,rows=read_pdf(p);meta['source']=a['name'];guard.validate_pdf(p,ref,meta,rows);result=guard.create(db,dict(ref=ref,meta=meta,rows=rows))
   elif k=='xlsx':
    from openpyxl import load_workbook
    w=load_workbook(io.BytesIO(base64.b64decode(a['data'])),read_only=True,data_only=True);it=w.active.values;h=list(next(it));keys=['sku','name','hs','unit','qty','cost_uzs'];idx=[h.index(x) for x in keys];rows=[]
    for line in it:
     if not any(v is not None for v in line):continue
     sku,name,hs,unit,q,c=[line[i] for i in idx]
     if not all(x is not None and str(x).strip() for x in [sku,name,unit]):raise ValueError('SKU, name, unit required')
     rows.append(dict(sku=str(sku),name=str(name),hs=str(hs or ''),unit=str(unit),qty=str(num(q)),cost=str(num(c))))
    w.close();result=dict(ref='',meta={'source':a['name']},rows=rows)
   elif k in ('export','template'):
    from openpyxl import Workbook
    w=Workbook();w.active.append(['sku','name','hs','unit','qty','cost_uzs']);
    if k=='export':
     w.active.cell(1,7,'status')
     for r in guard.filtered(s,a.get('filter','active')):w.active.append([r['sku'],r['name'],r['hs'],r['unit'],r['q']/1e6,r['value']/100,r['status']])
    b=io.BytesIO();w.save(b);self.send(b.getvalue(),'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',filename=k+'.xlsx');return
   elif k=='backup':
    with tempfile.TemporaryDirectory() as d:
     p=Path(d)/'backup.sqlite3';s.backup(p);self.send(p.read_bytes(),'application/octet-stream',filename='BlessingShoes-backup.sqlite3');return
   elif k=='details':result=[dict(r) for r in db.execute('SELECT p.name,m.q,m.value FROM movements m JOIN lots l ON l.id=m.lot JOIN products p ON p.id=l.product WHERE m.op=?',(a['id'],))]
   else:raise ValueError('Unknown action')
   self.send({'data':result})
  except Exception as e:self.send({'error':str(e)},status=400)
  finally:
   if s:s.db.close()
if __name__=='__main__':
 # Preserve a pre-migration copy of the existing database, once per upgrade.
 dbpath=ROOT/'warehouse.sqlite3'; backup=ROOT/'before_v4_1.sqlite3'
 if dbpath.exists() and not backup.exists():
  store=Store(dbpath)
  try:store.backup(backup)
  finally:store.db.close()
 server=HTTPServer(('127.0.0.1',8775),Handler);url=f'http://127.0.0.1:{server.server_port}';print('BLESSING SHOES V4.1 | '+url,flush=True);threading.Timer(.5,lambda:webbrowser.open(url)).start();server.serve_forever()
