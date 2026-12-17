# BlessingShoes V4.4

A local Windows inventory, invoice and customs management app.

Run `START.bat` after installing Python 3. The app runs on http://127.0.0.1:8775.
Back up your existing database before running another version. The database lives under
`%LOCALAPPDATA%/BlessingShoes/` and is not included. Test with a separate database copy.

The public edition does not ship real company identifiers, files, or records.
For bank/customs validation enter the company TIN and bank account in Settings (stored only in the
local database), or set these variables before running the app; the variables take priority:

- `BLESSING_BANK_ACCOUNT`: bank account number
- `BLESSING_TIN`: company taxpayer number (9 digits)

Example for the current Command Prompt window (replace placeholders locally):

```bat
set BLESSING_BANK_ACCOUNT=YOUR_ACCOUNT_NUMBER
set BLESSING_TIN=YOUR_9_DIGIT_TIN
START.bat
```

Do not put real values, bank statements, invoices, or customs declarations in this repository.
See README_V4_1.txt for release notes.

V4.2: `README_V4_2.txt`. V4.3: sale price = (landed cost + selling expenses) + markup (5% by default), profit tax (15% by default) is taken from the profit only; both rates are in Settings. Earlier sales are kept without tax. V4.4: sales from electronic invoices (hisobvaraq-faktura): JSON, ZIP, Excel or text PDF, see `sales_invoice.py`. `START.bat` installs the new `pdfplumber` dependency on the first start (internet needed once).

Tests: `python -m unittest test_app`.
