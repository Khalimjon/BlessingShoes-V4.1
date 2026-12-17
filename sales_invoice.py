"""Sales booked from electronic invoices (hisobvaraq-faktura, счёт-фактура).

Reads the operator's JSON (also inside a ZIP archive), Excel, and PDF with a text layer.
The layout follows the official form (Cabinet resolution 489 of 14.08.2020): columns are
found by their titles in Russian, Uzbek Latin or Uzbek Cyrillic, never by position.

An uploaded invoice is a draft until every line is matched to stock and the user approves
it. Each line becomes its own sale operation, so history and statistics need no special
case. Revenue excludes VAT. Money is in tiyin, quantity x1e6, as in core.py.
"""
import hashlib, io, itertools, json, re, zipfile
from datetime import date, datetime
from decimal import Decimal as D, InvalidOperation, ROUND_HALF_UP
import safety_import as guard
from core import money, now, num, qty, sale_terms
from names import flat, fold, translate

MAX_FILE = 20_000_000
ONE = D(1)  # rounding tolerance of one line, UZS

def setup(db):
    db.executescript('''CREATE TABLE IF NOT EXISTS sale_invoices(id INTEGER PRIMARY KEY,number TEXT,date TEXT,status TEXT NOT NULL,created TEXT,sha TEXT,body TEXT NOT NULL,reason TEXT DEFAULT '');
    CREATE TABLE IF NOT EXISTS sale_names(name TEXT,unit TEXT,product INTEGER NOT NULL,factor TEXT NOT NULL,PRIMARY KEY(name,unit));
    CREATE UNIQUE INDEX IF NOT EXISTS sale_invoice_once ON sale_invoices(number,date) WHERE status='active';''')

# ---------------------------------------------------------------- reading values

UNITS = [(r'(пар|жуфт|juft|pair)', 'pair'), (r'(шт|дона|dona|компл|kompl|pcs)', 'pcs'), (r'(кг|килограмм|kg|kilogramm)', 'kg'),
         (r'(м2|м²|m2|m²|кв\.?\s*м|kv\.?\s*m)', 'm²'), (r'(м|метр|m|metr)\b', 'm'), (r'(л|литр|l|litr)\b', 'l'), (r'(т|тонна|t|tonna)\b', 't')]

def unit(text):
    s = re.sub(r'^1\s+', '', fold(text))
    # "10 шт (упаковка)" is a package, not a piece: leave such units as written.
    if re.search(r'\d', re.sub('[мm]2', '', s)): return flat(text)
    return next((u for pattern, u in UNITS if re.match(pattern, s)), flat(text))

def readings(text):
    """Possible values of a printed number; "1,800" may be 1.8 or 1800."""
    s = re.sub(r"[\s'’]|сум|so.?m|uzs|%", '', str(text or '').lower())
    if not s: return []
    if s in '-–—' or re.match(r'(без|qqssiz|ққссиз|bez)', s): return [D(0)]
    if re.match(r'[-–−(]', s): raise ValueError('INV_RETURN')
    if not re.fullmatch(r'\d[\d.,]*', s): return []
    marks = re.findall('[.,]', s)
    if len(set(marks)) == 2:
        last = marks[-1]; s = s.replace(',' if last == '.' else '.', '').replace(last, '.')
        return [D(s)] if s.count('.') == 1 else []
    if len(marks) > 1: return [D(re.sub('[.,]', '', s))]
    plain = D(s.replace(',', '.'))
    return [plain, D(re.sub('[.,]', '', s))] if re.fullmatch(r'[1-9]\d{0,2}[.,]\d{3}', s) else [plain]

