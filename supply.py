import safety_import as guard
import io, json, re, hashlib, tempfile, uuid
from decimal import Decimal
from datetime import datetime
from pathlib import Path
from core import num, now

def sheets(data):
 if data[:2]==b'PK':
  from openpyxl import load_workbook
  w=load_workbook(io.BytesIO(data),read_only=True,data_only=True)
  try:return {s.title:list(s.values) for s in w}
  finally:w.close()
 try:import xlrd
 except ImportError:
  # Linux verification fallback; Windows installation uses xlrd.
  import ctypes as c
  class V(c.Union):_fields_=[('i',c.c_int),('d',c.c_double),('s',c.c_char_p)]
  class Cell(c.Structure):_fields_=[('t',c.c_ubyte),('v',V)]
  l=c.CDLL('libfreexl.so');h=c.c_void_p()
  with tempfile.TemporaryDirectory() as td:
   p=Path(td)/'input.xls';p.write_bytes(data)
   if l.freexl_open(str(p).encode(),c.byref(h)):raise ValueError('Invalid XLS')
   try:
    n=c.c_uint();l.freexl_get_worksheets_count(h,c.byref(n));out={}
    for j in range(n.value):
     name=c.c_char_p();l.freexl_get_worksheet_name(h,j,c.byref(name));l.freexl_select_active_worksheet(h,j);r=c.c_uint();col=c.c_ushort();l.freexl_worksheet_dimensions(h,c.byref(r),c.byref(col));rows=[]
     if r.value*col.value>200000:raise ValueError('Sheet too large')
     for i in range(r.value):
      line=[]
      for k in range(col.value):
       v=Cell();l.freexl_get_cell_value(h,i,k,c.byref(v));line.append(v.v.i if v.t==102 else v.v.d if v.t==103 else v.v.s.decode() if v.t in (104,105,106,107,108) and v.v.s else None)
      rows.append(line)
     out[name.value.decode()]=rows
    return out
   finally:l.freexl_close(h)
 w=xlrd.open_workbook(file_contents=data);out={}
 for s in w.sheets():
  rows=[]
  for i in range(s.nrows):
   rows.append([xlrd.xldate_as_datetime(v,w.datemode) if s.cell_type(i,j)==xlrd.XL_CELL_DATE else v for j,v in enumerate(s.row_values(i))])
  out[s.name]=rows
 return out

def parse(data):
 w=sheets(data)
 def get(prefix):
  found=[v for k,v in w.items() if k.strip().upper().startswith(prefix)]
  if len(found)!=1:raise ValueError('Expected one CI and one PL sheet')
  return found[0]
 def cell(r,i,j):return r[i][j] if i<len(r) and j<len(r[i]) else None
 def norm(x):return ' '.join(str(x or '').strip().upper().split())
 def ident(x):return str(int(x)) if isinstance(x,(float,int)) and x==int(x) else str(x or '').strip()
 def header(r):
  d=cell(r,8,6);d=d.date().isoformat() if isinstance(d,datetime) else str(d).strip()
  for f in ('%Y-%m-%d','%d.%m.%Y','%Y-%m-%d %H:%M:%S'):
   try:d=datetime.strptime(d,f).date().isoformat();break
   except ValueError:pass
  else:raise ValueError('Invalid invoice date')
  supplier=str(cell(r,2,0) or '').strip();receiver=str(cell(r,8,1) or '');ref=ident(cell(r,9,6))
  if not supplier or not ref or not re.search(r'(?<!\d)'+re.escape(guard.TIN)+r'(?!\d)',receiver) or not guard.TIN or 'BLESSING SHOES' not in norm(receiver):raise ValueError('Wrong recipient or missing invoice identity')
  return supplier,ref,d
 ci,pl=get('CI'),get('PL');supplier,ref,date=header(ci)
 if tuple(map(norm,header(ci)))!=tuple(map(norm,header(pl))):raise ValueError('CI/PL identity mismatch')
 def lines(r,packing):
  if 'HS CODE' not in norm(cell(r,14,2)):raise ValueError('Unsupported layout')
  out={}
  for i in range(15,len(r)):
   name=str(cell(r,i,0) or '').strip()
   if 'GRAND TOTAL' in norm(name):break
   hs=ident(cell(r,i,2))
   if not hs and (not name or 'CONTAINER NO' in norm(name)):continue
   if not name or not re.fullmatch(r'\d{10}',hs):raise ValueError('Invalid product row')
   key=(hs,norm(name))
   if key in out:raise ValueError('Ambiguous repeated product line')
   q=num(cell(r,i,4));v=num(cell(r,i,5));u=cell(r,i,3)
   if q<=0:raise ValueError('Quantity must be positive')
   if packing:
    packages=num(u)
    if packages<=0 or packages!=int(packages) or v<q:raise ValueError('Invalid packing weights')
    out[key]=dict(packages=int(packages),net=str(q.normalize()),gross=str(v.normalize()))
   else:
    aliases={'kg':('KG','КГ'),'m²':('M2','М2','M²','М²','SQM','M^2','М^2'),'m':('M','М','METER','METRE'),'pcs':('PCS','PC','PIECE','ШТ','ШТ.'),'pair':('PAIR','PAIRS','ПАРА','ПАР'),'roll':('ROLL','ROLLS','РУЛОН'),'set':('SET','SETS','КОМПЛЕКТ'),'yd':('YD','YDS','YARD','YARDS'),'l':('L','Л','LTR','LITER'),'t':('T','Т','TON','TONNE')}
    parts=[norm(z) for z in str(u or '').split('/')]; matches=[k for k,vs in aliases.items() if all(z in vs for z in parts)]
    if len(matches)!=1:raise ValueError(f'CI row {i+1}: Unsupported unit {u!r} ({name})')
    unit=matches[0]
    if v<=0:raise ValueError('Price must be positive')
    amount=q*v;cached=cell(r,i,6)
    if cached not in (None,'') and abs(num(cached)-amount)>Decimal('.01'):raise ValueError('Invoice amount mismatch')
    out[key]=dict(name=name,hs=hs,qty=str(q.normalize()),unit=unit,price=str(v.normalize()),amount=str(amount.normalize()))
  if not out:raise ValueError('Empty invoice')
  return out
 a,b=lines(ci,False),lines(pl,True)
 if a.keys()!=b.keys():raise ValueError('CI/PL products mismatch')
 rows=[]
 for k,x in a.items():
  if x['unit']=='kg' and Decimal(x['qty'])!=Decimal(b[k]['net']):raise ValueError(f'CI/PL kg quantity mismatch: {x["name"]}')
  if x['unit']=='t' and Decimal(x['qty'])*1000!=Decimal(b[k]['net']):raise ValueError(f'CI/PL tonne quantity mismatch: {x["name"]}')
  rows.append({**x,**b[k]})
 return dict(supplier=supplier,ref=ref,date=date,currency='USD',rows=rows,total=str(sum(Decimal(x['amount']) for x in rows)),net=str(sum(Decimal(x['net']) for x in rows)),gross=str(sum(Decimal(x['gross']) for x in rows)),packages=sum(x['packages'] for x in rows))

