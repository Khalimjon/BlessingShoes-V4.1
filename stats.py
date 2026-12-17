"""Business statistics: sales, imports, customs burden and stock for one period.

All money is in tiyin (1/100 UZS) and USD cents, as everywhere else in the app.
Sales are dated by booking (by invoice date when booked from an invoice), imports by the customs declaration date.
Cancelled receipts are excluded.
"""
import io, json, re
from datetime import date, timedelta
from core import money, num
from performance import bounds

AGES = [(0, 30), (31, 90), (91, 180), (181, None)]
PARTS = ('goods', 'duty', 'vat', 'fee')

def declaration_date(d):
    m = re.search(r'/(\d{2})\.(\d{2})\.(\d{4})/', d['logical_ref'] or d['ref'])
    return f'{m[3]}-{m[2]}-{m[1]}' if m else d['created'][:10]

def import_lines(db):
    out = []
    for d in db.execute('SELECT * FROM docs WHERE id NOT IN (SELECT doc FROM cancellations) ORDER BY id'):
        for r in json.loads(d['meta']).get('approved_rows') or []:
            if 'invoice' not in r or 'rate' not in r: continue
            q = num(r['qty'])
            out.append(dict(doc=d['id'], ref=d['logical_ref'] or d['ref'], date=declaration_date(d), name=r['name'], unit=r['unit'], hs=r['hs'], qty=float(q),
                            usd=money(r['invoice']), goods=money(num(r['invoice']) * num(r['rate'])), duty=money(r.get('duty', 0)), vat=money(r.get('vat', 0)),
                            fee=money(r.get('fee', 0)), exempt=money(r.get('exempt', 0)), usd_unit=float(num(r['invoice']) / q), cost_unit=float(num(r['cost']) / q)))
    return out

def sale_lines(db):
    return [dict(r) for r in db.execute('''SELECT o.id, COALESCE('i'||o.invoice,o.id) sale, COALESCE(o.day,substr(o.created,1,10)) date, o.revenue, o.cost, COALESCE(o.expense,0) expense, COALESCE(o.tax,0) tax, o.tax IS NULL untaxed, COALESCE(p.name,o.note) name, COALESCE(p.unit,'') unit, COALESCE(-SUM(m.q),0)/1e6 qty
        FROM ops o LEFT JOIN movements m ON m.op=o.id LEFT JOIN lots l ON l.id=m.lot LEFT JOIN products p ON p.id=l.product WHERE o.kind='sale' GROUP BY o.id ORDER BY date,o.id''')]

def total(rows, *keys): return {k: sum(r[k] for r in rows) for k in keys}

def buckets(start, end):
    """Daily points up to 45 days, monthly beyond; empty periods are kept as zero."""
    daily = (end - start).days <= 45
    out, d = [], start if daily else start.replace(day=1)
    while d <= end:
        out.append(d.isoformat()[:10 if daily else 7])
        d = d + timedelta(1) if daily else (d.replace(day=28) + timedelta(4)).replace(day=1)
    return out

def report(db, a):
    sales, imports, today = sale_lines(db), import_lines(db), date.today()
    start, end = bounds(a)
    dates = [r['date'] for r in sales + imports]
    first = date.fromisoformat(start or min(dates, default=today.isoformat()))
    last = date.fromisoformat(end) if end else max([today, *map(date.fromisoformat, dates)])
    if first > last: raise ValueError('BAD_PERIOD')
    def within(rows, lo, hi): return [r for r in rows if lo.isoformat() <= r['date'] <= hi.isoformat()]
    def headline(lo, hi):
        s, i = within(sales, lo, hi), within(imports, lo, hi)
        v = {**total(s, 'revenue', 'cost', 'expense', 'tax', 'untaxed'), **total(i, 'usd', 'exempt', *PARTS)}
        gross = v['revenue'] - v['cost']
        return dict(v, gross=gross, net=gross - v['expense'] - v['tax'], sales=len({r['sale'] for r in s}), customs=v['duty'] + v['vat'] + v['fee'], declarations=len({r['doc'] for r in i}))
    days = (last - first).days + 1
    now = headline(first, last)
    # An open-ended period has nothing to compare with.
    previous = headline(first - timedelta(days), first - timedelta(1)) if start else None

    keys = buckets(first, last); size = len(keys[0])
    trend = {k: dict(revenue=0, gross=0, **dict.fromkeys(PARTS, 0)) for k in keys}
    S, I = within(sales, first, last), within(imports, first, last)
    for r in S:
        trend[r['date'][:size]]['revenue'] += r['revenue']; trend[r['date'][:size]]['gross'] += r['revenue'] - r['cost']
    for r in I:
        for k in PARTS: trend[r['date'][:size]][k] += r[k]

    def group(rows, key, *sums):
        out = {}
        for r in rows:
            g = out.setdefault(tuple(r[k] for k in key), dict({k: r[k] for k in key}, n=0, **dict.fromkeys(sums, 0)))
            g['n'] += 1
            for k in sums: g[k] += r[k]
        return list(out.values())
    top = sorted((dict(g, gross=g['revenue'] - g['cost']) for g in group(S, ('name', 'unit'), 'qty', 'revenue', 'cost')), key=lambda g: -g['gross'])
    burden = sorted(group(I, ('hs',), 'usd', 'exempt', *PARTS), key=lambda g: -g['goods'])

    # Price history of the same goods across declarations, oldest to newest in the period.
    prices = []
    for g in group(I, ('name', 'unit'), 'qty', 'usd'):
        h = sorted((r for r in I if (r['name'], r['unit']) == (g['name'], g['unit'])), key=lambda r: (r['date'], r['doc']))
        prices.append(dict(g, first=h[0]['usd_unit'], last=h[-1]['usd_unit'], cost=h[-1]['cost_unit'], last_date=h[-1]['date']))
    prices.sort(key=lambda g: -g['usd'])

    lots = [dict(r) for r in db.execute('''SELECT p.name, p.unit, l.q/1e6 qty, l.value, substr(o.created,1,10) date
        FROM lots l JOIN products p ON p.id=l.product JOIN ops o ON o.id=l.op WHERE l.q>0''')]
    ages = [dict(lo=lo, hi=hi, value=0, n=0) for lo, hi in AGES]
    for l in lots:
        age = max(0, (today - date.fromisoformat(l['date'])).days)
        a_ = next(x for x in ages if x['hi'] is None or age <= x['hi']); a_['value'] += l['value']; a_['n'] += 1
    stock = sorted(group(lots, ('name', 'unit'), 'qty', 'value'), key=lambda g: -g['value'])
    value = sum(l['value'] for l in lots)
    used = -db.execute('''SELECT COALESCE(SUM(m.value),0) FROM movements m JOIN ops o ON o.id=m.op WHERE m.value<0 AND o.kind IN ('sale','process')
        AND COALESCE(o.day,substr(o.created,1,10)) BETWEEN ? AND ?''', (first.isoformat(), last.isoformat())).fetchone()[0]
    return dict(start=first.isoformat(), end=last.isoformat(), days=days, now=now, previous=previous, trend=[dict(v, key=k) for k, v in trend.items()],
                top=top, burden=burden, prices=prices, stock=stock, ages=ages, stock_value=value, used=used, cover=round(value * days / used) if used else None)

