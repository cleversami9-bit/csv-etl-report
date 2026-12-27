import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from orders_etl import analyse, pipeline  # noqa: E402


@pytest.fixture(scope="session")
def warehouse(tmp_path_factory):
    """One loaded warehouse built from the 23-row fixture, shared by the tests."""
    db = tmp_path_factory.mktemp("fixture") / "fixture.db"
    stats = pipeline.RunStats()
    conn = pipeline.connect(db)
    pipeline.build_schema(conn)
    pipeline.stage_csv(conn, ROOT / "data" / "fixture_orders.csv", stats)
    pipeline.classify(conn, stats)
    pipeline.write_rule_log(conn, stats)
    pipeline.write_run_meta(conn, stats)
    pipeline.create_indexes(conn)
    pipeline.derive_dimensions(conn)
    analyse.run_analysis(conn)
    checks = analyse.reconcile(conn, stats)
    yield conn, stats, checks
    conn.close()