def line(name, code, unit_text, found):
    """One goods line. `found` maps a column to its possible values; arithmetic picks between them."""
    best = None
    for combo in itertools.product(*(v or [None] for v in found.values())):
        v = dict(zip(found, combo)); get = v.get
        vat = get('vat') or D(0); net, total = get('net'), get('total')
        if net is None and total is not None: net = total - vat
        if total is None and net is not None: total = net + vat
        q, price = get('qty'), get('price')
        if q is None or net is None: continue
        if price is None: price = net / q if q else D(0)
        sums = abs(net + vat - total) <= ONE
        priced = abs(q * price - net) <= ONE + q * D('0.005')
        row = dict(name=flat(name), code=re.sub(r'\D.*', '', flat(code)), unit=unit(unit_text), qty=q, price=price, net=net, vat=vat, total=total, sums=sums, priced=priced)
        if best is None or (sums, priced) > (best['sums'], best['priced']): best = row
        if sums and priced: break
    if best is None or not best['name']: raise ValueError('INV_TABLE')
    if best['qty'] <= 0: raise ValueError('INV_RETURN')
    if not best.pop('sums'): raise ValueError('INV_TOTAL')
    return best

# ---------------------------------------------------------------- goods table

def label(text): return re.sub("[‘’ʻʼ`´']", '', fold(text))

def column(top, low):
    """What a column holds, from its title (`top`) and sub-title (`low`)."""
    s = label(top + ' ' + low)
    if re.search(r'акциз|aksiz', s): return None
    if re.search(r'каталог|katalog|икпу|mxik|мхик', s): return 'code'
    if re.search(r'штрих|shtrix|маркиров|markirov|льгот|imtiyoz', s): return None
    if re.search(r'(с|c)\s+(уч[её]том\s+)?ндс|qqsni hisobga olgan|ққсни ҳисобга олган|qqs bilan|ққс билан', s): return 'total'
    if re.search(r'ставк|stavk', s): return None
    if re.search(r'(ндс|qqs|ққс)', s) and re.search(r'сумм|summ', s): return 'vat'
    if re.search(r'стоим|yetkazib berish|етказиб бериш', s): return 'net'
    if re.search(r'ед\.?\s*изм|единиц|olchov|ўлчов', s): return 'unit'
    if re.search(r'кол\s*-?\s*во|колич|miqdor|миқдор', s): return 'qty'
    if re.search(r'цена|narx|нарх', s): return 'price'
    if re.search(r'наимен|nomi|номи|naimen', s): return 'name'
    return None

def numbering(cells):
    """The row of column numbers under the titles."""
    got = [int(m[0]) for c in cells if c for m in [re.fullmatch(r'\d{1,2}', c)] if m]
    return len(got) >= 4 and len(got) == sum(map(bool, cells)) and all(0 <= b - a <= 2 for a, b in zip(got, got[1:]))

def heading(rows, i):
    """(columns, first data row) if a goods table starts at row i."""
    if not any(column(c, '') == 'name' for c in rows[i]): return None
    for depth in (1, 2, 3):
        head = rows[i:i + depth]; cols = {}; parent = ''
        if len(head) < depth: break
        for x in range(len(rows[i])):
            low = ' '.join(r[x] for r in head[1:] if x < len(r) and r[x])
            # A merged title ("НДС") is stored only in its first cell.
            parent = rows[i][x] or (parent if low else '')
            kind = column(parent, low) if parent else None
            if kind and kind not in cols: cols[kind] = x
        after = rows[i + depth] if i + depth < len(rows) else []
        ready = numbering(after) or ('qty' in cols and cols['qty'] < len(after) and after[cols['qty']] and any(readings(after[cols['qty']])))
        if {'name', 'qty'} <= cols.keys() and cols.keys() & {'net', 'total'} and ready: return cols, i + depth
    return None

def goods(rows):
    """(lines, printed totals) of the goods table in a grid of text cells."""
    start = next((h for i in range(len(rows)) for h in [heading(rows, i)] if h), None)
    if not start: raise ValueError('INV_TABLE')
    cols, first = start; out = []; totals = {}
    def cell(row, k): return row[cols[k]] if k in cols and cols[k] < len(row) else ''
    i = first
    while i < len(rows):
        row = rows[i]; again = heading(rows, i)
        if again: cols, i = again; continue  # titles repeated on the next page
        i += 1
        if not any(row) or numbering(row): continue
        if re.match(r'(итого|всего|jami|жами)\b', label(next(filter(None, row)))):
            for k in ('net', 'vat', 'total'):
                if readings(cell(row, k)): totals[k] = readings(cell(row, k))
            break
        found = {k: readings(cell(row, k)) for k in ('qty', 'price', 'net', 'vat', 'total')}
        if not any(found.values()):
            # The rest of a name that was split by a page break.
            if out and cell(row, 'name'): out[-1]['name'] = flat(out[-1]['name'] + ' ' + cell(row, 'name')); continue
            break
        out.append(line(cell(row, 'name'), cell(row, 'code'), cell(row, 'unit'), found))
    if not out: raise ValueError('INV_TABLE')
    return out, totals

