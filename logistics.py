import json,re
from decimal import Decimal as D
from core import now
import supply, safety_import as guard

def setup(db):
 supply.setup(db)
 db.executescript('''CREATE TABLE IF NOT EXISTS logistics_links(doc INTEGER PRIMARY KEY REFERENCES docs(id), invoice INTEGER NOT NULL REFERENCES supply_invoices(id), created TEXT NOT NULL); CREATE TABLE IF NOT EXISTS logistics_transit(invoice INTEGER PRIMARY KEY REFERENCES supply_invoices(id), transit INTEGER NOT NULL CHECK(transit IN (0,1)));''')
def identity(p,m):
 if not m.get('validated') or m.get('tin')!=guard.TIN:return False
 if supply.key(p)[0]!=' '.join(re.findall(r'\w+',m.get('supplier','').upper())):return False
 rows=m.get('approved_rows',[])
 date='.'.join(reversed(p['date'].split('-')))
 return bool(rows) and all(r.get('invoice_ref','').upper()==p['ref'].upper() and re.search(r'ИНВ\s*№\s*'+re.escape(p['ref'])+r'\s+от\s+'+re.escape(date)+r'(?!\d)',r.get('raw',''),re.I) for r in rows)
def compare(p,docs):
 groups={}
 def add(r,side):
  k=(r['hs'],r['unit']);g=groups.setdefault(k,dict(hs=k[0],unit=k[1],iq=D(0),dq=D(0),iv=D(0),dv=D(0),inet=D(0),igross=D(0),dnet=D(0),dgross=D(0),weights=True))
  g[side+'q']+=D(r['qty']);g[side+'v']+=D(r['amount'] if side=='i' else r['invoice'])
  if side=='i':g['inet']+=D(r['net']);g['igross']+=D(r['gross'])
  elif r.get('net') not in (None,'') and r.get('gross') not in (None,''):g['dnet']+=D(r['net']);g['dgross']+=D(r['gross'])
  else:g['weights']=False
 for r in p['rows']:add(r,'i')
 for doc in docs:
  for r in doc['meta']['approved_rows']:add(r,'d')
 return [{k:str(v) if isinstance(v,D) else v for k,v in g.items()} for g in groups.values()]
def action(db,k,a):
 setup(db)
 invoices=supply.action(db,'supply_state',{})
 docs=[dict(id=r['id'],ref=r['logical_ref'] or r['ref'],meta=json.loads(r['meta']),owner=r['owner']) for r in db.execute('SELECT d.*,l.invoice owner FROM docs d LEFT JOIN logistics_links l ON l.doc=d.id LEFT JOIN cancellations c ON c.doc=d.id WHERE c.doc IS NULL')]
 def get():
  p=next((p for p in invoices if p['id']==int(a['invoice'])),None)
  if not p:raise ValueError('Invalid invoice')
  return p
 if k=='logistics_state':
  out=[]
  for p in invoices:
   linked=[d for d in docs if d['owner']==p['id']]; candidates=[d for d in docs if d['owner'] is None and identity(p,d['meta'])]; rows=compare(p,linked)
   transit=db.execute('SELECT transit FROM logistics_transit WHERE invoice=?',(p['id'],)).fetchone()
   exact=bool(linked) and all(D(r['iq'])==D(r['dq']) and abs(D(r['iv'])-D(r['dv']))<=D('.01') and (not r['weights'] or (D(r['inet'])==D(r['dnet']) and D(r['igross'])==D(r['dgross']))) for r in rows)
   status=('l_matched' if all(r['weights'] for r in rows) else 'l_weight_unknown') if exact else 'l_partial' if linked else 'l_transit' if transit and transit[0] else 's_pending'
   out.append(dict(id=p['id'],ref=p['ref'],date=p['date'],supplier=p['supplier'],total=p['total'],status=status,rows=rows,linked=[{k:d[k] for k in ('id','ref')} for d in linked],candidates=[{k:d[k] for k in ('id','ref')} for d in candidates]))
  return out
 p=get()
 if k=='logistics_transit':
  if type(a.get('transit')) is not bool:raise ValueError('Invalid status')
  with db:db.execute('INSERT OR REPLACE INTO logistics_transit VALUES(?,?)',(p['id'],int(a['transit'])))
 elif k=='logistics_link':
  if a.get('reviewed') is not True:raise ValueError('REVIEW_REQUIRED')
  d=next((d for d in docs if d['id']==int(a['doc'])),None)
  if not d or not identity(p,d['meta']):raise ValueError('LOGISTICS_MISMATCH')
  if d['owner'] is not None:raise ValueError('LOGISTICS_DUPLICATE')
  with db:
   db.execute('INSERT INTO logistics_links VALUES(?,?,?)',(d['id'],p['id'],now()));guard.audit(db,'logistics_link',d['ref'],p['ref'])
 elif k=='logistics_unlink':
  with db:
   if not db.execute('DELETE FROM logistics_links WHERE doc=? AND invoice=?',(int(a['doc']),p['id'])).rowcount:raise ValueError('Invalid link')
   guard.audit(db,'logistics_unlink',p['ref'],str(a['doc']))
 else:raise ValueError('Unknown logistics action')
 return True
