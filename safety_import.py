import json,re,hashlib,secrets
from core import num,money,qty,now,calculate_import,pdf_pages,FEES,INVOICE
import os
TIN=os.getenv('BLESSING_TIN','').strip()
def setup(db):
 db.executescript('''CREATE TABLE IF NOT EXISTS drafts(id TEXT PRIMARY KEY,ref TEXT,created TEXT,body TEXT,stage TEXT); CREATE TABLE IF NOT EXISTS cancellations(doc INTEGER PRIMARY KEY REFERENCES docs(id),created TEXT,reason TEXT); CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,created TEXT,action TEXT,ref TEXT,note TEXT);''')
 # Backward-compatible migration: keep original document IDs and physical unique keys.
 with db:
  if 'logical_ref' not in [r[1] for r in db.execute('PRAGMA table_info(docs)')]:
   db.execute('ALTER TABLE docs ADD COLUMN logical_ref TEXT')
   for r in db.execute('SELECT id,ref FROM docs').fetchall():
    db.execute('UPDATE docs SET logical_ref=? WHERE id=?',(norm(r['ref']),r['id']))
  if 'import_created' not in [r[1] for r in db.execute('PRAGMA table_info(products)')]:
   db.execute('ALTER TABLE products ADD COLUMN import_created INTEGER NOT NULL DEFAULT 0')
   # Legacy generated SKU convention; only infer for products whose first lot was an import.
   db.execute("""UPDATE products SET import_created=1 WHERE sku='IMP-'||hs||'-'||id AND EXISTS (SELECT 1 FROM lots l WHERE l.product=products.id AND l.doc IS NOT NULL AND l.id=(SELECT MIN(id) FROM lots WHERE product=products.id))""")
  db.execute('CREATE INDEX IF NOT EXISTS docs_logical_ref ON docs(logical_ref)')
  db.execute("""CREATE TRIGGER IF NOT EXISTS active_ref_guard BEFORE INSERT ON docs WHEN EXISTS(SELECT 1 FROM docs d LEFT JOIN cancellations c ON c.doc=d.id WHERE c.doc IS NULL AND COALESCE(d.logical_ref,d.ref)=COALESCE(NEW.logical_ref,NEW.ref)) BEGIN SELECT RAISE(ABORT,'DUPLICATE'); END""")
def norm(ref):return re.sub(r'\s+','',ref)
def stock(s):
 db=s.db
 # A canceled-only auto-created card is archived; zero stock from valid operations is not.
 protected=set()
 for r in db.execute('SELECT body FROM recipes'):
  try:
   inputs,outputs,_=json.loads(r[0]);protected.update(int(x['product']) for x in inputs+outputs)
  except (ValueError,TypeError,KeyError):pass
 out=[]
 for r in s.stock():
  p=dict(r); history=db.execute('SELECT COUNT(*) n,COALESCE(SUM(CASE WHEN c.doc IS NULL THEN 1 ELSE 0 END),0) valid FROM lots l LEFT JOIN cancellations c ON c.doc=l.doc WHERE l.product=?',(p['id'],)).fetchone()
  p['status']='available' if p['q']>0 else ('archived' if p['import_created'] and history['n'] and not history['valid'] and p['id'] not in protected else 'out')
  out.append(p)
 return out
def filtered(s,mode):
 if mode not in ('all','available','out','archived','active'):raise ValueError('Invalid filter')
 return [p for p in stock(s) if mode=='all' or (mode=='active' and p['status']!='archived') or p['status']==mode]
def prior_product(db,ref,r,index):
 # Reuse the exact previous declaration line, not HS alone (different variants can share HS).
 for d in db.execute('SELECT d.meta FROM docs d JOIN cancellations c ON c.doc=d.id WHERE d.logical_ref=? ORDER BY d.id DESC',(norm(ref),)):
  old=json.loads(d[0]).get('approved_rows',[])
  if index>=len(old):continue
  x=old[index]
  if all(str(x.get(k,''))==str(r.get(k,'')) for k in ('hs','name','unit')):
   p=db.execute('SELECT * FROM products WHERE id=?',(x.get('product'),)).fetchone()
   if p:return p
 return None
def audit(db,action,ref,note=''):
 db.execute('INSERT INTO audit(created,action,ref,note) VALUES(?,?,?,?)',(now(),action,ref,note))
