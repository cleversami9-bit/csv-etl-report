"""Download the UCI Online Retail II export and turn it into one CSV.

The archive is a 45 MB spreadsheet with two sheets. This script checks the
archive's SHA-256 before using it, converts both sheets into the single CSV the
pipeline reads, and records the row count per sheet so a truncated download is
visible immediately.

    python fetch_data.py                     # -> data/raw/orders_all.csv
    python fetch_data.py --keep-xlsx         # also leave the spreadsheet in place
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import sys
import urllib.request
import zipfile
from pathlib import Path

URL = "https://archive.ics.uci.edu/static/public/502/online+retail+ii.zip"
SHA256 = "572e36277c2390fbfde10664750731e0a86f55e33470d91919085f0408e67bfb"
RAW = Path("data/raw")
HEADER = ["sheet", "source_row", "Invoice", "StockCode", "Description", "Quantity",
          "InvoiceDate", "Price", "Customer ID", "Country"]


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(target: Path) -> Path:
    if target.exists():
        print(f"already downloaded: {target}")
        return target
    print(f"downloading {URL}")
    with urllib.request.urlopen(URL, timeout=180) as response, open(target, "wb") as handle:
        while True:
            chunk = response.read(1 << 20)
            if not chunk:
                break
            handle.write(chunk)
    print(f"  {target.stat().st_size / 1e6:.1f} MB")
    return target


def convert(xlsx: Path, out_csv: Path) -> int:
    try:
        import openpyxl
    except ImportError:
        sys.exit("openpyxl is needed for the conversion: pip install openpyxl")
    workbook = openpyxl.load_workbook(xlsx, read_only=True, data_only=True)
    total = 0
    with open(out_csv, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(HEADER)
        for name in workbook.sheetnames:
            sheet = workbook[name]
            rows = 0
            for index, row in enumerate(sheet.iter_rows(values_only=True)):
                if index == 0 or row is None or all(value is None for value in row):
                    continue
                writer.writerow([name, index] + list(row))
                rows += 1
            print(f"  {name}: {rows:,} rows")
            total += rows
    workbook.close()
    print(f"  {total:,} rows -> {out_csv} ({out_csv.stat().st_size / 1e6:.1f} MB)")
    return total


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--keep-xlsx", action="store_true")
    parser.add_argument("--skip-hash-check", action="store_true",
                        help="only if UCI republishes the file; say so in the commit")
    args = parser.parse_args()

    RAW.mkdir(parents=True, exist_ok=True)
    archive = download(RAW / "online_retail_ii.zip")
    digest = sha256_of(archive)
    print(f"  sha256 {digest}")
    if not args.skip_hash_check and SHA256 != "REPLACE_WITH_HASH" and digest != SHA256:
        sys.exit("archive hash does not match the recorded one; refusing to build on an unknown file")

    with zipfile.ZipFile(archive) as bundle:
        names = [name for name in bundle.namelist() if name.lower().endswith(".xlsx")]
        if not names:
            sys.exit("no spreadsheet inside the archive")
        xlsx = RAW / names[0]
        bundle.extract(names[0], RAW)
    print(f"extracted {xlsx}")

    convert(xlsx, RAW / "orders_all.csv")
    if not args.keep_xlsx:
        xlsx.unlink()
        print("removed the spreadsheet (use --keep-xlsx to keep it)")
    print("next: python -m orders_etl run --csv data/raw/orders_all.csv --db orders.db --out docs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
