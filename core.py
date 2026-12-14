import sqlite3, re, json, shutil
from pathlib import Path
from contextlib import nullcontext
from decimal import Decimal, ROUND_HALF_UP
from datetime import datetime
D=Decimal

def num(v):
    n=D(str(v).strip().replace(',','.'))
    if not n.is_finite() or n<0: raise ValueError('Invalid number')
    return n

def money(v): return int((num(v)*100).quantize(D('1'), rounding=ROUND_HALF_UP))
def qty(v):
    n=num(v)*1000000
    if n!=n.to_integral_value() or n<=0: raise ValueError('Quantity must be positive, max 6 decimals')
    return int(n)
def now(): return datetime.now().isoformat(timespec='seconds')
class Store:
    def __init__(self,path):
        self.db=sqlite3.connect(path); self.db.row_factory=sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.executescript('''CREATE TABLE IF NOT EXISTS products(id INTEGER PRIMARY KEY,sku TEXT UNIQUE NOT NULL,name TEXT NOT NULL,hs TEXT,unit TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS docs(id INTEGER PRIMARY KEY,ref TEXT UNIQUE,created TEXT,meta TEXT);
        CREATE TABLE IF NOT EXISTS ops(id INTEGER PRIMARY KEY,kind TEXT,created TEXT,note TEXT,revenue INTEGER DEFAULT 0,cost INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS lots(id INTEGER PRIMARY KEY,product INTEGER REFERENCES products(id),op INTEGER REFERENCES ops(id),doc INTEGER REFERENCES docs(id),q INTEGER CHECK(q>=0),value INTEGER CHECK(value>=0));
        CREATE TABLE IF NOT EXISTS movements(id INTEGER PRIMARY KEY,op INTEGER REFERENCES ops(id),lot INTEGER REFERENCES lots(id),q INTEGER,value INTEGER);
        CREATE TABLE IF NOT EXISTS recipes(name TEXT PRIMARY KEY,body TEXT);''')
    def product(self,sku,name,hs,unit):
        if not all(str(x).strip() for x in (sku,name,unit)): raise ValueError('SKU/name/unit required')
        with self.db: return self.db.execute('INSERT INTO products(sku,name,hs,unit) VALUES(?,?,?,?)',(sku.strip(),name.strip(),hs.strip(),unit.strip())).lastrowid
    def op(self,kind,note,revenue=0): return self.db.execute('INSERT INTO ops(kind,created,note,revenue) VALUES(?,?,?,?)',(kind,now(),note,revenue)).lastrowid
    def add(self,p,q,v,op,doc=None):
        l=self.db.execute('INSERT INTO lots(product,op,doc,q,value) VALUES(?,?,?,?,?)',(p,op,doc,q,v)).lastrowid
        self.db.execute('INSERT INTO movements(op,lot,q,value) VALUES(?,?,?,?)',(op,l,q,v))
    def take(self,p,q,op):
        left=q; cost=0
        for l in self.db.execute('SELECT * FROM lots WHERE product=? AND q>0 ORDER BY id',(p,)).fetchall():
            n=min(left,l['q']); v=l['value'] if n==l['q'] else int((D(l['value'])*n/l['q']).quantize(D(1),rounding=ROUND_HALF_UP))
            self.db.execute('UPDATE lots SET q=q-?,value=value-? WHERE id=?',(n,v,l['id']))
            self.db.execute('INSERT INTO movements(op,lot,q,value) VALUES(?,?,?,?)',(op,l['id'],-n,-v)); left-=n;cost+=v
            if not left: break
        if left: raise ValueError('Insufficient stock')
        return cost
    def receipt(self,rows,ref,meta):
        if not ref.strip() or not rows: raise ValueError('Reference and rows required')
        with (nullcontext() if self.db.in_transaction else self.db):
            logical=re.sub(r'\s+','',ref); physical=logical
            # V2.4 uses a separate logical declaration reference; older databases are migrated by setup.
            if 'logical_ref' in [x[1] for x in self.db.execute('PRAGMA table_info(docs)')]:
                if self.db.execute('SELECT 1 FROM docs WHERE ref=?',(physical,)).fetchone():
                    import uuid
                    physical=logical+'#'+uuid.uuid4().hex
                doc=self.db.execute('INSERT INTO docs(ref,logical_ref,created,meta) VALUES(?,?,?,?)',(physical,logical,now(),json.dumps(meta,ensure_ascii=False))).lastrowid
            else:
                doc=self.db.execute('INSERT INTO docs(ref,created,meta) VALUES(?,?,?)',(ref.strip(),now(),json.dumps(meta,ensure_ascii=False))).lastrowid
            op=self.op('receipt',ref)
            for r in rows: self.add(r['product'],qty(r['qty']),money(r['cost']),op,doc)
    def sale(self,p,q,revenue,note):
        with self.db:
            op=self.op('sale',note,money(revenue)); c=self.take(p,qty(q),op); self.db.execute('UPDATE ops SET cost=? WHERE id=?',(c,op))
    def process(self,name,inputs,outputs,extra):
        if not name.strip() or not inputs or not outputs: raise ValueError('Process, inputs and outputs required')
        weights=[num(r['weight']) for r in outputs]; total=sum(weights)
        if total<=0 or any(w<=0 for w in weights): raise ValueError('Positive allocation weights required')
        with self.db:
            op=self.op('process',name); c=sum(self.take(r['product'],qty(r['qty']),op) for r in inputs)+money(extra)
            remaining=c
            for i,r in enumerate(outputs):
                v=remaining if i==len(outputs)-1 else min(remaining,int((D(c)*weights[i]/total).quantize(D(1),rounding=ROUND_HALF_UP)))
                self.add(r['product'],qty(r['qty']),v,op); remaining-=v
            self.db.execute('UPDATE ops SET cost=? WHERE id=?',(c,op))
    def stock(self): return self.db.execute('SELECT p.*,COALESCE(SUM(l.q),0) q,COALESCE(SUM(l.value),0) value FROM products p LEFT JOIN lots l ON p.id=l.product GROUP BY p.id ORDER BY p.name').fetchall()
    def backup(self,path):
        with sqlite3.connect(path) as dest: self.db.backup(dest)