def setup(db):
 db.executescript('''CREATE TABLE IF NOT EXISTS supply_drafts(id TEXT PRIMARY KEY, payload TEXT NOT NULL, stage TEXT NOT NULL); CREATE TABLE IF NOT EXISTS supply_invoices(id INTEGER PRIMARY KEY,supplier_key TEXT NOT NULL,ref TEXT NOT NULL,invoice_date TEXT NOT NULL,payload TEXT NOT NULL,created TEXT NOT NULL, UNIQUE(supplier_key,ref,invoice_date));''')
def key(p):return (' '.join(re.findall(r'\w+',p['supplier'].upper())),p['ref'].upper(),p['date'])
def action(db,k,a):
 setup(db)
 if k=='supply_state':return [dict(id=r['id'],**json.loads(r['payload'])) for r in db.execute('SELECT * FROM supply_invoices ORDER BY invoice_date DESC,id DESC')]
 if k=='supply_preview':
  import base64
  p=parse(base64.b64decode(a['data'],validate=True));p['source']=str(a['name']);p['hash']=hashlib.sha256(base64.b64decode(a['data'])).hexdigest()
  if db.execute('SELECT 1 FROM supply_invoices WHERE supplier_key=? AND ref=? AND invoice_date=?',key(p)).fetchone():raise ValueError('SUPPLY_DUPLICATE')
  id=uuid.uuid4().hex
  with db:db.execute('INSERT INTO supply_drafts VALUES(?,?,?)',(id,json.dumps(p,ensure_ascii=False),'draft'))
  return dict(id=id,**p)
 if k=='supply_confirm':
  if a.get('reviewed') is not True:raise ValueError('REVIEW_REQUIRED')
  with db:
   r=db.execute("SELECT payload FROM supply_drafts WHERE id=? AND stage='draft'",(a['id'],)).fetchone()
   if not r:raise ValueError('INVALID_DRAFT')
   p=json.loads(r[0]);
   if db.execute('SELECT 1 FROM supply_invoices WHERE supplier_key=? AND ref=? AND invoice_date=?',key(p)).fetchone():raise ValueError('SUPPLY_DUPLICATE')
   db.execute('INSERT INTO supply_invoices(supplier_key,ref,invoice_date,payload,created) VALUES(?,?,?,?,?)',(*key(p),r[0],now()));db.execute("UPDATE supply_drafts SET stage='approved' WHERE id=?",(a['id'],))
  return True
 if k=='supply_discard':
  with db:db.execute("UPDATE supply_drafts SET stage='discarded' WHERE id=? AND stage='draft'",(a['id'],))
  return True
 raise ValueError('Unknown supply action')
