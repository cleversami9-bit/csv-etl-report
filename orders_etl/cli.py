"""Command line entry point: run the pipeline, print the rules, verify the numbers.

The work is split into three commands so a long load can be inspected before the
analysis runs:

    python -m orders_etl load    --csv data/raw/orders_all.csv --db orders.db
    python -m orders_etl analyse --db orders.db --out docs
    python -m orders_etl run     --csv data/raw/orders_all.csv --db orders.db --out docs

`run` is just load + analyse in one go.
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

from . import analyse, pipeline, report
from .rules import RULES


def human(number: float) -> str:
    if isinstance(number, int):
        return f"{number:,}"
    return f"{number:,.0f}" if abs(number) >= 100 else f"{number:,.2f}"


def cmd_rules(_args: argparse.Namespace) -> int:
    print(f"{'id':4} {'treatment':11} {'rule':38} why")
    for rule in RULES:
        print(f"{rule.id:4} {rule.treatment:11} {rule.name:38} {rule.why}")
    return 0


def do_load(csv_path: Path, db_path: Path) -> tuple[pipeline.RunStats, float]:
    if not csv_path.exists():
        raise SystemExit(f"missing input: {csv_path}\nrun fetch_data.py first, or use data/sample_orders.csv")
    started = time.time()
    stats = pipeline.RunStats()
    conn = pipeline.connect(db_path)
    pipeline.build_schema(conn)

    t0 = time.time()
    pipeline.stage_csv(conn, csv_path, stats)
    print(f"staged   {human(stats.staged)} raw rows in {time.time() - t0:.1f}s", flush=True)

    t0 = time.time()
    pipeline.classify(conn, stats)
    pipeline.write_rule_log(conn, stats)
    pipeline.write_run_meta(conn, stats)
    print(f"classified {human(stats.facts)} facts, {human(stats.quarantined)} quarantined,"
          f" {human(stats.excluded)} blank in {time.time() - t0:.1f}s", flush=True)

    t0 = time.time()
    pipeline.create_indexes(conn)
    pipeline.derive_dimensions(conn)
    print(f"indexes and dimensions in {time.time() - t0:.1f}s", flush=True)
    conn.close()
    return stats, time.time() - started


def do_analyse(db_path: Path, out_dir: Path, stats: pipeline.RunStats, write: bool) -> int:
    conn = pipeline.connect(db_path)
    t0 = time.time()
    analyse.run_analysis(conn)
    print(f"analysis in {time.time() - t0:.1f}s", flush=True)
    checks = analyse.reconcile(conn, stats)
    for name, left, right, ok, note in checks:
        print(f"  [{'ok' if ok else 'FAIL'}] {name}: {human(left)} vs {human(right)}")
    failures = [c for c in checks if not c[3]]
    if write:
        out_dir.mkdir(parents=True, exist_ok=True)
        print(f"report: {report.write_report(conn, out_dir, stats)}")
    conn.close()
    return 1 if failures else 0


def cmd_load(args: argparse.Namespace) -> int:
    stats, seconds = do_load(Path(args.csv), Path(args.db))
    print(f"load finished in {seconds:.1f}s -> {args.db}")
    return 0


def cmd_analyse(args: argparse.Namespace) -> int:
    stats = pipeline.load_stats(pipeline.connect(Path(args.db)))
    return do_analyse(Path(args.db), Path(args.out), stats, not args.no_report)


def cmd_run(args: argparse.Namespace) -> int:
    stats, seconds = do_load(Path(args.csv), Path(args.db))
    stats.seconds = seconds
    code = do_analyse(Path(args.db), Path(args.out), stats, not args.no_report)
    print(f"load {seconds:.0f}s + analysis -> {args.db}")
    return code


def cmd_verify(args: argparse.Namespace) -> int:
    conn = pipeline.connect(args.db)
    rows = conn.execute("SELECT check_name, left_value, right_value, ok, note FROM reconciliation").fetchall()
    if not rows:
        print("no reconciliation rows; run the pipeline first")
        return 2
    bad = 0
    for name, left, right, ok, note in rows:
        print(f"[{'ok' if ok else 'FAIL'}] {name}: {human(left)} vs {human(right)}  ({note})")
        bad += 0 if ok else 1
    conn.close()
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="orders_etl", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    load = sub.add_parser("load", help="stage, classify and build the dimensions")
    load.add_argument("--csv", default="data/raw/orders_all.csv")
    load.add_argument("--db", default="orders.db")
    load.set_defaults(func=cmd_load)

    ana = sub.add_parser("analyse", help="run the analysis and write the report from an existing db")
    ana.add_argument("--db", default="orders.db")
    ana.add_argument("--out", default="docs")
    ana.add_argument("--no-report", action="store_true")
    ana.set_defaults(func=cmd_analyse)

    run = sub.add_parser("run", help="load, analyse and write the report in one go")
    run.add_argument("--csv", default="data/raw/orders_all.csv")
    run.add_argument("--db", default="orders.db")
    run.add_argument("--out", default="docs")
    run.add_argument("--no-report", action="store_true")
    run.set_defaults(func=cmd_run)

    rules = sub.add_parser("rules", help="print every cleaning rule")
    rules.set_defaults(func=cmd_rules)

    verify = sub.add_parser("verify", help="re-print the reconciliation checks")
    verify.add_argument("--db", default="orders.db")
    verify.set_defaults(func=cmd_verify)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
