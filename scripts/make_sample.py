"""Cut a small, honest sample of the full export for the committed repo.

The sample keeps the same columns as the full file and takes real rows only:
ten contiguous blocks (so duplicate lines survive inside a block), plus every
cancelled invoice, negative quantity, zero-price line and guest checkout that
fits in the remaining budget. Nothing is edited or invented.

    python scripts/make_sample.py --csv data/raw/orders_all.csv --out data/sample_orders.csv
"""
from __future__ import annotations

import argparse
import csv
from pathlib import Path

BLOCKS = 10
BLOCK_ROWS = 400


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", default="data/raw/orders_all.csv")
    parser.add_argument("--out", default="data/sample_orders.csv")
    parser.add_argument("--rows", type=int, default=6000)
    args = parser.parse_args()

    with open(args.csv, newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        rows = list(reader)

    total = len(rows)
    chosen: list[list[str]] = []
    seen: set[int] = set()
    for block in range(BLOCKS):
        start = int(total * (block + 0.5) / BLOCKS)
        for index in range(start, min(start + BLOCK_ROWS, total)):
            if index not in seen:
                seen.add(index)
                chosen.append(rows[index])

    def add(predicate, limit: int) -> None:
        added = 0
        for index, row in enumerate(rows):
            if added >= limit or len(chosen) >= args.rows:
                return
            if index in seen or not predicate(row):
                continue
            seen.add(index)
            chosen.append(row)
            added += 1

    invoice, stock, description, quantity, stamp, price, customer, country = range(2, 10)
    add(lambda r: r[invoice].upper().startswith("C"), 500)
    add(lambda r: r[quantity].strip().startswith("-"), 400)
    add(lambda r: r[price].strip() in ("0", "0.0", ""), 200)
    add(lambda r: r[customer].strip() == "", 300)

    chosen.sort(key=lambda r: (r[0], int(r[1])))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(chosen)
    print(f"{len(chosen):,} rows of {total:,} written to {out} ({out.stat().st_size / 1e6:.2f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
