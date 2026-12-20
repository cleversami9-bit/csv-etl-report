"""Tiny ETL: messy order CSV -> cleaned rows -> SQLite -> a markdown report.

The cleaning decisions are the point, and each one is recorded in the report so a
reader can see what was dropped and why.
"""
from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

import pandas as pd

DATE_FORMATS = ["%Y-%m-%d", "%d/%m/%Y"]


def parse_date(value: str):
    text = str(value).strip()
    for fmt in DATE_FORMATS:
        try:
            return pd.to_datetime(text, format=fmt)
        except (ValueError, TypeError):
            continue
    return pd.NaT


def clean(df: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    notes: list[str] = []
    start = len(df)

    df = df.apply(lambda col: col.str.strip() if col.dtype == object else col)
    df["customer"] = df["customer"].str.strip()
    df["email"] = df["email"].replace({"": None})

    df["date"] = df["date"].map(parse_date)
    bad_dates = int(df["date"].isna().sum())
    if bad_dates:
        notes.append(f"dropped {bad_dates} row(s) with an unparseable date")

    before = len(df)
    df = df.drop_duplicates()
    if before - len(df):
        notes.append(f"dropped {before - len(df)} exact duplicate row(s)")

    df["amount"] = pd.to_numeric(df["amount"], errors="coerce")
    missing_amount = int(df["amount"].isna().sum())
    if missing_amount:
        notes.append(f"dropped {missing_amount} row(s) with a missing amount")
        df = df.dropna(subset=["amount"])

    df = df.dropna(subset=["date"])
    df["amount"] = df["amount"].astype(int)
    df["month"] = df["date"].dt.strftime("%Y-%m")
    notes.append(f"kept {len(df)} of {start} input row(s)")
    return df.reset_index(drop=True), notes


def load(df: pd.DataFrame, db_path: Path) -> None:
    if db_path.exists():
        db_path.unlink()
    with sqlite3.connect(db_path) as conn:
        df.to_sql("orders", conn, index=False)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_month ON orders(month)")


def report(df: pd.DataFrame, notes: list[str], db_path: Path) -> str:
    with sqlite3.connect(db_path) as conn:
        by_month = pd.read_sql(
            "SELECT month, COUNT(*) AS orders, SUM(amount) AS revenue "
            "FROM orders WHERE status = 'paid' GROUP BY month ORDER BY month", conn)
        by_status = pd.read_sql(
            "SELECT status, COUNT(*) AS orders FROM orders GROUP BY status ORDER BY orders DESC", conn)
        top = pd.read_sql(
            "SELECT customer, COUNT(*) AS orders, SUM(amount) AS total "
            "FROM orders WHERE status = 'paid' GROUP BY customer ORDER BY total DESC LIMIT 5", conn)

    lines = ["# Orders report", "", "## Cleaning", ""]
    lines += [f"- {note}" for note in notes]
    lines += ["", "## Paid revenue by month", ""]
    lines += ["| month | orders | revenue |", "| --- | --- | --- |"]
    lines += [f"| {r.month} | {r.orders} | {r.revenue} |" for r in by_month.itertuples()]
    lines += ["", "## Orders by status", ""]
    lines += ["| status | orders |", "| --- | --- |"]
    lines += [f"| {r.status} | {r.orders} |" for r in by_status.itertuples()]
    lines += ["", "## Top customers by paid total", ""]
    lines += ["| customer | orders | total |", "| --- | --- | --- |"]
    lines += [f"| {r.customer} | {r.orders} | {r.total} |" for r in top.itertuples()]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Clean an orders CSV, load it to SQLite, write a report.")
    parser.add_argument("csv", nargs="?", default="messy_orders.csv")
    parser.add_argument("-o", "--out", default="report.md")
    parser.add_argument("-d", "--db", default="orders.db")
    args = parser.parse_args()

    raw = pd.read_csv(args.csv, dtype=str, keep_default_na=False)
    cleaned, notes = clean(raw)
    load(cleaned, Path(args.db))
    text = report(cleaned, notes, Path(args.db))
    Path(args.out).write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
