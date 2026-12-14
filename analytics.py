import json,io,uuid
from openpyxl import Workbook
from openpyxl.styles import Font,PatternFill
from openpyxl.utils import get_column_letter
import finance

def setup(db):
 db.executescript('''CREATE TABLE IF NOT EXISTS bank_saved_filters(id TEXT PRIMARY KEY,name TEXT NOT NULL,body TEXT NOT NULL); CREATE TABLE IF NOT EXISTS bank_manual_categories(tx TEXT PRIMARY KEY REFERENCES bank_tx(id)); CREATE INDEX IF NOT EXISTS bank_member_tx ON bank_members(tx,batch);''')

def filtered(db,a):
 db.create_function('fold',1,lambda s:str(s or '').casefold())
 where=["EXISTS(SELECT 1 FROM bank_members m JOIN bank_batches b ON b.id=m.batch WHERE m.tx=t.id AND b.status='active')"]; args=[]
 for key,op in [('start','>='),('end','<=')]:
  if a.get(key):where.append("substr(json_extract(t.body,'$.date'),1,10)"+op+'?');args.append(a[key])
 if a.get('category','all')!='all':where.append('t.category=?');args.append(a['category'])
 if a.get('direction') in ('income','outflow'):where.append("json_extract(t.body,'$.%s')>0"%('credit' if a['direction']=='income' else 'debit'))
 if a.get('partner'):where.append("json_extract(t.body,'$.partner_account')=?");args.append(a['partner'])
 if a.get('search'):where.append("instr(fold(t.id||' '||json_extract(t.body,'$.partner')||' '||json_extract(t.body,'$.purpose')),?)>0");args.append(a['search'].casefold())
 return ' FROM bank_tx t WHERE '+' AND '.join(where),args

def query(db,a):
 sql,args=filtered(db,a); n,inc,out=db.execute("SELECT count(*),coalesce(sum(json_extract(t.body,'$.credit')),0),coalesce(sum(json_extract(t.body,'$.debit')),0)"+sql,args).fetchone();size=int(a.get('size',25));size=size if size in (25,50,100) else 25;page=max(1,min(int(a.get('page',1)),max(1,(n+size-1)//size)))
 rows=[{**json.loads(r['body']),'category':r['category']} for r in db.execute("SELECT t.*"+sql+" ORDER BY json_extract(t.body,'$.date') DESC,t.id DESC LIMIT ? OFFSET ?",[*args,size,(page-1)*size])];return dict(rows=rows,count=n,income=inc,outflow=out,page=page,size=size)

def export(db,a):
 sql,args=filtered(db,a);w=Workbook();s=w.active;s.title='Transactions';s.append(['Transaction number','Date','Partner','Partner account','Debit UZS','Credit UZS','Category','Purpose','Source files']); sums=[0,0]
 for r in db.execute('SELECT t.*'+sql+" ORDER BY json_extract(t.body,'$.date') DESC,t.id DESC",args):
  x=json.loads(r['body']);sources=', '.join(v[0] for v in db.execute("SELECT DISTINCT b.name FROM bank_members m JOIN bank_batches b ON b.id=m.batch WHERE m.tx=? AND b.status='active'",(r['id'],)));s.append([x['id'],x['date'],x['partner'],x['partner_account'],x['debit']/100,x['credit']/100,r['category'],x['purpose'],sources]);sums[0]+=x['debit'];sums[1]+=x['credit']
  for c in s[s.max_row]:
   if isinstance(c.value,str):c.data_type='s'
  for col in (5,6):s.cell(s.max_row,col).number_format='#,##0.00'
 s.freeze_panes='A2';s.auto_filter.ref=s.dimensions
 for c in s[1]:c.font=Font(bold=True,color='FFFFFF');c.fill=PatternFill('solid',fgColor='7134D8')
 for i,width in enumerate([22,24,48,25,20,20,18,85,42],1):s.column_dimensions[get_column_letter(i)].width=width
 q=w.create_sheet('Summary');q.append(['Debit UZS','Credit UZS','Net cash flow UZS']);q.append([sums[0]/100,sums[1]/100,(sums[1]-sums[0])/100]);b=io.BytesIO();w.save(b);return b.getvalue()

def action(db,k,a):
 if k=='bank_query':return query(db,a)
 if k=='bank_filters':return [dict(r) for r in db.execute('SELECT * FROM bank_saved_filters ORDER BY name')]
 if k=='bank_filter_save':
  name=str(a['name']).strip()[:100];assert name,'Name required';body={k:a.get('filter',{}).get(k,'') for k in ('start','end','search','category','direction','partner')}
  with db:db.execute('INSERT INTO bank_saved_filters VALUES(?,?,?)',(uuid.uuid4().hex,name,json.dumps(body,ensure_ascii=False)))
  return True
 if k=='bank_filter_delete':
  with db:db.execute('DELETE FROM bank_saved_filters WHERE id=?',(a['id'],))
  return True
 if k=='bank_reclassify':
  n=0
  with db:
   for r in finance.active(db):
    if r['category']!='unknown' or db.execute('SELECT 1 FROM bank_manual_categories WHERE tx=?',(r['id'],)).fetchone():continue
    cat=finance.classify(db,json.loads(r['body']))
    if cat!='unknown':db.execute('UPDATE bank_tx SET category=? WHERE id=?',(cat,r['id']));n+=1
  return n
 if k=='bank_category':
  result=finance.action(db,k,a)
  with db:db.execute('INSERT OR IGNORE INTO bank_manual_categories VALUES(?)',(a['id'],))
  return result
 return finance.action(db,k,a)
