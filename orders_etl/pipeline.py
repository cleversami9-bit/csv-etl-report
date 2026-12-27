"""Extract, validate, load, reconcile.

The pipeline is four passes over the same file and each pass has one job:

  stage     copy every raw row into stg_orders exactly as read, nothing dropped
  classify  walk the staged rows in file order, apply the rules, and write each
            row either to fact_lines (with a line_type and flags) or to
            quarantine (with the rule that rejected it)
  derive    build the dimensions from the facts with SQL
  reconcile prove the counts and the money add up, and record the proof

Nothing is deleted from the staged table. If a number in the report looks wrong,
the raw row that produced it is still there with its sheet and row number.
"""
from __future__ import annotations

import csv
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .rules import RULES, RULE_BY_ID, service_kind

DATE_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%d/%m/%Y",
    "%d-%m-%Y %H:%M:%S",
    "%d-%m-%Y",
    "%Y/%m/%d %H:%M:%S",
)

WINDOW_START = datetime(2009, 12, 1)
WINDOW_END = datetime(2011, 12, 31, 23, 59, 59)

EXTREME_QUANTITY = 10_000
EXTREME_PRICE = 10_000

SCHEMA = """
CREATE TABLE stg_orders (
  sheet TEXT, source_row INTEGER,
  invoice TEXT, stock_code TEXT, description TEXT, quantity TEXT,
  invoice_date TEXT, price TEXT, customer_id TEXT, country TEXT
);
CREATE TABLE fact_lines (
  line_id INTEGER PRIMARY KEY,
  invoice TEXT, stock_code TEXT, description TEXT, customer_id TEXT, country TEXT,
  quantity INTEGER, unit_price REAL, amount REAL,
  invoice_ts TEXT, date_key INTEGER,
  line_type TEXT, flags TEXT, sheet TEXT, source_row INTEGER
);
CREATE TABLE quarantine (
  rule_id TEXT, sheet TEXT, source_row INTEGER, invoice TEXT, stock_code TEXT,
  quantity TEXT, price TEXT, amount_at_stake REAL, reason TEXT
);
CREATE TABLE rule_log (
  rule_id TEXT PRIMARY KEY, name TEXT, why TEXT, treatment TEXT,
  rows_matched INTEGER, rows_moved INTEGER, amount_at_stake REAL
);
CREATE TABLE run_meta (
  key TEXT PRIMARY KEY, value REAL
);
CREATE TABLE reconciliation (
  check_name TEXT PRIMARY KEY, left_value REAL, right_value REAL, ok INTEGER, note TEXT
);
CREATE TABLE dim_date (
  date_key INTEGER PRIMARY KEY, date TEXT, year INTEGER, quarter INTEGER,
  month INTEGER, month_name TEXT, day INTEGER, weekday TEXT, iso_week INTEGER
);
CREATE TABLE dim_product (
  stock_code TEXT PRIMARY KEY, description TEXT, lines INTEGER, units INTEGER,
  revenue REAL, returns_units INTEGER
);
CREATE TABLE dim_customer (
  customer_id TEXT PRIMARY KEY, country TEXT, first_order TEXT, last_order TEXT,
  orders INTEGER, lines INTEGER, revenue REAL
);
CREATE TABLE monthly (
  month TEXT PRIMARY KEY, sales REAL, returns REAL, service REAL, net REAL,
  orders INTEGER, customers INTEGER, lines INTEGER, aov REAL
);
CREATE TABLE rfm (
  customer_id TEXT PRIMARY KEY, country TEXT, recency_days INTEGER, frequency INTEGER,
  monetary REAL, r_score INTEGER, f_score INTEGER, m_score INTEGER, segment TEXT
);
CREATE TABLE cohort (
  cohort_month TEXT, offset INTEGER, customers INTEGER, cohort_size INTEGER,
  retention REAL, PRIMARY KEY (cohort_month, offset)
);
CREATE TABLE top_products (
  stock_code TEXT PRIMARY KEY, description TEXT, kind TEXT, units INTEGER, revenue REAL,
  orders INTEGER, return_units INTEGER
);
CREATE TABLE by_country (
  country TEXT PRIMARY KEY, revenue REAL, customers INTEGER, orders INTEGER, share REAL
);
CREATE TABLE by_hour (
  weekday TEXT, hour INTEGER, revenue REAL, orders INTEGER, PRIMARY KEY (weekday, hour)
);
CREATE TABLE concentration (
  dimension TEXT, rank_pct REAL, share REAL, rows_included INTEGER
);
CREATE TABLE findings (
  key TEXT PRIMARY KEY, value REAL, note TEXT
);
"""

