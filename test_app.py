"""Run: python -m unittest test_app   (synthetic data only, no real declarations)"""
import io, json, tempfile, unittest, zipfile
from decimal import Decimal
from pathlib import Path
from pypdf import PdfWriter
from pypdf.generic import ArrayObject, DecodedStreamObject, DictionaryObject, FloatObject, NameObject, TextStringObject
import names, stats
import sales_invoice as si
import safety_import as guard
from core import Store, calculate_import, goods_line, read_pdf

TIN = '123456789'
LETTERS = [chr(c) for c in range(0x410, 0x450)] + ['№']

def stream_text(text):
    """Show text with a font whose single-byte codes map to Cyrillic through ToUnicode."""
    codes = {c: 128 + i for i, c in enumerate(LETTERS)}
    return ''.join(f'{codes.get(c, ord(c)):02x}' for c in text), codes

def make_pdf(path, sheets):
    """Every sheet is (stored values, printed values) - they differ like in the real form."""
    w = PdfWriter()
    for stored, printed in sheets:
        page = w.add_blank_page(600, 800); annots = ArrayObject()
        for key, shown in printed.items():
            hexa, codes = stream_text(shown)
            cmap = DecodedStreamObject(); pairs = {**{i: i for i in range(32, 127)}, **{v: ord(k) for k, v in codes.items()}}
            items = list(pairs.items())
            body = ''.join(f'{len(items[i:i+90])} beginbfchar\n' + ''.join(f'<{a:02X}> <{b:04X}>\n' for a, b in items[i:i+90]) + 'endbfchar\n' for i in range(0, len(items), 90))
            cmap.set_data(('/CIDInit /ProcSet findresource begin 12 dict begin begincmap 1 begincodespacerange <00> <FF> endcodespacerange\n' + body + 'endcmap end end').encode())
            font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica'), NameObject('/ToUnicode'): w._add_object(cmap)})
            ap = DecodedStreamObject(); ap.set_data(f'BT /F 10 Tf 2 2 Td <{hexa}> Tj ET'.encode())
            ap.update({NameObject('/Type'): NameObject('/XObject'), NameObject('/Subtype'): NameObject('/Form'), NameObject('/BBox'): ArrayObject(map(FloatObject, (0, 0, 500, 20))),
                       NameObject('/Resources'): DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F'): font})})})
            annots.append(w._add_object(DictionaryObject({NameObject('/Type'): NameObject('/Annot'), NameObject('/Subtype'): NameObject('/Widget'), NameObject('/T'): TextStringObject(key), NameObject('/V'): TextStringObject(stored.get(key, shown)),
                NameObject('/Rect'): ArrayObject(map(FloatObject, (0, 0, 500, 20))), NameObject('/AP'): DictionaryObject({NameObject('/N'): w._add_object(ap)})})))
        page[NameObject('/Annots')] = annots
    w.write(path)

def item(s, hs, name, usd, net, taxes):
    out = {'g33' + s: hs, 'g31' + (s or 'name'): name, 'g42' + s: usd, 'g38' + s: net, 'g35' + s: net, 'g44' + s: 'ИНВ № X1 от 01.02.2026'}
    for j, (code, amount, status) in enumerate(taxes): out.update({f'g47{s}type{j}': code, f'g47{s}sum{j}': amount, f'g47{s}sp{j}': status})
    return out

def declaration(path, kind='ИМ', last_vat='36'):
    head = {'g7': '30009 / 02.02.2026 / 0000001', 'g1a': kind, 'g1b': '40', 'g22a': '840', 'g22b': '60', 'g23': '1/ 10', 'g5': '6', 'g8code2': 'ID ' + TIN, 'g8address': 'BLESSING SHOES', 'g2address': 'SUPPLIER',
            'paymno0': '10', 'paymsum0': '100', 'paymno1': '29', 'paymsum1': last_vat}
    first = {**head, **item('', '1000000001', 'one - 10 kg', '10', '10', [('10', '100', 'БН'), ('12', '5', 'БН'), ('29', '6', 'БН')])}
    two = {k: v for i, s in enumerate('012') for k, v in item(s, f'100000000{i+2}', f'item {i+2}', '10', '10', [('29', '6', 'БН')]).items()}
    three = {k: v for i, s in enumerate('01') for k, v in item(s, f'100000000{i+5}', f'item {i+5}', '10', '10', [('29', '6', 'БН')]).items()}
    make_pdf(path, [(first, first), (two, two), (two, three)])

class Declarations(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(); self.pdf = Path(self.dir.name) / 'd.pdf'; guard.TIN = TIN
    def tearDown(self): self.dir.cleanup()
    def test_continuation_sheets_are_read_from_printed_text(self):
        declaration(self.pdf); ref, meta, rows = read_pdf(self.pdf); guard.validate_pdf(self.pdf, ref, meta, rows)
        self.assertEqual([r['hs'] for r in rows], [f'100000000{i}' for i in range(1, 7)])
        self.assertEqual((ref, rows[0]['fee'], rows[0]['invoice_ref']), ('30009/02.02.2026/0000001', '105', 'X1'))
    def test_tax_total_must_match(self):
        declaration(self.pdf, last_vat='35')
        with self.assertRaisesRegex(ValueError, 'TAX_MISMATCH'): guard.validate_pdf(self.pdf, *read_pdf(self.pdf))
    def test_company_checks(self):
        declaration(self.pdf); args = read_pdf(self.pdf)
        for tin, code in (('', 'TIN_NOT_SET'), ('999999999', 'WRONG_COMPANY')):
            guard.TIN = tin
            with self.assertRaisesRegex(ValueError, code): guard.validate_pdf(self.pdf, *args)
    def test_not_a_pdf(self):
        self.pdf.write_bytes(b'nope')
        with self.assertRaisesRegex(ValueError, 'INVALID_PDF'): read_pdf(self.pdf)
    def test_quantity_and_unit(self):
        for desc, extra, want in [('1: 1. Ткань - 500м2, ширина 1,40 м', '500м2', ('Ткань', '500', 'm²')), ('1: 1. Машина - 7 комп., новая', '7шт', ('Машина', '7', 'pcs')),
                                  ('1: 1. Пресс-формы - 78шт, размеры 24-44', '', ('Пресс-формы', '78', 'pcs')), ('1: 1. Листы шириной 1,50м - 12,5кг, гибкие', '', ('Листы шириной 1,50м', '12.5', 'kg')),
                                  ('1: 1. Зонты, всего 2шт: вес: 240кг.', '2шт', ('Зонты', '2', 'pcs')), ('1: 1. Клей жидкий', '', ('Клей жидкий', '99', 'kg'))]:
            self.assertEqual(goods_line(desc, extra, '99'), want)

class Database(unittest.TestCase):
    def setUp(self):
        self.s = Store(':memory:'); self.db = self.s.db; guard.setup(self.db); names.setup(self.db)
    def tearDown(self): self.db.close()
    def receive(self, ref, kind='ИМ', usd='10'):
        rows = calculate_import([dict(hs='1000000001', name='Каблук', unit='kg', qty='10', invoice=usd, rate='10', duty='20', vat='30', fee='5', exempt='0', taxes=[], raw='ИНВ № X1 от 01.02.2026')])
        rows[0]['product'] = self.s.product(ref, 'Каблук', '1000000001', 'kg')
        meta = dict(supplier='S', kind=kind, full_due='', approved_rows=rows); self.s.receipt(rows, ref, meta); return dict(ref='other', meta=meta, rows=rows)
    def test_same_invoice_and_incomplete_declaration_warn(self):
        body = self.receive('30009/02.02.2026/1', 'НД')
        self.assertEqual(guard.warnings(self.db, body), [['W_INCOMPLETE', '—'], ['W_SAME_INVOICE', '30009/02.02.2026/1']])
        guard.cancel(self.s, 1, 'x'); self.assertEqual([w[0] for w in guard.warnings(self.db, body)], ['W_INCOMPLETE'])
    def test_statistics(self):
        self.receive('30009/02.02.2026/1'); self.receive('30009/02.03.2026/2', usd='12'); self.receive('30009/02.03.2026/3')
        guard.cancel(self.s, 3, 'x'); self.s.sale(1, '5', '100', '')
        r = stats.report(self.db, {}); n = r['now']
        self.assertEqual((n['declarations'], n['usd'], n['goods'], n['customs']), (2, 2200, 22000, 11000))
        self.assertEqual((n['sales'], n['revenue'], n['gross'], r['previous']), (1, 10000, 10000 - 6250, None))
        self.assertEqual((r['prices'][0]['first'], r['prices'][0]['last'], r['stock_value']), (1, 1.2, 6250 + 14500))
        self.assertEqual(sum(a['value'] for a in r['ages']), r['stock_value'])
        feb = stats.report(self.db, dict(start='2026-02-01', end='2026-02-28')); self.assertEqual((feb['now']['usd'], feb['now']['sales'], len(feb['trend'])), (1000, 0, 28))
        with self.assertRaisesRegex(ValueError, 'BAD_PERIOD'): stats.report(self.db, dict(start='2026-03-01', end='2026-02-01'))
        self.assertTrue(stats.export(self.db, {}, lambda x: names.translate(self.db, x), 0).startswith(b'PK'))
    def test_sale_price_and_profit_tax(self):
        self.receive('30009/02.02.2026/1')  # 10 kg, landed cost 125.00
        q = self.s.quote(1, '10', '75', '', '5', '15')
        self.assertEqual(q, dict(cost=12500, expense=7500, base=20000, suggested=21000, revenue=21000, profit=1000, tax=150, net=850))
        loss = self.s.quote(1, '10', '75', '190', '5', '15'); self.assertEqual((loss['profit'], loss['tax'], loss['net'], loss['suggested']), (-1000, 0, -1000, 21000))
        self.assertEqual(self.s.stock()[0]['q'], 10_000_000)  # a quote moves nothing
        with self.assertRaisesRegex(ValueError, 'INSUFFICIENT_STOCK'): self.s.quote(1, '11')
        self.s.sale(1, '4', '', '', '30', '5', '15'); self.s.sale(1, '6', '100', '', '0', '5', '15')
        self.assertEqual([tuple(r) for r in self.db.execute("SELECT revenue,cost,expense,tax FROM ops WHERE kind='sale'")], [(8400, 5000, 3000, 60), (10000, 7500, 0, 375)])
        n = stats.report(self.db, {})['now']; self.assertEqual((n['gross'], n['expense'], n['tax'], n['net'], n['untaxed']), (5900, 3000, 435, 2465, 0))
    def test_names(self):
        self.assertEqual(names.translate(self.db, ['Каблук', 'EVA 5mm', 'Неизвестно']), {'Каблук': ['Poshna', 'Каблук', 'Пошна'], 'EVA 5mm': ['EVA 5mm'] * 3, 'Неизвестно': ['Неизвестно'] * 3})
        names.save(self.db, 'Неизвестно', ['Yo‘l, e’lon', '', '']); self.assertEqual(names.translate(self.db, ['Неизвестно'])['Неизвестно'], ['Yo‘l, e’lon', 'Неизвестно', 'Йўл, эълон'])
        names.save(self.db, 'Неизвестно', ['', '', '']); self.assertEqual(names.translate(self.db, ['Неизвестно'])['Неизвестно'][0], 'Неизвестно')
        self.assertEqual(names.glossary('Листы из вспененного полиэтилена EVA материал в рулонах шириной 1,50м'), 'Ko‘pikli polietilen (EVA) listlar, rulonda, eni 1,50 m')

BUYER = '987654321'
RATES = dict(markup='5', tax='15')

def factura(*goods, number='7', seller=TIN, buyer=BUYER, kind=0):
    """Operator JSON; goods are (name, unit, quantity, price), VAT is 10%."""
    rows = [dict(Name=n, PackageName=u, Count=q, Summa=p, DeliverySum=q * p, VatSum=q * p / 10, DeliverySumWithVat=q * p * 1.1) for n, u, q, p in goods]
    return json.dumps(dict(FacturaType=kind, FacturaDoc=dict(FacturaNo=number, FacturaDate='2026-03-05'), SellerTin=seller, BuyerTin=buyer, Buyer=dict(Name='B'), ProductList=dict(Products=rows))).encode()

def sheet(last='220,00', buyer_side=BUYER, seller_side=TIN):
    """The printed form as a grid: merged titles, a sub-title row, column numbers, a total row."""
    return [['Счет - фактура № 29 от 15.05.2026г.'], ['Договор № 33 от 23.04.2026'], ['Поставщик: A', '', '', '', 'Покупатель: B'], ['ИНН: ' + seller_side, '', '', '', 'ИНН: ' + buyer_side],
            ['№', 'Наименование товаров', 'Ед. изм.', 'Кол-во', 'Цена', 'Стоимость поставки', 'НДС', '', 'Стоимость поставки с учетом НДС'], ['', '', '', '', '', '', 'Ставка', 'Сумма', ''],
            ['1', '2', '3', '4', '5', '6', '7', '8', '9'], ['1', 'Туфли', 'пара', '2,000', '50,00', '100,00', '10%', '10,00', '110,00'], ['2', 'Сапоги', 'пара', '1', '100,00', '100,00', '10%', '10,00', '110,00'], ['Всего', '', '', '', '', '', '', '', last]]

class Invoices(unittest.TestCase):
    setUp, tearDown, receive = Database.setUp, Database.tearDown, Database.receive
    def start(self, *goods, **k): guard.TIN = TIN; si.setup(self.db); return si.upload(self.s, factura(*goods, **k), 'f.json')
    def fails(self, code, f, *a, **k):
        with self.assertRaisesRegex(ValueError, code): f(*a, **k)
    def test_numbers(self):
        for text, want in [('1 800 000,50', ['1800000.50']), ('1,800,000.50', ['1800000.50']), ('1.800.000', ['1800000']), ('1,800', ['1.800', '1800']), ('0,500', ['0.500']), ('12%', ['12']), ('Без НДС', ['0']), ('x', []), ('', [])]:
            self.assertEqual(si.readings(text), [Decimal(x) for x in want], text)
        self.fails('INV_RETURN', si.readings, '-5')
        self.assertEqual([si.unit(x) for x in ('пара (2 шт)', 'Juft', 'дона', 'кв.м', '1 кг', 'метр', '10 шт (упаковка)')], ['пара (2 шт)', 'pair', 'pcs', 'm²', 'kg', 'm', '10 шт (упаковка)'])
    def test_printed_form(self):
        guard.TIN = TIN; inv = si.check(si.from_excel([sheet()]))
        self.assertEqual((inv['number'], inv['date'], inv['buyer'], inv['warnings']), ('29', '2026-05-15', dict(name='B', tin=BUYER), []))
        self.assertEqual([(r['name'], r['unit'], r['qty'], r['price'], r['net'], r['vat'], r['total']) for r in inv['rows']], [('Туфли', 'pair', '2', 5000, 10000, 1000, 11000), ('Сапоги', 'pair', '1', 10000, 10000, 1000, 11000)])
        self.fails('INV_TOTAL', si.check, si.from_excel([sheet('330,00')]))  # a line is missing
        self.fails('INV_NO_SELLER', si.check, si.from_excel([sheet(buyer_side=TIN, seller_side='')]))
        self.fails('INV_INCOMING', si.check, si.from_excel([sheet(buyer_side=TIN, seller_side=BUYER)]))
    def test_files(self):
        guard.TIN = TIN; b = io.BytesIO()
        with zipfile.ZipFile(b, 'w') as z: z.writestr('a/sign.p7s', 'x'); z.writestr('a/doc.json', factura(('T', 'пара', 1, 5)))
        self.assertEqual(si.check(si.read(b.getvalue()))['rows'][0]['total'], 550)
        self.fails('INV_FORMAT', si.read, b'hello'); self.fails('INV_NOT_INVOICE', si.read, b'{"a": 1}'); self.fails('INVALID_PDF', si.read, b'%PDF-1.4 broken')
        self.fails('INV_KIND', si.read, factura(('T', 'пара', 1, 5), kind=1)); self.fails('INV_RETURN', si.read, factura(('T', 'пара', -1, 5)))
    def test_booking_and_cancelling(self):
        self.receive('30009/02.02.2026/1')  # 10 kg for 125.00
        inv = self.start(('Туфли', 'пара', 4, 50), ('Туфли', 'пара', 2, 10), ('Доставка', 'услуга', 1, 30))
        self.assertEqual([l['product'] for l in inv['lines']], [None] * 3)
        a = dict(id=inv['id'], reviewed=True, expense='25', lines=[dict(product=1, factor='1'), dict(product=1, factor='4'), dict(product=0)])
        q = si.quote(self.s, a, RATES)
        self.assertEqual([x['error'] for x in q['lines']], ['', 'INSUFFICIENT_STOCK', '']); self.fails('INSUFFICIENT_STOCK', si.approve, self.s, a, RATES)
        self.assertEqual(si.quote(self.s, dict(a, lines=[dict(product=1, factor=''), dict(product=None), dict(product=0)]), RATES)['ready'], False)
        a['lines'][1]['factor'] = '2'; q = si.quote(self.s, a, RATES)
        # 200 + 20 + 30 = 250 without VAT; cost 4 kg + 4 kg = 100; expenses 25; tax 15% of 125
        self.assertEqual((q['revenue'], q['vat'], q['cost'], q['profit'], q['tax'], q['net'], q['ready']), (25000, 2500, 10000, 12500, 1875, 10625, True))
        self.assertLess(q['lines'][1]['profit'], 0); self.assertEqual(q['lines'][1]['tax'], 0)
        self.assertEqual((self.s.stock()[0]['q'], self.db.execute("SELECT COUNT(*) FROM ops WHERE kind='sale'").fetchone()[0]), (10_000_000, 0))  # a quote moves nothing
        self.fails('REVIEW_REQUIRED', si.approve, self.s, dict(a, reviewed=False), RATES); si.approve(self.s, a, RATES)
        self.assertEqual((self.s.stock()[0]['q'], self.s.stock()[0]['value']), (2_000_000, 2500))
        n = stats.report(self.db, dict(start='2026-03-05', end='2026-03-05'))['now']  # dated by the invoice
        self.assertEqual((n['sales'], n['revenue'], n['cost'], n['expense'], n['tax'], n['net']), (1, 25000, 10000, 2500, 1875, 10625))
        self.fails('INV_DUPLICATE', self.start, ('Туфли', 'пара', 4, 50))
        self.assertEqual(self.start(('туфли', 'жуфт', 1, 5), number='8')['lines'], [dict(product=1, factor='2')])  # the last choice is remembered
        self.fails('USED_STOCK', guard.cancel, self.s, 1, 'x'); si.cancel(self.s, inv['id'], 'x')
        self.assertEqual((self.s.stock()[0]['q'], self.s.stock()[0]['value'], stats.report(self.db, {})['now']['sales']), (10_000_000, 12500, 0))
        self.fails('INVALID_DRAFT', si.cancel, self.s, inv['id'], 'x'); self.start(('Туфли', 'пара', 4, 50))  # may be loaded again
        guard.cancel(self.s, 1, 'x'); self.assertEqual(self.s.stock()[0]['q'], 0)
    def test_shares_add_up(self):
        for total, weights in ((100, [1, 1, 1]), (7, [3, 0, 5, 9]), (0, [1, 2]), (5, [0, 0])): self.assertEqual(sum(si.share(total, weights)), total if sum(weights) else 0)

if __name__ == '__main__': unittest.main()
