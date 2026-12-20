# Orders CSV → SQLite → Report

A small ETL that takes a deliberately messy orders CSV, cleans it with rules it can
justify, loads it into SQLite, and writes a markdown report. The cleaning
decisions are the interesting part, so every one of them is printed in the report.

## The mess it handles

- Dates in two formats (`2026-11-03` and `04/11/2026`) in the same column.
- A duplicated order row.
- A row with an empty amount.
- A blank email.
- Whitespace around values.
- Mixed Arabic and English customer names.

## Run it

```bash
pip install -r requirements.txt
python etl.py            # writes report.md and orders.db
python test_etl.py
```

## Rules, and why

- **Both date formats are parsed explicitly**, not guessed. Guessing `04/11/2026`
  as April or November is how reports end up a month out.
- **Exact duplicates are dropped**, not summed: a repeated order id with identical
  values is a double entry, not two sales.
- **Rows with a missing amount are dropped, not filled with zero.** A zero would
  quietly drag the average down; dropping is visible in the report.
- **Revenue only counts `status = 'paid'`.** Pending and refunded orders stay in the
  table so the counts still add up, but they are excluded from revenue.
- **An index on `month`** because every report groups by it.

## Limits

- The rules are hard-coded for this file shape; a general ETL would take a schema.
- No incremental load: the database is rebuilt each run.
- Customer identity is by name, so `سارة حسن` and `Sara Hassan` stay separate people.
  Real deduplication needs an id or a fuzzy match with review.

## Next steps

1. Load incrementally with an `updated_at` watermark instead of rebuilding.
2. Add a schema file so column names and types are data, not code.
3. Emit the report as HTML for emailing.
