import sqlite3, re, json, shutil
from pathlib import Path
from contextlib import nullcontext
from decimal import Decimal, ROUND_HALF_UP
from datetime import datetime
D=Decimal
FEES=('10','12')  # customs charges that go into landed cost besides duty
INVOICE=re.compile(r'ИНВ\s*№\s*(\S+)(?:\s+от\s+(\d{2}\.\d{2}\.\d{4}))?')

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
def sale_terms(cost,expense,markup,tax_rate,revenue=None):
    """Price = (cost + expenses) + markup %; tax is taken from the profit, never from a loss."""
    def part(v,percent): return int((D(v)*percent/100).quantize(D(1),rounding=ROUND_HALF_UP))
    base=cost+expense; suggested=base+part(base,markup)
    if revenue is None: revenue=suggested
    profit=revenue-base; tax=part(max(0,profit),tax_rate)
    return dict(cost=cost,expense=expense,base=base,suggested=suggested,revenue=revenue,profit=profit,tax=tax,net=profit-tax)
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
        # Selling expenses and profit tax of a sale; tax is NULL for sales booked before V4.3.
        have={r['name'] for r in self.db.execute('PRAGMA table_info(ops)')}
        # invoice: the sale_invoices row a sale came from; day: its date when that is not the booking date.
        for column in ('expense INTEGER DEFAULT 0','tax INTEGER','invoice INTEGER','day TEXT'):
            if column.split()[0] not in have: self.db.execute('ALTER TABLE ops ADD COLUMN '+column)
    def product(self,sku,name,hs,unit):
        if not all(str(x).strip() for x in (sku,name,unit)): raise ValueError('SKU/name/unit required')
        with self.db: return self.db.execute('INSERT INTO products(sku,name,hs,unit) VALUES(?,?,?,?)',(sku.strip(),name.strip(),hs.strip(),unit.strip())).lastrowid
    def op(self,kind,note,revenue=0): return self.db.execute('INSERT INTO ops(kind,created,note,revenue) VALUES(?,?,?,?)',(kind,now(),note,revenue)).lastrowid
    def add(self,p,q,v,op,doc=None):
        l=self.db.execute('INSERT INTO lots(product,op,doc,q,value) VALUES(?,?,?,?,?)',(p,op,doc,q,v)).lastrowid
        self.db.execute('INSERT INTO movements(op,lot,q,value) VALUES(?,?,?,?)',(op,l,q,v))
    def pick(self,p,q):
        """Oldest lots first: [(lot, quantity, value)] covering q. Changes nothing."""
        left=q; out=[]
        for l in self.db.execute('SELECT * FROM lots WHERE product=? AND q>0 ORDER BY id',(p,)).fetchall():
            if not left: break
            n=min(left,l['q']); v=l['value'] if n==l['q'] else int((D(l['value'])*n/l['q']).quantize(D(1),rounding=ROUND_HALF_UP))
            out.append((l['id'],n,v)); left-=n
        if left: raise ValueError('INSUFFICIENT_STOCK')
        return out
    def take(self,p,q,op):
        lots=self.pick(p,q)
        for l,n,v in lots:
            self.db.execute('UPDATE lots SET q=q-?,value=value-? WHERE id=?',(n,v,l))
            self.db.execute('INSERT INTO movements(op,lot,q,value) VALUES(?,?,?,?)',(op,l,-n,-v))
        return sum(v for _,_,v in lots)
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
    def quote(self,p,q,expense='0',revenue='',markup='0',tax='0'):
        cost=sum(v for _,_,v in self.pick(p,qty(q)))
        return sale_terms(cost,money(expense or 0),num(markup),num(tax),money(revenue) if str(revenue).strip() else None)
    def sale(self,p,q,revenue,note,expense='0',markup='0',tax='0'):
        with self.db:
            t=self.quote(p,q,expense,revenue,markup,tax); op=self.op('sale',note,t['revenue'])
            if self.take(p,qty(q),op)!=t['cost']: raise ValueError('INSUFFICIENT_STOCK')
            self.db.execute('UPDATE ops SET cost=?,expense=?,tax=? WHERE id=?',(t['cost'],t['expense'],t['tax'],op))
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