# ---------------------------------------------------------------- header

TITLE = re.compile(r"(сч[её]т\s*[-–]?\s*фактур\w*|[hҳх](?:isob|исоб)\S*\s*[-–]?\s*(?:varaq\S*|варақ\S*)?\s*[-–]?\s*(?:faktura|фактура)\w*)", re.I)
SELLER = r'(?:поставщик|yetkazib beruvchi|етказиб берувчи)\b'
BUYER = r'(?:покупатель|sotib oluvchi|сотиб олувчи)\b'
CONTRACT = re.compile(r'договор|shartnoma|шартнома', re.I)

def day(text):
    for pattern, order in ((r'(\d{4})-(\d{2})-(\d{2})', (1, 2, 3)), (r'\b(\d{2})[./](\d{2})[./](\d{4})', (3, 2, 1))):
        m = re.search(pattern, text)
        if m:
            try: return date(*(int(m[i]) for i in order)).isoformat()
            except ValueError: return ''
    return ''

def number(text):
    m = re.search(r'(?:№|\bN[oº]?\b\.?|raqam\w*\s*:?|рақам\w*\s*:?)\s*([\w][\w/.\-]*)', text) or re.search(r'([\w/]+)\s*-\s*(?:son|сон)', text)
    return m[1].rstrip('.-') if m else ''

def party(text, title):
    m = re.search(title + r'\s*:\s*(.+)', text, re.I)
    tin = re.search(r'(?:ИНН|STIR|СТИР|ПИНФЛ|JSHSHIR|ЖШШИР)\D{0,40}(\d{14}|\d{9})(?!\d)', text, re.I)
    return dict(name=flat(m[1]) if m else '', tin=tin[1] if tin else '')

def header(text, sides=None):
    """`sides`: seller's and buyer's text when they are printed next to each other."""
    lines = [flat(x) for x in text.splitlines() if flat(x)]
    at = next((i for i, x in enumerate(lines) if TITLE.search(x)), None)
    if at is None: raise ValueError('INV_NOT_INVOICE')
    title = lines[at][TITLE.search(lines[at]).end():]; title = CONTRACT.split(title)[0]
    if at + 1 < len(lines) and not (number(title) and day(title)) and not CONTRACT.search(lines[at + 1]): title += ' ' + lines[at + 1]
    around = label(' '.join(lines[max(0, at - 1):at + 2]))
    if re.search(r'дополнительн|qoshimcha|қўшимча|возмещ|без оплаты', around): raise ValueError('INV_KIND')
    contract = next((x for x in lines[at:at + 6] if CONTRACT.search(x)), '')
    if not sides:
        m = re.search(BUYER, text, re.I); sides = (text[:m.start()], text[m.start():]) if m else (text, '')
    return dict(number=number(title), date=day(title), contract=contract, corrected=bool(re.search(r'исправленн|tuzatilgan|тузатилган', around)), seller=party(sides[0], SELLER), buyer=party(sides[1], BUYER))

# ---------------------------------------------------------------- file formats

def from_grid(grid, text, sides=None):
    grid = [[flat(c) for c in r] for r in grid]; rows, totals = goods(grid); head = header(text, sides)
    if not totals:
        m = re.search(r"(?:всего к оплате|jami to.?lovga|жами тўловга)\s*:?\s*([\d\s.,]+)", text, re.I)
        if m: totals = {'total': readings(m[1])}
    return dict(head, rows=rows, totals=totals)

def plain(v):
    if v is None: return ''
    if isinstance(v, datetime): return v.strftime('%d.%m.%Y')
    # Excel keeps 0.1 + 0.2 noise; nothing on an invoice is finer than this.
    if isinstance(v, float): return format(D(repr(v)).quantize(D('1e-6')).normalize(), 'f')
    return str(v)

