import io,json,re,hashlib,uuid,sqlite3
from decimal import Decimal
from datetime import datetime
from openpyxl import load_workbook
import os
ACCOUNT=os.getenv('BLESSING_BANK_ACCOUNT','').strip()
CATS=['sales','purchase','customs','tax','utilities','salary','bank','transport','production','credit','internal','unknown']
def setup(db):
 db.executescript('''CREATE TABLE IF NOT EXISTS bank_batches(id TEXT PRIMARY KEY,created TEXT,name TEXT,status TEXT,body TEXT,reason TEXT DEFAULT '');
 CREATE TABLE IF NOT EXISTS bank_tx(id TEXT PRIMARY KEY,body TEXT NOT NULL,category TEXT NOT NULL);
 CREATE TABLE IF NOT EXISTS bank_members(batch TEXT REFERENCES bank_batches(id),tx TEXT REFERENCES bank_tx(id),PRIMARY KEY(batch,tx));
 CREATE TABLE IF NOT EXISTS bank_rules(id INTEGER PRIMARY KEY,pattern TEXT UNIQUE,category TEXT);
 CREATE TABLE IF NOT EXISTS bank_links(tx TEXT PRIMARY KEY REFERENCES bank_tx(id),doc INTEGER REFERENCES docs(id),amount INTEGER CHECK(amount>0));''')
def cents(x):
 d=Decimal(str(x or 0).replace(',','').replace(' ','').replace('\xa0',''))*100
 if not d.is_finite() or d<0 or d!=d.to_integral_value() or d>10**17:raise ValueError('BANK_AMOUNT')
 return int(d)
def parse(raw):
 w=load_workbook(io.BytesIO(raw),read_only=True,data_only=True)
 try:
  lines=list(w.active.values); header=next(i for i,r in enumerate(lines) if r[0]=='Счет клиента' and r[4]=='Транзакционный номер' and r[6]=='Сумма дебита' and r[7]=='Сумма кредита')
  pre=' '.join(str(r[0]) for r in lines[:header]);
  if not ACCOUNT or ACCOUNT not in pre or 'BLESSING SHOES' not in pre.upper() or 'HAMKORBANK' not in pre.upper():raise ValueError('BANK_ACCOUNT')
  period=re.search(r'За (\d\d\.\d\d\.\d{4}) - (\d\d\.\d\d\.\d{4})',pre); opening=re.search(r'Остаток на начала периода Пассив ([\d,.]+)',pre)
  if not period or not opening:raise ValueError('BANK_FORMAT')
  start,end=[datetime.strptime(x,'%d.%m.%Y').date().isoformat() for x in period.groups()]; opening=cents(opening[1]); rows=[]; total=None; closing=None
  for r in lines[header+1:]:
   if r[0]=='Итого документов':total=(cents(r[6]),cents(r[7]),int(re.search(r'\d+',str(r[8]))[0]));continue
   if str(r[0]).startswith('Остаток на конец периода Пассив '):closing=cents(str(r[0]).split()[-1]);continue
   if not r[0] and not r[4] and not r[6] and not r[7]:continue
   if str(r[0]).strip()!=ACCOUNT or 'BLESSING SHOES' not in str(r[1]).upper():raise ValueError('BANK_ACCOUNT')
   ident=str(r[4]).strip(); date=r[8]; debit,credit=cents(r[6]),cents(r[7]);
   if not re.fullmatch(r'\d+',ident) or not isinstance(date,datetime) or not start<=date.date().isoformat()<=end or (debit>0)==(credit>0):raise ValueError('BANK_FORMAT')
   rows.append(dict(id=ident,account=ACCOUNT,company=str(r[1]),partner_account=str(r[2]),partner=str(r[3]),mfo=str(r[5]).zfill(5),debit=debit,credit=credit,date=date.isoformat(),purpose=str(r[9] or '')))
  if total!=(sum(r['debit'] for r in rows),sum(r['credit'] for r in rows),len(rows)) or closing!=opening+total[1]-total[0]:raise ValueError('BANK_TOTAL')
  return dict(rows=rows,start=start,end=end,opening=opening,closing=closing)
 finally:w.close()
def active(db):return [dict(r) for r in db.execute("SELECT t.* FROM bank_tx t WHERE EXISTS(SELECT 1 FROM bank_members m JOIN bank_batches b ON b.id=m.batch WHERE m.tx=t.id AND b.status='active')")]
def classify(db,r):
 s=(r['purpose']+' '+r['partner']).casefold()
 for rule in db.execute('SELECT * FROM bank_rules ORDER BY id DESC'):
  if rule['pattern'] in s:return rule['category']
 for cat,words in [('bank',[' bc ','абонентская плата','аренда терминал','услуги исходящие']),('customs',['тамож','божхона']),('tax',['налог','солиқ','солик']),('utilities',['газ учун','электроэнерг','электр энергия','сув учун']),('credit',['кредит','молиявий ёрдам']),('salary',['иш хаки','заработн']),('transport',['транспорт','перевоз']),('sales',['сотишдан тушган','savdo puli','за обуви','махсулот учун'])]:
  if any(x in s for x in words) and (cat!='sales' or r['credit']):return cat
 return 'unknown'
