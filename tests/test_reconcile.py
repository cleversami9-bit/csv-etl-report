"""The reconciliation is the point of the project, so it is the first thing tested."""


def test_all_checks_pass(warehouse):
    _, _, checks = warehouse
    assert len(checks) == 5
    assert all(check[3] == 1 for check in checks), [c for c in checks if not c[3]]


def test_money_identity_holds(warehouse):
    conn, stats, _ = warehouse
    facts = conn.execute("SELECT coalesce(sum(amount),0) FROM fact_lines").fetchone()[0]
    quarantine = conn.execute("SELECT coalesce(sum(amount_at_stake),0) FROM quarantine").fetchone()[0]
    assert round(facts + quarantine, 2) == round(stats.staged_money, 2)


def test_rule_log_explains_every_quarantined_row(warehouse):
    conn, _, _ = warehouse
    moved = conn.execute("SELECT coalesce(sum(rows_moved),0) FROM rule_log").fetchone()[0]
    quarantined = conn.execute("SELECT count(*) FROM quarantine").fetchone()[0]
    assert moved == quarantined
    orphans = conn.execute(
        "SELECT count(*) FROM quarantine WHERE rule_id NOT IN (SELECT rule_id FROM rule_log)").fetchone()[0]
    assert orphans == 0


def test_reload_rebuilds_the_same_numbers(tmp_path, warehouse):
    """Running the pipeline twice gives the same result, not doubled rows."""
    from pathlib import Path

    from orders_etl import analyse, pipeline

    root = Path(__file__).resolve().parents[1]
    db = tmp_path / "again.db"
    for _ in range(2):
        stats = pipeline.RunStats()
        conn = pipeline.connect(db)
        pipeline.build_schema(conn)
        pipeline.stage_csv(conn, root / "data" / "fixture_orders.csv", stats)
        pipeline.classify(conn, stats)
        pipeline.write_rule_log(conn, stats)
        pipeline.write_run_meta(conn, stats)
        pipeline.derive_dimensions(conn)
        analyse.run_analysis(conn)
        facts = conn.execute("SELECT count(*) FROM fact_lines").fetchone()[0]
        assert facts == 14
        conn.close()