def from_excel(sheets):
    error = ValueError('INV_TABLE')
    for grid in sheets:
        grid = [[plain(c) for c in r] for r in grid]
        join = lambda part: '\n'.join('  '.join(filter(None, map(flat, r))) for r in part)
        at = next(((i, x) for i, r in enumerate(grid) for x, c in enumerate(r) if x and re.match(BUYER, flat(c), re.I)), None)
        sides = (join(r[:at[1]] for r in grid[at[0]:]), join(r[at[1]:] for r in grid[at[0]:])) if at and any(re.match(SELLER, flat(c), re.I) for c in grid[at[0]]) else None
        try: return from_grid(grid, join(grid), sides)
        except ValueError as e: error = e
    raise error

def from_pdf(raw):
    import pdfplumber
    grid, text, sides = [], [], None
    try:
        with pdfplumber.open(io.BytesIO(raw)) as pdf:
            for page in pdf.pages:
                text.append(page.extract_text() or '')
                # A line break after a hyphen is part of "39-45", not a space.
                for table in page.extract_tables(): grid += [[(c or '').replace('-\n', '-') for c in r] for r in table]
                a, b = (page.search(x, case=False)[:1] for x in (SELLER, BUYER))
                if sides is None and a and b and abs(a[0]['top'] - b[0]['top']) < 5 and a[0]['x0'] < b[0]['x0']:
                    x, top = b[0]['x0'] - 1, max(0, a[0]['top'] - 1); left, _, right, bottom = page.bbox
                    sides = tuple(page.crop(box).extract_text() or '' for box in ((left, top, x, bottom), (x, top, right, bottom)))
    except Exception as e: raise ValueError('INVALID_PDF') from e
    if not ''.join(text).strip(): raise ValueError('INV_SCAN')
    return from_grid(grid, '\n'.join(text), sides)

def lower(x):
    if isinstance(x, dict): return {str(k).lower(): lower(v) for k, v in x.items()}
    return [lower(v) for v in x] if isinstance(x, list) else x

def find(x):
    """The invoice object; operators wrap it differently and sometimes as a JSON string."""
    if isinstance(x, str) and 'productlist' in x.lower():
        try: x = lower(json.loads(x))
        except ValueError: return None
    if isinstance(x, dict) and isinstance(x.get('productlist'), dict) and 'facturadoc' in x: return x
    return next((f for v in (x.values() if isinstance(x, dict) else x if isinstance(x, list) else []) for f in [find(v)] if f), None)

def from_json(raw):
    try: f = find(lower(json.loads(raw.decode('utf-8-sig'))))
    except ValueError as e: raise ValueError('INV_FORMAT') from e
    if not f: raise ValueError('INV_NOT_INVOICE')
    kind = int(f.get('facturatype') or 0)  # 0 standard, 4 corrected; the rest change or add to another invoice
    if kind not in (0, 4): raise ValueError('INV_KIND')
    def exact(v):
        if v in (None, ''): return []
        try: v = D(str(v))
        except InvalidOperation: return readings(v)
        if v < 0: raise ValueError('INV_RETURN')
        return [v]
    rows = [line(p.get('name'), p.get('catalogcode') or '', p.get('packagename') or p.get('measurename') or '',
                 dict(qty=exact(p.get('count')), price=exact(p.get('summa')), net=exact(p.get('deliverysum')), vat=exact(p.get('vatsum')), total=exact(p.get('deliverysumwithvat'))))
            for p in f['productlist'].get('products') or []]
    if not rows: raise ValueError('INV_TABLE')
    doc, contract = f['facturadoc'] or {}, f.get('contractdoc') or {}
    def party(k): return dict(name=flat((f.get(k) or {}).get('name')), tin=flat(f.get(k + 'tin') or (f.get(k) or {}).get('tin')))
    return dict(number=flat(doc.get('facturano')), date=day(flat(doc.get('facturadate'))), contract=flat(f"{contract.get('contractno') or ''} {contract.get('contractdate') or ''}"),
                corrected=kind == 4, seller=party('seller'), buyer=party('buyer'), rows=rows, totals=None)