def export(db, a, names, lang):
    """The same report as a workbook; money in UZS and USD, not tiyin."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    r = report(db, a); w = Workbook(); w.remove(w.active)
    title = lambda s: names([s])[s][lang]
    def sheet(name, head, rows):
        s = w.create_sheet(name); s.append(head)
        for row in rows: s.append(row)
        for c in s[1]: c.font = Font(bold=True)
        s.freeze_panes = 'A2'
        for i, _ in enumerate(head): s.column_dimensions[chr(65 + i)].width = 60 if head[i] == 'Product' else 18
        for line in s.iter_rows(min_row=2):
            for c in line:
                if isinstance(c.value, str): c.data_type = 's'
                elif isinstance(c.value, float): c.number_format = '#,##0.00'
    n = r['now']; p = r['previous'] or {}
    sheet('Summary', ['Indicator', r['start'] + ' - ' + r['end'], 'Previous period'],
          [[label, n[k] / d, p[k] / d if p else None] for label, k, d in [('Sales, UZS', 'revenue', 100), ('Cost of sales, UZS', 'cost', 100), ('Gross profit, UZS', 'gross', 100), ('Selling expenses, UZS', 'expense', 100), ('Profit tax, UZS', 'tax', 100), ('Net profit from sales, UZS', 'net', 100), ('Sales count', 'sales', 1),
           ('Import, USD', 'usd', 100), ('Import, UZS', 'goods', 100), ('Duty, UZS', 'duty', 100), ('VAT, UZS', 'vat', 100), ('Fees, UZS', 'fee', 100), ('Exemptions, UZS', 'exempt', 100), ('Declarations', 'declarations', 1)]]
          + [['Stock value now, UZS', r['stock_value'] / 100, None]])
    sheet('Trend', ['Period', 'Sales', 'Gross profit', 'Import goods', 'Duty', 'VAT', 'Fees'], [[t['key'], *(t[k] / 100 for k in ('revenue', 'gross', *PARTS))] for t in r['trend']])
    sheet('Sold products', ['Product', 'Unit', 'Quantity', 'Sales', 'Cost', 'Gross profit'], [[title(t['name']), t['unit'], t['qty'], t['revenue'] / 100, t['cost'] / 100, t['gross'] / 100] for t in r['top']])
    sheet('Import prices', ['Product', 'Unit', 'Quantity', 'USD', 'First USD/unit', 'Last USD/unit', 'Last cost UZS/unit'], [[title(t['name']), t['unit'], t['qty'], t['usd'] / 100, t['first'], t['last'], t['cost']] for t in r['prices']])
    sheet('Customs by HS', ['HS', 'Goods UZS', 'Duty', 'VAT', 'Fees', 'Exemptions'], [[t['hs'], *(t[k] / 100 for k in (*PARTS, 'exempt'))] for t in r['burden']])
    sheet('Stock', ['Product', 'Unit', 'Quantity', 'Value UZS'], [[title(t['name']), t['unit'], t['qty'], t['value'] / 100] for t in r['stock']])
    b = io.BytesIO(); w.save(b); return b.getvalue()
