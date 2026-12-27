"""Each rule has to fire on the fixture row that was built for it, and only there."""
from orders_etl.rules import RULES


def test_every_rule_fires_once(warehouse):
    conn, stats, _ = warehouse
    expected = {
        "R01": 1, "R02": 1, "R03": 1, "R04": 1, "R05": 1, "R06": 1, "R07": 1,
        "R08": 1, "R09": 1, "R10": 1, "R11": 1, "R12": 1, "R13": 1, "R14": 1,
        "R15": 1, "R16": 2, "R17": 1, "R18": 1,
    }
    assert set(expected) == {rule.id for rule in RULES}, "a rule has no fixture row"
    for rule_id, count in expected.items():
        assert stats.rule_rows[rule_id] == count, f"{rule_id} fired {stats.rule_rows[rule_id]} times"


def test_row_accounting(warehouse):
    conn, stats, _ = warehouse
    staged = conn.execute("SELECT count(*) FROM stg_orders").fetchone()[0]
    facts = conn.execute("SELECT count(*) FROM fact_lines").fetchone()[0]
    quarantined = conn.execute("SELECT count(*) FROM quarantine").fetchone()[0]
    assert staged == 23
    assert quarantined == 8          # R02-R07, R15, R17
    assert stats.excluded == 1       # R01
    assert facts == 14


def test_line_types(warehouse):
    conn, _, _ = warehouse
    types = dict(conn.execute("SELECT line_type, count(*) FROM fact_lines GROUP BY line_type"))
    assert types == {"sale": 8, "return": 2, "service": 2, "zero_price": 1, "adjustment": 1}


def test_duplicate_keeps_the_first_row(warehouse):
    conn, _, _ = warehouse
    rows = conn.execute(
        "SELECT source_row FROM fact_lines WHERE invoice='INV100' ORDER BY source_row").fetchall()
    assert [row[0] for row in rows] == [1]


def test_flags_are_recorded(warehouse):
    conn, _, _ = warehouse
    flagged = dict(conn.execute(
        "SELECT flags, count(*) FROM fact_lines WHERE flags <> '' GROUP BY flags"))
    assert any("extreme_quantity" in key for key in flagged)
    assert any("guest" in key for key in flagged)
    assert any("description_filled" in key for key in flagged)
    assert any("extreme_price" in key for key in flagged)


def test_description_is_filled_from_the_stock_code(warehouse):
    conn, _, _ = warehouse
    row = conn.execute(
        "SELECT description FROM fact_lines WHERE invoice='INV107'").fetchone()
    assert row[0] == "15CM CHRISTMAS GLASS BALL"
