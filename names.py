"""Product names in the interface language.

The stored name (usually Russian, straight from the declaration) is never changed.
Translations come from, in order: a name entered by the user, the glossary in
product_names.json, the original. Everything works offline.
"""
import json, re
from pathlib import Path

def flat(s): return re.sub(r'\s+', ' ', str(s or '')).strip()
def fold(s): return flat(s).casefold().replace('ё', 'е')

RULES = [(re.compile(r['ru'].replace('ё', 'е')), r['uz']) for r in
         json.loads((Path(__file__).resolve().parent / 'product_names.json').read_text(encoding='utf-8'))]

def setup(db):
    db.execute('CREATE TABLE IF NOT EXISTS name_translations(source TEXT PRIMARY KEY, uz TEXT NOT NULL, ru TEXT NOT NULL, cyr TEXT NOT NULL)')

def glossary(source):
    text = fold(source)
    for pattern, uz in RULES:
        m = pattern.search(text)
        if m:
            uz = re.sub(r'\[([^\[\]]*\{(\w+)\}[^\[\]]*)\]', lambda o: o[1].replace('{%s}' % o[2], m[o[2]]) if m[o[2]] else '', uz)
            return flat(uz)
    return ''

PAIRS = {'sh': 'ш', 'ch': 'ч', 'yo': 'ё', 'yu': 'ю', 'ya': 'я', 'ye': 'е', "o'": 'ў', "g'": 'ғ'}
SINGLE = dict(zip('abdefghijklmnopqrstuvxyz', 'абдефгҳижклмнопқрстувхйз'))

def to_cyrillic(text):
    """Uzbek Latin to Cyrillic. Abbreviations (EVA, PVC) and model codes stay Latin."""
    def word(match):
        w = match[0]
        if len(w) > 1 and w.isupper() or re.search(r'\d', w): return w
        out, i, low = '', 0, w.lower()
        while i < len(w):
            # "yo'" is y + o', not yo + apostrophe
            pair = low[i:i+2] if not (low[i:i+2] == 'yo' and low[i+2:i+3] == "'") else ''
            if pair in PAIRS: c, step = PAIRS[pair], 2
            elif low[i] == 'e': c, step = ('э' if i == 0 or low[i-1] in "aeiou'" else 'е'), 1
            elif low[i] == "'": c, step = 'ъ', 1
            else: c, step = SINGLE.get(low[i], low[i]), 1
            out += c.upper() if w[i].isupper() else c
            i += step
        return out
    text = re.sub("[‘’ʻʼ`´]", "'", text)
    return re.sub(r"[A-Za-z0-9']+", word, text)

def translate(db, sources):
    """{source: [uz, ru, uz-Cyrillic]} in the same order as translations.json."""
    manual = {r['source']: r for r in db.execute('SELECT * FROM name_translations')}
    out = {}
    for s in sources:
        m = manual.get(flat(s))
        uz = (m and m['uz']) or glossary(s)
        cyr = (m and m['cyr']) or (to_cyrillic(uz) if uz else '')
        out[s] = [uz or s, (m and m['ru']) or s, cyr or s]
    return out

def entry(db, source):
    """What the user typed and what the glossary suggests, for the edit form."""
    m = db.execute('SELECT * FROM name_translations WHERE source=?', (flat(source),)).fetchone()
    uz = glossary(source)
    return dict(source=source, manual=[m['uz'], m['ru'], m['cyr']] if m else ['', '', ''], auto=[uz, source, to_cyrillic(uz)])

def save(db, source, values):
    if not flat(source): raise ValueError('Name required')
    values = [flat(v)[:500] for v in values]
    if len(values) != 3: raise ValueError('Invalid name')
    with db:
        if any(values): db.execute('INSERT OR REPLACE INTO name_translations VALUES(?,?,?,?)', (flat(source), *values))
        else: db.execute('DELETE FROM name_translations WHERE source=?', (flat(source),))
    return True
