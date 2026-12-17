"""V3.3: booked margin, cash analytics and conservative customs reconciliation."""
import json,re
from datetime import date
from core import money
import analytics

def setup(db):
 db.executescript('''CREATE INDEX IF NOT EXISTS bs_ops_date ON ops(kind,created); CREATE INDEX IF NOT EXISTS bs_bank_date ON bank_tx(substr(json_extract(body,'$.date'),1,10)); CREATE INDEX IF NOT EXISTS bs_bank_cat ON bank_tx(category);''')

def bounds(a):
 start=a.get('start','');end=a.get('end','')
 for x in (start,end):
  if x: date.fromisoformat(x)
 if start and end and start>end:raise ValueError('BAD_PERIOD')
 return start,end

def report(db,a):
 start,end=bounds(a); sql,args=analytics.filtered(db,{'start':start,'end':end});
 cash=db.execute("SELECT count(*),coalesce(sum(json_extract(body,'$.credit')),0),coalesce(sum(json_extract(body,'$.debit')),0)"+sql,args).fetchone()
 wh=["kind='sale'"]; vals=[]
 for v,op in [(start,'>='),(end,'<=')]:
  if v:wh.append('COALESCE(day,substr(created,1,10))'+op+'?');vals.append(v)
 sale_sql=' FROM ops WHERE '+' AND '.join(wh)
 sales=db.execute("SELECT count(DISTINCT COALESCE('i'||invoice,id)),coalesce(sum(revenue),0),coalesce(sum(cost),0)"+sale_sql,vals).fetchone()
 months=[dict(r) for r in db.execute("SELECT substr(COALESCE(day,created),1,7) month,sum(revenue) revenue,sum(cost) cost"+sale_sql+' GROUP BY month ORDER BY month',vals)]
 cash_months=[dict(r) for r in db.execute("SELECT substr(json_extract(body,'$.date'),1,7) month,sum(json_extract(body,'$.credit')) credit,sum(json_extract(body,'$.debit')) debit"+sql+' GROUP BY month ORDER BY month',args)]
 categories=[dict(r) for r in db.execute("SELECT category,sum(json_extract(body,'$.credit')) credit,sum(json_extract(body,'$.debit')) debit,count(*) n"+sql+' GROUP BY category ORDER BY debit DESC',args)]
 return dict(count=cash[0],income=cash[1],outflow=cash[2],sale_count=sales[0],revenue=sales[1],cost=sales[2],gross=sales[1]-sales[2],months=months,cash_months=cash_months,categories=categories,stock=db.execute('SELECT coalesce(sum(value),0) FROM lots').fetchone()[0])

def documents(db):
 out=[]
 for d in db.execute('SELECT * FROM docs WHERE id NOT IN (SELECT doc FROM cancellations) ORDER BY id DESC'):
  meta=json.loads(d['meta']);rows=meta.get('approved_rows') or []
  if not any('invoice' in r for r in rows):continue
  duty=sum(money(r.get('duty',0)) for r in rows);vat=sum(money(r.get('vat',0)) for r in rows);fee=sum(money(r.get('fee',0)) for r in rows);total=duty+vat+fee
  if not total:continue
  out.append(dict(id=d['id'],ref=d['logical_ref'] or d['ref'],duty=duty,vat=vat,fee=fee,total=total))
 return out

def reconcile(db):
 docs=documents(db);sql,args=analytics.filtered(db,{});live={r['id']:r for r in db.execute('SELECT t.*'+sql,args)};links=[dict(r) for r in db.execute('SELECT * FROM bank_links')]; linked={x['tx'] for x in links};
 for d in docs:
  d['linked']=sum(l['amount'] for l in links if l['doc']==d['id'] and l['tx'] in live);d['difference']=d['total']-d['linked'];d['payments']=[{**l,'active':l['tx'] in live} for l in links if l['doc']==d['id']];d['candidates']=[]
  if d['difference']<=0:continue
  ref=re.sub(r'\s+','',d['ref']); short=ref.split('/')[-1]
  for ident,r in live.items():
   if ident in linked:continue
   x=json.loads(r['body']);debit=x['debit'];purpose=re.sub(r'\s+','',x['purpose']); exact=ref in purpose or (len(short)>=7 and re.search(r'(?<!\d)'+re.escape(short)+r'(?!\d)',purpose)); amount=debit in (d['difference'],d['duty'],d['vat'],d['fee'])
   if debit>0 and (exact or (r['category']=='customs' and amount)):
    d['candidates'].append(dict(id=ident,date=x['date'],partner=x['partner'],purpose=x['purpose'],debit=debit,amount=min(debit,d['difference']),match='reference' if exact else 'amount'))
  d['candidates'].sort(key=lambda x:(x['match']!='reference',x['date'],x['id']));d['candidate_count']=len(d['candidates']);d['candidates']=d['candidates'][:20]
 return docs

def link(db,a):
 import finance
 amount=finance.cents(a['amount']);doc=int(a['doc']);ident=str(a['id'])
 with db:
  db.execute('BEGIN IMMEDIATE');d=next((x for x in documents(db) if x['id']==doc),None)
  sql,args=analytics.filtered(db,{});r=db.execute('SELECT t.*'+sql+' AND t.id=?',[*args,ident]).fetchone()
  if not d or not r or not 0<amount<=json.loads(r['body'])['debit']:raise ValueError('BANK_LINK')
  total=db.execute("SELECT coalesce(sum(l.amount),0) FROM bank_links l WHERE l.doc=? AND l.tx<>? AND EXISTS(SELECT 1 FROM bank_members m JOIN bank_batches b ON b.id=m.batch WHERE m.tx=l.tx AND b.status='active')",(doc,ident)).fetchone()[0]
  if total+amount>d['total']:raise ValueError('LINK_OVER')
  db.execute('INSERT INTO bank_links VALUES(?,?,?) ON CONFLICT(tx) DO UPDATE SET doc=excluded.doc,amount=excluded.amount',(ident,doc,amount))
 return True
