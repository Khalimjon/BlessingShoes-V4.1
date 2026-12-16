"""Run: python -m unittest test_app   (synthetic data only, no real declarations)"""
import tempfile, unittest
from pathlib import Path
from pypdf import PdfWriter
from pypdf.generic import ArrayObject, DecodedStreamObject, DictionaryObject, FloatObject, NameObject, TextStringObject
import names, stats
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

if __name__ == '__main__': unittest.main()