def encode(r):return json.dumps(r,ensure_ascii=False,sort_keys=True)
def inspect(db,b):
 known={r['id']:r['body'] for r in db.execute('SELECT * FROM bank_tx')}; live={r['id'] for r in active(db)};seen={};counts=dict(new=0,duplicate=0,conflict=0); details=[]
 for r in b['rows']:
  i=r['id']; body=encode(r); status='conflict' if (i in known and known[i]!=body) or (i in seen and seen[i]!=body) else 'duplicate' if i in live or i in seen else 'new';counts[status]+=1;seen[i]=body;details.append({**r,'status':status})
 return {**counts,'rows':details,'opening':b['opening'],'closing':b['closing'],'start':b['start'],'end':b['end']}
def action(db,k,a):
 if k=='bank_preview':
  import base64
  b=parse(base64.b64decode(a['data'],validate=True));i=uuid.uuid4().hex
  with db:db.execute('INSERT INTO bank_batches(id,created,name,status,body) VALUES(?,?,?,?,?)',(i,datetime.now().isoformat(),str(a['name'])[:255],'draft',encode(b)))
  return {**inspect(db,b),'id':i}
 if k=='bank_approve':
  if a.get('reviewed') is not True:raise ValueError('REVIEW_REQUIRED')
  with db:
   db.execute('BEGIN IMMEDIATE'); batch=db.execute("SELECT * FROM bank_batches WHERE id=? AND status='draft'",(a['id'],)).fetchone()
   if not batch:raise ValueError('INVALID_DRAFT')
   b=json.loads(batch['body']);p=inspect(db,b)
   if p['conflict']:raise ValueError('BANK_CONFLICT')
   for r in b['rows']:
    db.execute('INSERT OR IGNORE INTO bank_tx VALUES(?,?,?)',(r['id'],encode(r),classify(db,r)));db.execute('INSERT OR IGNORE INTO bank_members VALUES(?,?)',(a['id'],r['id']))
   db.execute("UPDATE bank_batches SET status='active' WHERE id=?",(a['id'],))
  return {k:p[k] for k in ('new','duplicate','conflict')}
 if k=='bank_cancel':
  if not str(a.get('reason','')).strip():raise ValueError('REASON_REQUIRED')
  with db:
   c=db.execute("UPDATE bank_batches SET status='cancelled',reason=? WHERE id=? AND status IN ('active','draft')",(a['reason'],a['id']))
   if c.rowcount!=1:raise ValueError('INVALID_DRAFT')
  return True
 if k=='bank_category':
  if a['category'] not in CATS:raise ValueError('BANK_FORMAT')
  with db:db.execute('UPDATE bank_tx SET category=? WHERE id=?',(a['category'],a['id']))
  return True
 if k=='bank_rule':
  p=a['pattern'].strip().casefold()
  if not p or a['category'] not in CATS:raise ValueError('BANK_FORMAT')
  with db:db.execute('INSERT INTO bank_rules(pattern,category) VALUES(?,?) ON CONFLICT(pattern) DO UPDATE SET category=excluded.category',(p,a['category']))
  return True
 if k=='bank_link':
  r=next((json.loads(x['body']) for x in active(db) if x['id']==a['id']),None);amount=cents(a['amount']);doc=int(a['doc'])
  if not r or not 0<amount<=r['debit'] or not db.execute('SELECT 1 FROM docs WHERE id=? AND id NOT IN (SELECT doc FROM cancellations)',(doc,)).fetchone():raise ValueError('BANK_LINK')
  with db:db.execute('INSERT INTO bank_links VALUES(?,?,?) ON CONFLICT(tx) DO UPDATE SET doc=excluded.doc,amount=excluded.amount',(a['id'],doc,amount))
  return True
 if k=='bank_unlink':
  with db:db.execute('DELETE FROM bank_links WHERE tx=?',(a['id'],))
  return True
 if k=='bank_state':
  rows=[{**json.loads(r['body']),'category':r['category']} for r in active(db)]; batches=[{**{k:r[k] for k in ('id','name','created','status','reason')},**{k:json.loads(r['body'])[k] for k in ('start','end','opening','closing')}} for r in db.execute('SELECT * FROM bank_batches ORDER BY created DESC')];return dict(rows=rows,batches=batches,rules=[dict(r) for r in db.execute('SELECT * FROM bank_rules')],links=[dict(r) for r in db.execute('SELECT * FROM bank_links')])
 if k=='bank_resume':
  r=db.execute("SELECT body FROM bank_batches WHERE id=? AND status='draft'",(a['id'],)).fetchone()
  if not r:raise ValueError('INVALID_DRAFT')
  return {**inspect(db,json.loads(r[0])),'id':a['id']}
 raise ValueError('Unknown action')