def pdf_pages(path):
    """Printed text of every form field, one dict per PDF page.

    Declarations with more than four goods repeat the same field names on each
    continuation sheet, so the stored /V values there belong to another sheet.
    Only the widget appearance (what is actually printed) is reliable.
    """
    from pypdf import PdfReader
    pages=[]
    try:
        for page in PdfReader(path).pages:
            fields={}
            for ref in page.get('/Annots') or []:
                widget=ref.get_object(); node=widget; name=[]; value=None
                while node is not None:
                    if '/T' in node: name.insert(0,str(node['/T']))
                    if value is None and '/V' in node: value=node['/V']
                    node=node['/Parent'].get_object() if '/Parent' in node else None
                if not name: continue
                shown=widget.get('/AP',{}).get('/N')
                if shown is not None and hasattr(shown.get_object(),'get_data'): value=page.extract_xform_text(shown.get_object())
                fields['.'.join(name)]=str(value or '').strip()
            pages.append(fields)
    except Exception as e: raise ValueError('INVALID_PDF') from e
    return pages

UNITS={'м2':'m²','м²':'m²','кв.м':'m²','кг':'kg','шт':'pcs','комп':'pcs','компл':'pcs','комплект':'pcs','пар':'pair','пара':'pair','пары':'pair','м':'m','л':'l','т':'t'}
AMOUNT=re.compile(r'(\d+(?:[.,]\d+)?)\s*(м2|м²|кг|шт|комп\w*|пар[аы]?)(?!\w)',re.I)

def goods_line(desc,extra,net):
    """Name, quantity and unit of one goods item (boxes 31, 38 and 41)."""
    text=re.sub(r'\s+',' ',desc).strip()
    text=re.sub(r'^1:\s*(1\.\s*)?','',text)
    text=re.split(r'\s2\.\s*\d+\s*мест',text)[0]
    m=AMOUNT.search(text)
    name=text[:m.start()] if m else text.split(' - ')[0]
    name=re.sub(r'(?:[\s,;:–-]+|\b(?:всего|вес|кол)\b\.?)+$','',name) or text
    # The supplementary unit is the legally declared quantity; the description is a fallback.
    e=re.fullmatch(r'(\d+(?:[.,]\d+)?)\s*(\S+)',extra.strip())
    if e: q,u=e.groups()
    elif m: q,u=m.groups()
    else: return name,net,'kg'
    u=u.lower().rstrip('.')
    return name,q.replace(',','.'),UNITS.get(u) or ('pcs' if u.startswith('комп') else u)

def read_pdf(path):
    pages=pdf_pages(path); f=pages[0] if pages else {}
    def g(k): return f.get(k,'')
    if not g('g7') or not g('g33'): raise ValueError('PDF_NO_FORM')
    ref=re.sub(r'\s*/\s*','/',g('g7')); rate=num(g('g23').split('/')[-1]); rows=[]
    for page,suffix in [(f,'')]+[(p,s) for p in pages[1:] for s in ('0','1','2')]:
        def c(k): return page.get(k+suffix,'')
        hs=c('g33')
        if not hs: continue
        name,q,unit=goods_line(g('g31name') if not suffix else c('g31'),c('eq'),c('g38')); raw=c('g44')
        inv=num(c('g42')); duty=D(0); vat=D(0); fee=D(0); exempt=D(0); taxes=[]
        for j in range(8):
            def t(k): return re.sub(r'\s+',' ',page.get(f'g47{suffix}{k}{j}','')).replace(' )',')')
            typ=t('type'); val=t('sum'); status=t('sp')
            if not typ or not val: continue
            v=num(val)
            taxes.append(dict(code=typ,amount=str(v),status=status,rate=t('rate'),base=t('base')))
            if status=='ОО': exempt+=v
            elif status=='БН':
                if typ=='20': duty+=v
                elif typ=='29': vat+=v
                elif typ in FEES: fee+=v
        match=INVOICE.search(raw)
        rows.append(dict(net=c('g38'),gross=c('g35'),hs=hs,name=name,qty=q,unit=unit,invoice=str(inv),rate=str(rate),duty=str(duty),vat=str(vat),fee=str(fee),exempt=str(exempt),cost=str(inv*rate+duty+fee),taxes=taxes,customs=c('g45'),invoice_ref=match.group(1) if match else '',raw=raw))
    if len(rows)!=int(g('g5') or len(rows)): raise ValueError('ITEM_COUNT')
    # НД = incomplete declaration: goods are released, the full declaration follows before this date.
    due=re.search(r'полную\s+ГТД\s+до\s+(\d{2}\.\d{2}\.\d{4})',g('g50b'))
    return ref,dict(supplier=g('g2address').strip('"'),receiver=g('g8address'),broker=g('g14name'),country=g('g15name'),source=Path(path).name,kind=g('g1a'),full_due=due.group(1) if due else '',rows=rows),rows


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
