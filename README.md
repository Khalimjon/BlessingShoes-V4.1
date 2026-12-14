# BlessingShoes V4.1

A local Windows inventory, invoice and customs management app.

Run `START.bat` after installing Python 3. The app runs on http://127.0.0.1:8775.
Back up your existing database before running another version. The database lives under
`%LOCALAPPDATA%/BlessingShoes/` and is not included. Test with a separate database copy.

The public edition does not ship real company identifiers, files, or records.
For bank/customs validation, set the following variables locally before running the app:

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