def validate_pdf(path,ref,meta,rows):
 pages=pdf_pages(path);f=pages[0]
 def g(k):return f.get(k,'')
 if not TIN:raise ValueError('TIN_NOT_SET')
 if TIN not in re.findall(r'\b\d{9}\b',g('g8code2')+' '+g('g8code1')) or 'BLESSING SHOES' not in g('g8address').upper():raise ValueError('WRONG_COMPANY')
 # ИМ = full import declaration, НД = incomplete one (the goods are already released).
 if not re.fullmatch(r'\d{5}/\d{2}\.\d{2}\.\d{4}/\d+',ref) or g('g1a') not in ('ИМ','НД') or g('g1b')!='40' or g('g22a')!='840':raise ValueError('INVALID_PDF')
 if len(rows)!=int(g('g5')) or sum(num(r['invoice']) for r in rows)!=num(g('g22b')):raise ValueError('TOTAL_MISMATCH')
 totals={}
 for r in rows:
  qty(r['qty'])
  if not re.fullmatch(r'\d{10}',r['hs']) or num(r['rate'])<=0:raise ValueError('INVALID_PDF')
  for x in r['taxes']:
   if x['code'] not in ('20','29',*FEES) or x['status'] not in ('БН','ОО'):raise ValueError('UNKNOWN_TAX')
   k=(x['code'],x['status']=='ОО');totals[k]=totals.get(k,0)+money(x['amount'])
 summary={}
 for i in range(30):
  code=g('paymno'+str(i));amount=g('paymsum'+str(i))
  if code and amount:
   k=(code,bool(g('oo'+str(i))));summary[k]=summary.get(k,0)+money(amount)
 # The printed summary never lists charge 12, so it cannot be cross-checked there.
 unlisted={k for k in totals if k[0]=='12' and k not in summary}
 if not summary or {k:v for k,v in totals.items() if k not in unlisted}!=summary:raise ValueError('TAX_MISMATCH')
 meta.update(tin=TIN,validated=True,sha256=hashlib.sha256(path.read_bytes()).hexdigest())
def invoices(meta,rows):
 supplier=' '.join(re.findall(r'\w+',meta.get('supplier','').upper()))
 return {(supplier,*m.groups()) for r in rows for m in [INVOICE.search(r.get('raw',''))] if m}
def warnings(db,body):
 """Things the reviewer must decide on; none of them blocks the receipt."""
 meta,rows=body['meta'],body['rows'];out=[]
 if meta.get('kind')=='НД':out.append(['W_INCOMPLETE',meta.get('full_due') or '—'])
 other=sum(num(x['amount']) for r in rows for x in r.get('taxes',[]) if x['code']=='12' and x['status']=='БН')
 if other:out.append(['W_FEE12',str(other)])
 mine=invoices(meta,rows);same=[]
 for d in db.execute('SELECT * FROM docs WHERE id NOT IN (SELECT doc FROM cancellations)'):
  m=json.loads(d['meta'])
  if mine&invoices(m,m.get('approved_rows') or []):same.append(d['logical_ref'] or d['ref'])
 for d in db.execute("SELECT ref,body FROM drafts WHERE stage='draft' AND ref<>?",(body['ref'],)):
  b=json.loads(d['body'])
  if mine&invoices(b['meta'],b['rows']):same.append(d['ref'])
 if same:out.append(['W_SAME_INVOICE',', '.join(same)])
 return out
def duplicate(db,ref):
 if db.execute('SELECT 1 FROM docs d LEFT JOIN cancellations c ON c.doc=d.id WHERE c.doc IS NULL AND COALESCE(d.logical_ref,d.ref)=?',(norm(ref),)).fetchone():raise ValueError('DUPLICATE')
def create(db,body):
 body['ref']=norm(body['ref'])
 duplicate(db,body['ref']);existing=db.execute("SELECT body FROM drafts WHERE ref=? AND stage='draft'",(body['ref'],)).fetchone()
 if existing:
  old=json.loads(existing['body'])
  if old['meta']['sha256']!=body['meta']['sha256']:raise ValueError('DUPLICATE_DRAFT')
  return old
 ident=secrets.token_hex(16);body['draft_id']=ident
 with db:
  db.execute('INSERT INTO drafts VALUES(?,?,?,?,?)',(ident,body['ref'],now(),json.dumps(body,ensure_ascii=False),'draft'));audit(db,'draft_created',body['ref'])
 return body
def get(db,ident):
 r=db.execute('SELECT * FROM drafts WHERE id=?',(ident,)).fetchone()
 if not r or r['stage']!='draft':raise ValueError('INVALID_DRAFT')
 return json.loads(r['body'])
def cancel(s,doc,reason):
 db=s.db
 if not reason.strip():raise ValueError('REASON_REQUIRED')
 with db:
  d=db.execute('SELECT * FROM docs WHERE id=?',(doc,)).fetchone()
  if not d or db.execute('SELECT 1 FROM cancellations WHERE doc=?',(doc,)).fetchone():raise ValueError('INVALID_DRAFT')
  lots=db.execute('SELECT * FROM lots WHERE doc=?',(doc,)).fetchall()
  if not lots:raise ValueError('INVALID_DRAFT')
  for l in lots:
   # A cancelled sale puts the goods back, so compare with what was received.
   if tuple(db.execute('SELECT q,value FROM movements WHERE lot=? ORDER BY id',(l['id'],)).fetchone())!=(l['q'],l['value']):raise ValueError('USED_STOCK')
  op=s.op('receipt_cancel',(d['logical_ref'] or d['ref'])+' | '+reason)
  for l in lots:
   db.execute('INSERT INTO movements(op,lot,q,value) VALUES(?,?,?,?)',(op,l['id'],-l['q'],-l['value']));db.execute('UPDATE lots SET q=0,value=0 WHERE id=?',(l['id'],))
  db.execute('INSERT INTO cancellations VALUES(?,?,?)',(doc,now(),reason));audit(db,'receipt_cancel',d['logical_ref'] or d['ref'],reason)