def read_pdf(path):
    from pypdf import PdfReader
    f=PdfReader(path).get_fields() or {}
    def g(k): return str(f.get(k,{}).get('/V','') or '').strip()
    if not g('g7') or not g('g33'): raise ValueError('Unsupported PDF form; use manual entry')
    ref=re.sub(r'\s*/\s*','/',g('g7')); rate=num(g('g23').split('/')[-1]); rows=[]
    for idx,suffix in enumerate(['','0','1','2']):
        hs=g('g33'+suffix)
        if not hs: continue
        desc=g('g31name' if not suffix else 'g31'+suffix); raw=g('g44'+suffix)
        m=re.search(r'(\d+(?:[.,]\d+)?)\s*(м2|м²|кг)',desc,re.I)
        q=m.group(1) if m else g('g38'+suffix); unit='m²' if m and m.group(2).lower() in ('м2','м²') else 'kg'
        inv=num(g('g42'+suffix)); duty=D(0); vat=D(0); fee=D(0); exempt=D(0); taxes=[]
        for j in range(8):
            prefix='g47' if not suffix else 'g47'+suffix
            typ=g(prefix+'type'+str(j)); val=g(prefix+'sum'+str(j)); status=g(prefix+'sp'+str(j))
            if not typ or not val: continue
            v=num(val)
            taxes.append(dict(code=typ,amount=str(v),status=status,rate=g(prefix+'rate'+str(j)),base=g(prefix+'base'+str(j))))
            if status=='ОО': exempt+=v
            elif status=='БН':
                if typ=='20': duty+=v
                elif typ=='29': vat+=v
                elif typ=='10': fee+=v
        match=re.search(r'ИНВ\s*№\s*(\S+)',raw)
        rows.append(dict(net=g('g38'+suffix),gross=g('g35'+suffix),hs=hs,name=desc.split(' - ')[0].removeprefix('1: 1. '),qty=q,unit=unit,invoice=str(inv),rate=str(rate),duty=str(duty),vat=str(vat),fee=str(fee),exempt=str(exempt),cost=str(inv*rate+duty+fee),taxes=taxes,customs=g('g45'+suffix),invoice_ref=match.group(1) if match else '',raw=raw))
    if len(rows)!=int(g('g5') or len(rows)): raise ValueError('Unsupported item count; manual review required')
    return ref,dict(supplier=g('g2address'),receiver=g('g8address'),broker=g('g14name'),country=g('g15name'),source=Path(path).name,rows=rows),rows


def calculate_import(rows, extra='0', include_vat=False):
    result=[dict(r) for r in rows]
    imported=[r for r in result if 'invoice' in r and 'rate' in r]
    if not imported: return result
    weights=[num(r['invoice'])*num(r['rate']) for r in imported]
    total=sum(weights)
    shared=sum(money(r.get('fee',0)) for r in imported)+money(extra)
    if not total: raise ValueError('Invoice value must be positive')
    allocated=0; cumulative=D(0)
    for r,w in zip(imported,weights):
        cumulative+=w
        target=int((D(shared)*cumulative/total).quantize(D(1),rounding=ROUND_HALF_UP))
        allocation=target-allocated; allocated=target
        r['allocated_expense']=str(D(allocation)/100)
        r['cost']=str(D(money(w)+money(r.get('duty',0))+(money(r.get('vat',0)) if include_vat else 0)+allocation)/100)
    return result
