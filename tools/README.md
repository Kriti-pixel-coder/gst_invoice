# Synthetic invoice generator

Makes 150 fake GST purchase invoices (text PDFs, scanned PDFs and phone-style photos),
each with an answer key, and plants known errors in 44 of them.

## Run

From the project root, with the virtual environment active:

    pip install reportlab pymupdf pillow numpy pytest
    python -m tools.generate_invoices --count 150 --seed 42 --out data/samples
    python -m pytest

The same `--seed` always gives the same invoices. Takes about 40 seconds.
Tesseract is not needed to generate; it is needed later to read the scans.

## What you get in `data/samples/`

| Path | What it is |
|---|---|
| `files/INV-0001.pdf` or `.jpg` | The invoice. 4 layouts, 3 file kinds: text PDF, scanned PDF (image only), phone-style photo. |
| `answer_keys/INV-0001.json` | The true values printed on the invoice, the planted errors, and the findings the validator must raise. |
| `manifest.csv` | One row per invoice: file kind, client, layout, dev/holdout split, planted errors. |

Everything on the invoices is invented. Each page carries a footer saying it is synthetic.

## The answer key

- `fields` holds what is **printed** on the invoice. Compare your extractor's output with these.
  Money is a string such as `"41300.00"`; dates are ISO (`2026-04-06`) whatever format is printed.
- `item_fields_printed` and `total_fields_printed` list the fields actually visible in that layout
  (for example, only layout 1 prints CGST and SGST per line). Score only those.
- `expected_findings` lists the rule ids your validator must raise. Empty means the invoice is clean.
- `split` is `holdout` for 30 invoices. Do not tune your prompts on them; report them separately.

## Planted errors (44 of 150)

| Rule id | Count | What is wrong |
|---|---|---|
| GSTIN_CHECKSUM | 5 | Last character of the supplier GSTIN is wrong |
| GSTIN_FORMAT | 3 | Supplier GSTIN has 14 characters |
| GSTIN_STATE_CODE | 2 | First two digits are not a state code |
| BUYER_GSTIN_MISMATCH | 3 | Buyer GSTIN is valid but is not the client's |
| PLACE_OF_SUPPLY_MISMATCH | 3 | Place of supply differs from the buyer's GSTIN state |
| TAX_SPLIT_WRONG | 4 | IGST on a same-state sale, or CGST+SGST on an inter-state sale |
| CGST_SGST_UNEQUAL | 3 | CGST and SGST on a line differ |
| TAX_AMOUNT_MISMATCH | 4 | Tax on a line is not taxable value times rate |
| LINE_TOTAL_MISMATCH | 2 | Quantity times rate minus discount is not the taxable value |
| TOTAL_MISMATCH | 4 | Invoice total is not taxable value plus taxes plus round-off |
| RATE_NOT_VALID_FOR_DATE | 3 | 12% charged on an invoice dated after 22 Sep 2025 |
| INVOICE_DATE_FUTURE | 2 | Invoice dated after the day it was received (14 Dec 2026) |
| MISSING_FIELD | 2 | Invoice number or supplier name is blank |
| DUPLICATE_INVOICE | 4 | Same client, supplier GSTIN, invoice number and financial year as an earlier invoice |

Each planted error breaks one thing only; the tests prove that no other rule fires.
Tolerance used for tax and total checks: 2 paise per line.

## Notes for the validator

- Dates run from 1 Apr 2025 to 30 Nov 2026, so both old (12%, 28%) and new (5%, 18%) rates appear.
- About 40% of invoices are same-state (CGST+SGST); the rest are inter-state (IGST).
- Supplier state comes from the GSTIN. If the state code is invalid, skip the rules that need it
  (tax split, CGST = SGST) and report the GSTIN problem alone.
- Amounts are printed as `Rs.` because the standard PDF fonts have no rupee sign.

## Notes for the extractor

- OCR often reads `O` as `0` and `I` as `1` in GSTINs, even on clean pages. Because the checksum is
  exact, a repair step that tries those swaps and keeps the one that validates can fix most of them.
- Text PDFs should be read directly; scans and photos need OCR first.

## Layout of the code

    tools/generate_invoices.py   command-line entry point
    tools/invoice_gen/
        catalog.py    invented clients, suppliers, goods
        builder.py    builds one correct invoice
        errors.py     one function per planted error
        dataset.py    plans the 150, adds duplicates, sets ids and the holdout split
        render.py     draws the PDF in four layouts
        degrade.py    scan and phone-photo effects
        money.py      Decimal helpers and Indian number formatting