def read(raw):
    if not raw or len(raw) > MAX_FILE: raise ValueError('INV_FORMAT')
    if raw[:4] == b'PK\x03\x04':
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                files = {i.filename: i for i in z.infolist()}
                if 'xl/workbook.xml' not in files:
                    # An operator's archive holds signatures, a PDF and the JSON; JSON is exact.
                    for end in ('.json', '.xlsx', '.pdf'):
                        for name, i in files.items():
                            if name.lower().endswith(end) and i.file_size <= MAX_FILE: return read(z.read(i))
                    raise ValueError('INV_FORMAT')
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as e: raise ValueError('INV_FORMAT') from e
        from openpyxl import load_workbook
        try: book = load_workbook(io.BytesIO(raw), data_only=True)
        except Exception as e: raise ValueError('INV_FORMAT') from e
        return from_excel(s.values for s in book.worksheets)
    if raw[:4] == b'%PDF': return from_pdf(raw)
    if raw[:4] == b'\xd0\xcf\x11\xe0':
        import xlrd
        try: book = xlrd.open_workbook(file_contents=raw)
        except Exception as e: raise ValueError('INV_FORMAT') from e
        return from_excel([s.row_values(i) for i in range(s.nrows)] for s in book.sheets())
    return from_json(raw)

def check(inv):
    """Our own sale, and the printed totals agree with the lines that were read."""
    if not guard.TIN: raise ValueError('TIN_NOT_SET')
    if not inv['seller']['tin']: raise ValueError('INV_NO_SELLER')
    if inv['seller']['tin'] != guard.TIN: raise ValueError('INV_INCOMING' if inv['buyer']['tin'] == guard.TIN else 'WRONG_COMPANY')
    rows, totals = inv['rows'], inv.pop('totals')
    for k, printed in (totals or {}).items():
        if printed and all(abs(sum(r[k] for r in rows) - p) > ONE * len(rows) for p in printed): raise ValueError('INV_TOTAL')
    warnings = []
    if inv['corrected']: warnings.append(['W_INV_CORRECTED', ''])
    if totals == {}: warnings.append(['W_INV_NO_TOTAL', ''])
    odd = [str(i) for i, r in enumerate(rows, 1) if not r.pop('priced')]
    if odd: warnings.append(['W_INV_PRICE', ', '.join(odd)])
    if sum(r['net'] for r in rows) <= 0: raise ValueError('INV_TOTAL')
    for r in rows:
        r['qty'] = format(r['qty'].quantize(D('1e-6'), rounding=ROUND_HALF_UP).normalize(), 'f'); qty(r['qty'])
        for k in ('price', 'net', 'vat', 'total'): r[k] = money(r[k])
    return dict(inv, warnings=warnings)

# ---------------------------------------------------------------- drafts and booking

def suggest(s, r):
    """Product for an invoice line: the user's earlier choice, else the only product with that exact name."""
    key = (fold(r['name']), r['unit'])
    old = s.db.execute('SELECT m.* FROM sale_names m LEFT JOIN products p ON p.id=m.product WHERE m.name=? AND m.unit=? AND (m.product=0 OR p.id IS NOT NULL)', key).fetchone()
    if old: return dict(product=old['product'], factor=old['factor'])
    stock = [p for p in s.stock() if p['q'] > 0]; local = translate(s.db, {p['name'] for p in stock})
    same = [p for p in stock if key[0] in {fold(x) for x in (p['sku'], p['name'], *local[p['name']])}]
    return dict(product=same[0]['id'], factor='1' if same[0]['unit'] == r['unit'] else '') if len(same) == 1 else dict(product=None, factor='')

def upload(s, raw, name):
    db = s.db; sha = hashlib.sha256(raw).hexdigest()
    old = db.execute("SELECT * FROM sale_invoices WHERE sha=? AND status IN ('draft','active') ORDER BY status", (sha,)).fetchone()
    if old and old['status'] == 'draft': return load(s, old['id'])
    if old: raise ValueError('INV_DUPLICATE')
    inv = dict(check(read(raw)), source=str(name)[:255])
    if inv['number'] and inv['date']:
        twin = db.execute("SELECT status FROM sale_invoices WHERE number=? AND date=? AND status IN ('draft','active')", (inv['number'], inv['date'])).fetchone()
        if twin: raise ValueError('INV_DUPLICATE' if twin['status'] == 'active' else 'DUPLICATE_DRAFT')
    with db:
        ident = db.execute("INSERT INTO sale_invoices(number,date,status,created,sha,body) VALUES(?,?,'draft',?,?,?)", (inv['number'], inv['date'], now(), sha, json.dumps(inv, ensure_ascii=False))).lastrowid
        guard.audit(db, 'sinv_draft', inv['number'])
    return load(s, ident)

