"""Checks the cleaning rules do what the report claims."""
import pandas as pd

from etl import clean

raw = pd.read_csv("messy_orders.csv", dtype=str, keep_default_na=False)
cleaned, notes = clean(raw)

assert len(raw) == 9, len(raw)
assert len(cleaned) == 7, f"expected 7 clean rows, got {len(cleaned)}"
assert cleaned["order_id"].duplicated().sum() == 0, "duplicates must be gone"
assert cleaned["amount"].notna().all(), "every kept row must have an amount"
assert cleaned["date"].notna().all(), "every kept row must have a parsed date"
assert set(cleaned["month"]) == {"2026-11"}, cleaned["month"].unique()
print("PASS: 9 input rows -> 7 clean rows, duplicates and missing amounts dropped")
print("notes:", notes)
