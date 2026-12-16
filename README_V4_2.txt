BLESSING SHOES V4.2
Startup makes before_v4_2.sqlite3 if a database exists and that backup does not yet exist. Existing data is kept; only new tables (settings, name_translations) are added.
Sidebar: related pages are tabs. Kirim = new receipt, drafts, documents, customs; Ombor = balance, movements; Xaridlar = invoices, logistics.
Declarations: several PDFs at once; any number of goods (continuation sheets); incomplete declarations (type ND) are accepted with a warning; payment code 12 goes into fees; a second declaration for the same invoice gives a warning. Quantity uses the supplementary unit (m2, pcs) when the declaration has one.
Statistics: imports are dated by declaration date, sales by booking date; cancelled receipts are excluded. Deltas compare with the preceding period of the same length.
Product names: the stored name never changes. Translations: the user's own (pencil button in Ombor), then product_names.json, then the original. Uzbek Cyrillic is derived from Uzbek Latin.