INDEXES = """
CREATE INDEX idx_fact_date ON fact_lines(date_key);
CREATE INDEX idx_fact_customer ON fact_lines(customer_id);
CREATE INDEX idx_fact_type ON fact_lines(line_type);
CREATE INDEX idx_fact_product ON fact_lines(stock_code);
"""


@dataclass
class RunStats:
    staged: int = 0
    facts: int = 0
    quarantined: int = 0
    excluded: int = 0
    rule_rows: Counter = field(default_factory=Counter)
    rule_money: defaultdict = field(default_factory=lambda: defaultdict(float))
    fact_money: defaultdict = field(default_factory=lambda: defaultdict(float))
    fact_rows: Counter = field(default_factory=Counter)
    staged_money: float = 0.0
    seconds: float = 0.0


def connect(db_path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=OFF")
    return conn


def build_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        "DROP TABLE IF EXISTS stg_orders; DROP TABLE IF EXISTS fact_lines;"
        "DROP TABLE IF EXISTS quarantine; DROP TABLE IF EXISTS rule_log;"
        "DROP TABLE IF EXISTS run_meta;"
        "DROP TABLE IF EXISTS reconciliation; DROP TABLE IF EXISTS dim_date;"
        "DROP TABLE IF EXISTS dim_product; DROP TABLE IF EXISTS dim_customer;"
        "DROP TABLE IF EXISTS monthly; DROP TABLE IF EXISTS rfm;"
        "DROP TABLE IF EXISTS cohort; DROP TABLE IF EXISTS top_products;"
        "DROP TABLE IF EXISTS by_country; DROP TABLE IF EXISTS by_hour;"
        "DROP TABLE IF EXISTS concentration; DROP TABLE IF EXISTS findings;"
    )
    conn.executescript(SCHEMA)


def create_indexes(conn: sqlite3.Connection) -> None:
    """Indexes go on after the load: building them first makes every insert pay for them."""
    conn.executescript(INDEXES)
    conn.commit()


def clean_text(value: str | None) -> str:
    return (value or "").strip()


def parse_int(value: str) -> int | None:
    text = clean_text(value).replace(",", "")
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    if number != int(number):
        return None
    return int(number)


def parse_float(value: str) -> float | None:
    text = clean_text(value).replace(",", "")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def parse_date(value: str) -> datetime | None:
    text = clean_text(value)
    if not text:
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def normalise_customer(value: str) -> str | None:
    text = clean_text(value)
    if not text:
        return None
    number = parse_int(text)
    return str(number) if number is not None else text