def get(db, ident, status):
    r = db.execute('SELECT * FROM sale_invoices WHERE id=? AND status=?', (int(ident), status)).fetchone()
    if not r: raise ValueError('INVALID_DRAFT')
    return r

def load(s, ident):
    inv = json.loads(get(s.db, ident, 'draft')['body'])
    return dict(inv, id=int(ident), lines=[suggest(s, r) for r in inv['rows']])

def share(total, weights):
    """Split an amount by weights so that the parts add up exactly."""
    whole, done, cum, out = sum(weights), 0, 0, []
    for w in weights:
        cum += w; target = int((D(total) * cum / whole).quantize(ONE, rounding=ROUND_HALF_UP)) if whole else 0
        out.append(target - done); done = target
    return out

def book(s, inv, lines, expense, rates):
    """Take the goods out of stock inside the caller's transaction. Lines that cannot be booked carry an error."""
    if len(lines) != len(inv['rows']): raise ValueError('INVALID_DRAFT')
    db, out, expense = s.db, [], money(expense or 0); title = f"№ {inv['number']} · {inv['buyer']['name']}"
    for r, l in zip(inv['rows'], lines):
        x = dict(op=None, cost=0, qty=0, error=''); out.append(x)
        if l.get('product') is None: x['error'] = 'INV_CHOOSE'; continue
        if int(l['product']) == 0:  # a service: revenue without stock
            x['op'] = s.op('sale', title + ' · ' + r['name'], r['net']); continue
        p = db.execute('SELECT * FROM products WHERE id=?', (int(l['product']),)).fetchone()
        if not p: raise ValueError('INVALID_DRAFT')
        factor = '1' if p['unit'] == r['unit'] else str(l.get('factor') or '').strip()
        if not factor or num(factor) <= 0: x['error'] = 'INV_FACTOR'; continue
        x['qty'] = qty((num(r['qty']) * num(factor)).quantize(D('1e-6'), rounding=ROUND_HALF_UP))
        left = db.execute('SELECT COALESCE(SUM(q),0) FROM lots WHERE product=?', (p['id'],)).fetchone()[0]
        if left < x['qty']: x.update(error='INSUFFICIENT_STOCK', left=left); continue
        x['op'] = s.op('sale', title, r['net']); x['cost'] = s.take(p['id'], x['qty'], x['op'])
    nets = [r['net'] for r in inv['rows']]
    total = sale_terms(sum(x['cost'] for x in out), expense, num(rates['markup']), num(rates['tax']), sum(nets))
    for x, net, e in zip(out, nets, share(expense, nets)): x.update(revenue=net, expense=e, profit=net - x['cost'] - e)
    # Tax is due on the invoice as a whole; a line sold at a loss lowers it.
    for x, tax in zip(out, share(total['tax'], [max(0, x['profit']) for x in out])):
        x['tax'] = tax
        if x['op']: db.execute('UPDATE ops SET cost=?,expense=?,tax=? WHERE id=?', (x['cost'], x['expense'], tax, x['op']))
    return dict(total, lines=out, vat=sum(r['vat'] for r in inv['rows']), total=sum(r['total'] for r in inv['rows']), ready=not any(x['error'] for x in out))

def quote(s, a, rates):
    """The result of booking, computed by booking and rolling back."""
    inv = json.loads(get(s.db, a['id'], 'draft')['body'])
    s.db.execute('BEGIN')
    try: return book(s, inv, a['lines'], a.get('expense'), rates)
    finally: s.db.rollback()

