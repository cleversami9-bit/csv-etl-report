# 1,067,371 real orders into a SQLite warehouse, with the proof that nothing was lost

Two years of transactions from a UK online gift retailer (UCI *Online Retail II*),
exported as a spreadsheet with everything that makes real exports annoying:
returns, cancelled invoices, guest checkouts, service charges, duplicate lines,
zero prices and one order for 80,995 units that was reversed in full.

This repo turns that file into a queryable warehouse, records every cleaning
decision with the number of rows and the money it touched, and proves with five
checks that the rows and the money still add up. The report is generated from the
database, not written by hand.

**Results page:** https://cleversami9-bit.github.io/csv-etl-report/

| | |
| --- | --- |
| Raw rows staged | 1,067,371 |
| Fact lines | 1,033,034 |
| Quarantined rows | 34,337 |
| Net revenue | £18,854,982 |
| Invoices | 53,628 |
| Customers | 5,852 |
| Products | 5,131 |
| Period | 2009-12-01 to 2011-12-09 |
| Full run | about 65 s on one core |

## The mess, measured

| what the file contains | rows |
| --- | --- |
| Cancelled invoices (`C…`) kept as returns | 19,104 |
| Negative quantity on a live invoice | 3,393 |
| Zero price | 2,621 |
| Negative price (corrections) | 5 |
| Quantity above 10,000 | 11 |
| Guest lines with no customer id | 235,151 |
| Lines with no description | 4,275 |
| Duplicate lines | 34,337 |
| Service lines (postage, fees, vouchers, samples) | 4,683 |
| Unit price above 10,000 | 23 |

## Pipeline

Four passes, each with one job, in `orders_etl/`:

1. **Stage** (`pipeline.stage_csv`) copies every raw row into `stg_orders`
   exactly as read. The source file is never the only copy of anything.
2. **Classify** (`pipeline.classify`) walks the staged rows in file order and
   applies eighteen named rules from `rules.py`, sending each row to
   `fact_lines` with a line type and flags, or to `quarantine` with the rule that
   rejected it. Rules are declarative: id, what it catches, why, treatment.
3. **Derive** (`pipeline.derive_dimensions`) builds the date, product and
   customer dimensions in SQL.
4. **Analyse and reconcile** (`analyse.py`) computes the monthly revenue,
   RFM segments, cohorts, concentration and product rankings, then runs the five
   checks. A failed check exits non-zero, so a broken load cannot quietly
   produce a report.

## Reconciliation

| check | what it proves |
| --- | --- |
| row count | every staged row is a fact, quarantined, or a blank line |
| money in equals money out | the sum of every raw line equals the facts plus the quarantined rows |
| line types add up | sale + return + service + zero_price + adjustment equals the fact total |
| monthly net equals fact net | the monthly table is a re-grouping of the same money, not a second calculation |
| rule log covers quarantine | every quarantined row is attributed to exactly one rule |

On the full export: 1,067,371 = 1,033,034 + 34,337, and £19,287,251 of raw line
value = £18,854,982 of facts + £432,269 quarantined.

## What the data says

- Returns take 7.4% of sales value back, across 2.2% of all lines.
- 15.2% of revenue has no customer id. Those lines are kept in the facts and
  excluded only from customer analysis.
- 27.7% of customers ordered once, yet repeat customers bring 96.7% of sale revenue.
- The top 1% of customers bring 32.1% of sale revenue; the top 1% of products
  bring 21.4%.
- The largest invoice in the file, £168,470 on invoice 581483 (80,995 units of
  one paper-craft product), was cancelled in full the same month. The biggest
  sale in two years is not a sale.
- 3,393 negative-quantity lines carry a price of zero: stock written off, not
  refunded. A naive sum of quantities reads them as demand.

## Run it

```bash
pip install -r requirements.txt
python fetch_data.py            # downloads the UCI export, checks its SHA-256, writes data/raw/orders_all.csv
python -m orders_etl load       --csv data/raw/orders_all.csv --db orders.db
python -m orders_etl analyse    --db orders.db --out docs
python -m orders_etl verify     --db orders.db
python -m pytest -q
```

`python -m orders_etl run` does load and analyse in one go. `python -m orders_etl rules`
prints the rule table.

The committed sample (`data/sample_orders.csv`, 5,400 real rows picked from the
full file, plus `data/fixture_orders.csv`, 23 hand-built rows that exercise every
rule) means the repo runs without the 45 MB download:

```bash
python -m orders_etl run --csv data/sample_orders.csv --db sample.db --out /tmp/report
```

## Tests

34 tests. The fixture has one row per rule, so a rule that stops firing fails a
test instead of silently passing everything through. The suite covers:

- every rule firing on its own row, and only there
- row accounting: 23 staged = 14 facts + 8 quarantined + 1 blank
- the money identity and the rule-log coverage
- a second load producing the same numbers, not doubled rows
- returns staying a separate column rather than being netted into sales
- RFM scores in range, guests never becoming a customer, cohort retention at
  offset 0 equal to 1, concentration monotonic
- the parsers: two date formats, bad dates, `12.0` quantities, `1,200.50` prices

## What it does not do

- Full reload, not incremental. No watermark, no CDC, no upsert.
- SQLite is the warehouse. Right for one file and one machine, wrong for
  concurrent writers.
- The duplicate key is exact (invoice, product, quantity, price, timestamp). Two
  lines that differ by a penny are both kept.
- Customers are matched by id only; there is no fuzzy matching, so the same shop
  under two ids counts twice and guests stay guests.
- No currency conversion: the file is in sterling and the report says sterling.
- No margin: the file has no cost price, so revenue is the only honest money metric.

## Data

UCI Machine Learning Repository, *Online Retail II* (CC BY 4.0):
https://archive.ics.uci.edu/dataset/502/online+retail+ii
`fetch_data.py` records the archive's SHA-256 and refuses to build on a file it
does not recognise.

## Layout

```
orders_etl/
  rules.py      the eighteen rules, declarative
  pipeline.py   schema, staging, classification, dimensions, run metadata
  analyse.py    monthly, RFM, cohorts, products, concentration, reconciliation
  report.py     the results page and summary.json, written from the database
  cli.py        load / analyse / run / rules / verify
fetch_data.py   download, hash check, spreadsheet to CSV
scripts/        make_sample.py (how the committed sample was cut)
data/           sample_orders.csv, fixture_orders.csv
docs/           index.html, summary.json (generated)
tests/          34 tests
```