def stage_csv(conn: sqlite3.Connection, csv_path: Path, stats: RunStats) -> None:
    """Pass 1: copy the file into stg_orders exactly as read."""
    with open(csv_path, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        batch = []
        for row in reader:
            batch.append((
                clean_text(row.get("sheet")),
                parse_int(row.get("source_row")) or 0,
                row.get("Invoice") or row.get("invoice") or "",
                row.get("StockCode") or row.get("stock_code") or "",
                row.get("Description") or row.get("description") or "",
                row.get("Quantity") or row.get("quantity") or "",
                row.get("InvoiceDate") or row.get("invoice_date") or "",
                row.get("Price") or row.get("price") or "",
                row.get("Customer ID") or row.get("customer_id") or "",
                row.get("Country") or row.get("country") or "",
            ))
            if len(batch) >= 50_000:
                conn.executemany("INSERT INTO stg_orders VALUES (?,?,?,?,?,?,?,?,?,?)", batch)
                stats.staged += len(batch)
                batch.clear()
        if batch:
            conn.executemany("INSERT INTO stg_orders VALUES (?,?,?,?,?,?,?,?,?,?)", batch)
            stats.staged += len(batch)
    conn.commit()


def product_descriptions(conn: sqlite3.Connection) -> dict[str, str]:
    """The description that appears most often for a stock code."""
    counter: defaultdict[str, Counter] = defaultdict(Counter)
    for code, desc in conn.execute(
        "SELECT stock_code, description FROM stg_orders WHERE trim(description) <> ''"
    ):
        counter[clean_text(code).upper()][clean_text(desc)] += 1
    return {code: counts.most_common(1)[0][0] for code, counts in counter.items()}


def classify(conn: sqlite3.Connection, stats: RunStats) -> None:
    """Pass 2: apply the rules and split the rows into facts and quarantine."""
    descriptions = product_descriptions(conn)
    seen: set[tuple] = set()
    fact_batch, quarantine_batch = [], []

    cursor = conn.execute(
        "SELECT sheet, source_row, invoice, stock_code, description, quantity,"
        " invoice_date, price, customer_id, country FROM stg_orders ORDER BY rowid"
    )
    for sheet, source_row, invoice, stock_code, description, quantity, invoice_date, price, customer_id, country in cursor:
        invoice = clean_text(invoice)
        stock_code = clean_text(stock_code).upper()
        description = clean_text(description)
        country = clean_text(country)
        raw_quantity = clean_text(quantity)
        raw_price = clean_text(price)
        raw_customer = clean_text(customer_id)

        qty = parse_int(raw_quantity)
        unit_price = parse_float(raw_price)
        stamp = parse_date(invoice_date)
        amount = (qty or 0) * (unit_price or 0)
        stats.staged_money += amount

        def reject(rule_id: str) -> None:
            rule = RULE_BY_ID[rule_id]
            if rule.treatment == "exclude":
                stats.excluded += 1
            else:
                stats.quarantined += 1
                quarantine_batch.append((rule_id, sheet, source_row, invoice, stock_code,
                                         raw_quantity, raw_price, amount, rule.name))
            stats.rule_rows[rule_id] += 1
            stats.rule_money[rule_id] += amount

        if not any([invoice, stock_code, description, raw_quantity, clean_text(invoice_date),
                    raw_price, raw_customer, country]):
            reject("R01")
            continue
        if not invoice:
            reject("R02")
            continue
        if not stock_code:
            reject("R03")
            continue
        if qty is None:
            reject("R04")
            continue
        if unit_price is None:
            reject("R05")
            continue
        if stamp is None:
            reject("R06")
            continue
        if not (WINDOW_START <= stamp <= WINDOW_END):
            reject("R07")
            continue
        if qty == 0:
            reject("R17")
            continue

        key = (invoice, stock_code, qty, clean_text(invoice_date), unit_price, raw_customer)
        if key in seen:
            reject("R15")
            continue
        seen.add(key)

        flags: list[str] = []
        if invoice.upper().startswith("C"):
            line_type = "return"
            stats.rule_rows["R08"] += 1
            stats.rule_money["R08"] += amount
        elif qty < 0:
            line_type = "return"
            flags.append("negative_qty_on_live_invoice")
            stats.rule_rows["R09"] += 1
            stats.rule_money["R09"] += amount
        elif unit_price == 0:
            line_type = "zero_price"
            stats.rule_rows["R10"] += 1
        elif unit_price < 0:
            line_type = "adjustment"
            stats.rule_rows["R11"] += 1
            stats.rule_money["R11"] += amount
        elif service_kind(stock_code):
            line_type = "service"
            stats.rule_rows["R16"] += 1
            stats.rule_money["R16"] += amount
        else:
            line_type = "sale"

        if abs(qty) > EXTREME_QUANTITY:
            flags.append("extreme_quantity")
            stats.rule_rows["R12"] += 1
            stats.rule_money["R12"] += amount
        customer = normalise_customer(raw_customer)
        if customer is None:
            flags.append("guest")
            stats.rule_rows["R13"] += 1
            stats.rule_money["R13"] += amount
        if not description:
            description = descriptions.get(stock_code, "")
            flags.append("description_filled")
            stats.rule_rows["R14"] += 1
        if unit_price > EXTREME_PRICE:
            flags.append("extreme_price")
            stats.rule_rows["R18"] += 1
            stats.rule_money["R18"] += amount

        fact_batch.append((
            invoice, stock_code, description, customer, country, qty, unit_price, amount,
            stamp.strftime("%Y-%m-%d %H:%M:%S"), int(stamp.strftime("%Y%m%d")),
            line_type, ",".join(flags), sheet, source_row,
        ))
        stats.facts += 1
        stats.fact_rows[line_type] += 1
        stats.fact_money[line_type] += amount

        if len(fact_batch) >= 20_000:
            conn.executemany(
                "INSERT INTO fact_lines (invoice, stock_code, description, customer_id, country,"
                " quantity, unit_price, amount, invoice_ts, date_key, line_type, flags, sheet, source_row)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", fact_batch)
            conn.executemany(
                "INSERT INTO quarantine VALUES (?,?,?,?,?,?,?,?,?)", quarantine_batch)
            conn.commit()
            fact_batch.clear()
            quarantine_batch.clear()

    if fact_batch or quarantine_batch:
        conn.executemany(
            "INSERT INTO fact_lines (invoice, stock_code, description, customer_id, country,"
            " quantity, unit_price, amount, invoice_ts, date_key, line_type, flags, sheet, source_row)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", fact_batch)
        conn.executemany("INSERT INTO quarantine VALUES (?,?,?,?,?,?,?,?,?)", quarantine_batch)
    conn.commit()


def write_run_meta(conn: sqlite3.Connection, stats: RunStats) -> None:
    """Keep the load's totals so `analyse` can prove the same reconciliation later."""
    conn.executemany("INSERT OR REPLACE INTO run_meta VALUES (?,?)", [
        ("staged_rows", stats.staged),
        ("staged_money", round(stats.staged_money, 2)),
        ("excluded_rows", stats.excluded),
        ("quarantined_rows", stats.quarantined),
        ("fact_rows", stats.facts),
    ])
    conn.commit()


def load_stats(conn: sqlite3.Connection) -> RunStats:
    """The totals a previous `load` recorded, for a later `analyse`."""
    stats = RunStats()
    try:
        meta = dict(conn.execute("SELECT key, value FROM run_meta"))
    except sqlite3.OperationalError:
        return stats
    stats.staged = int(meta.get("staged_rows", 0))
    stats.staged_money = float(meta.get("staged_money", 0.0))
    stats.excluded = int(meta.get("excluded_rows", 0))
    stats.quarantined = int(meta.get("quarantined_rows", 0))
    stats.facts = int(meta.get("fact_rows", 0))
    return stats


def write_rule_log(conn: sqlite3.Connection, stats: RunStats) -> None:
    rows = []
    for rule in RULES:
        moved = stats.rule_rows.get(rule.id, 0) if rule.treatment in ("quarantine", "dedupe") else 0
        rows.append((rule.id, rule.name, rule.why, rule.treatment,
                     stats.rule_rows.get(rule.id, 0), moved,
                     round(stats.rule_money.get(rule.id, 0.0), 2)))
    conn.executemany("INSERT OR REPLACE INTO rule_log VALUES (?,?,?,?,?,?,?)", rows)
    conn.commit()


def derive_dimensions(conn: sqlite3.Connection) -> None:
    conn.executescript("""
    INSERT INTO dim_date
    SELECT DISTINCT date_key, substr(invoice_ts,1,10),
           CAST(substr(invoice_ts,1,4) AS INTEGER),
           (CAST(substr(invoice_ts,6,2) AS INTEGER)+2)/3,
           CAST(substr(invoice_ts,6,2) AS INTEGER),
           CASE CAST(substr(invoice_ts,6,2) AS INTEGER)
             WHEN 1 THEN 'January' WHEN 2 THEN 'February' WHEN 3 THEN 'March'
             WHEN 4 THEN 'April' WHEN 5 THEN 'May' WHEN 6 THEN 'June'
             WHEN 7 THEN 'July' WHEN 8 THEN 'August' WHEN 9 THEN 'September'
             WHEN 10 THEN 'October' WHEN 11 THEN 'November' ELSE 'December' END,
           CAST(substr(invoice_ts,9,2) AS INTEGER),
           CASE strftime('%w', invoice_ts)
             WHEN '0' THEN 'Sunday' WHEN '1' THEN 'Monday' WHEN '2' THEN 'Tuesday'
             WHEN '3' THEN 'Wednesday' WHEN '4' THEN 'Thursday' WHEN '5' THEN 'Friday'
             ELSE 'Saturday' END,
           CAST(strftime('%W', invoice_ts) AS INTEGER)
    FROM fact_lines;

    INSERT INTO dim_product
    SELECT stock_code,
           (SELECT f2.description FROM fact_lines f2
             WHERE f2.stock_code = f1.stock_code AND f2.description <> ''
             GROUP BY f2.description ORDER BY count(*) DESC LIMIT 1),
           count(*),
           sum(quantity),
           round(sum(CASE WHEN line_type IN ('sale','service','zero_price','adjustment') THEN amount ELSE 0 END), 2),
           sum(CASE WHEN line_type = 'return' THEN -quantity ELSE 0 END)
    FROM fact_lines f1
    GROUP BY stock_code;

    INSERT INTO dim_customer
    SELECT customer_id, country, min(substr(invoice_ts,1,10)), max(substr(invoice_ts,1,10)),
           count(DISTINCT invoice), count(*),
           round(sum(CASE WHEN line_type IN ('sale','service','zero_price','adjustment') THEN amount ELSE 0 END), 2)
    FROM fact_lines WHERE customer_id IS NOT NULL
    GROUP BY customer_id;
    """)
    conn.commit()