def approve(s, a, rates):
    if a.get('reviewed') is not True: raise ValueError('REVIEW_REQUIRED')
    db = s.db
    with db:
        db.execute('BEGIN IMMEDIATE'); ident = int(a['id']); inv = json.loads(get(db, ident, 'draft')['body'])
        # Only what could not be read from the file may be typed in.
        for k in ('number', 'date'): inv[k] = inv[k] or flat(a.get(k))
        if not inv['number'] or day(inv['date']) != inv['date'] or not inv['date'] or inv['date'] > date.today().isoformat(): raise ValueError('INV_HEADER')
        if db.execute("SELECT 1 FROM sale_invoices WHERE number=? AND date=? AND status='active'", (inv['number'], inv['date'])).fetchone(): raise ValueError('INV_DUPLICATE')
        result = book(s, inv, a['lines'], a.get('expense'), rates)
        if not result['ready']: raise ValueError(next(x['error'] for x in result['lines'] if x['error']))
        for r, l, x in zip(inv['rows'], a['lines'], result['lines']):
            db.execute('UPDATE ops SET invoice=?,day=? WHERE id=?', (ident, inv['date'], x['op']))
            db.execute('INSERT OR REPLACE INTO sale_names VALUES(?,?,?,?)', (fold(r['name']), r['unit'], int(l['product']), str(l.get('factor') or '1')))
        db.execute("UPDATE sale_invoices SET status='active',number=?,date=?,body=? WHERE id=?", (inv['number'], inv['date'], json.dumps(dict(inv, result=result), ensure_ascii=False), ident))
        guard.audit(db, 'sinv_approved', inv['number'])
    return True

def discard(s, ident):
    with s.db:
        r = get(s.db, ident, 'draft'); s.db.execute("UPDATE sale_invoices SET status='discarded' WHERE id=?", (r['id'],)); guard.audit(s.db, 'sinv_discarded', r['number'])
    return True

def cancel(s, ident, reason):
    """Undo a booked invoice: the goods return to the same lots at the same cost."""
    if not str(reason or '').strip(): raise ValueError('REASON_REQUIRED')
    db = s.db
    with db:
        db.execute('BEGIN IMMEDIATE'); r = get(db, ident, 'active'); back = s.op('sale_cancel', f"№ {r['number']} | {reason}")
        for m in db.execute("SELECT m.* FROM movements m JOIN ops o ON o.id=m.op WHERE o.invoice=? AND o.kind='sale'", (r['id'],)).fetchall():
            db.execute('UPDATE lots SET q=q-?,value=value-? WHERE id=?', (m['q'], m['value'], m['lot']))
            db.execute('INSERT INTO movements(op,lot,q,value) VALUES(?,?,?,?)', (back, m['lot'], -m['q'], -m['value']))
        db.execute("UPDATE ops SET kind='sale_void' WHERE invoice=? AND kind='sale'", (r['id'],))
        db.execute("UPDATE sale_invoices SET status='cancelled',reason=? WHERE id=?", (str(reason), r['id'])); guard.audit(db, 'sinv_cancelled', r['number'], str(reason))
    return True

def listing(db):
    out = []
    for r in db.execute("SELECT * FROM sale_invoices WHERE status<>'discarded' ORDER BY id DESC"):
        b = json.loads(r['body']); x = b.get('result') or {}
        out.append(dict(id=r['id'], number=r['number'], date=r['date'], status=r['status'], created=r['created'], reason=r['reason'], buyer=b['buyer'], contract=b['contract'], source=b['source'],
                        total=sum(v['total'] for v in b['rows']), vat=sum(v['vat'] for v in b['rows']), revenue=sum(v['net'] for v in b['rows']), **{k: x.get(k) for k in ('cost', 'expense', 'tax', 'net')},
                        rows=[dict(v, **{k: y.get(k) for k in ('cost', 'profit')}) for v, y in itertools.zip_longest(b['rows'], x.get('lines') or [], fillvalue={})]))
    return out

def action(s, k, a, rates):
    if k == 'sinv_upload':
        import base64
        return upload(s, base64.b64decode(a['data']), a['name'])
    if k == 'sinv_load': return load(s, a['id'])
    if k == 'sinv_quote': return quote(s, a, rates)
    if k == 'sinv_approve': return approve(s, a, rates)
    if k == 'sinv_discard': return discard(s, a['id'])
    if k == 'sinv_cancel': return cancel(s, a['id'], a['reason'])
    raise ValueError('Unknown action')
