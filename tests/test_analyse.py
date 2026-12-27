"""The analysis tables have to agree with the facts they came from."""


def test_monthly_covers_the_facts(warehouse):
    conn, _, _ = warehouse
    total = conn.execute("SELECT round(sum(net),2) FROM monthly").fetchone()[0]
    facts = conn.execute("SELECT round(sum(amount),2) FROM fact_lines").fetchone()[0]
    assert total == facts
    months = [row[0] for row in conn.execute("SELECT month FROM monthly ORDER BY month")]
    assert months == ["2010-01", "2010-02", "2010-03", "2010-04"]


def test_returns_are_not_netted_into_sales(warehouse):
    conn, _, _ = warehouse
    sales, returns, net = conn.execute(
        "SELECT sales, returns, net FROM monthly WHERE month='2010-02'").fetchone()
    parts = dict(conn.execute(
        "SELECT line_type, round(sum(amount),2) FROM fact_lines"
        " WHERE substr(invoice_ts,1,7)='2010-02' GROUP BY line_type"))
    assert returns < 0, "returns must be their own column, not folded into sales"
    assert round(sales + returns + parts.get('service', 0) + parts.get('adjustment', 0), 2) == round(net, 2)


def test_rfm_segments_and_scores(warehouse):
    conn, _, _ = warehouse
    rows = conn.execute("SELECT customer_id, r_score, f_score, m_score, segment FROM rfm").fetchall()
    assert rows, "no customers scored"
    for customer, r, f, m, segment in rows:
        assert 1 <= r <= 5 and 1 <= f <= 5 and 1 <= m <= 5
        assert segment
    guests = conn.execute("SELECT count(*) FROM rfm WHERE customer_id IS NULL").fetchone()[0]
    assert guests == 0, "guest lines must not become a customer"


def test_cohort_starts_at_one(warehouse):
    conn, _, _ = warehouse
    first = conn.execute("SELECT retention FROM cohort WHERE offset=0").fetchall()
    assert first and all(row[0] == 1.0 for row in first)


def test_repeat_customer_shows_up_in_a_later_offset(warehouse):
    conn, _, _ = warehouse
    rows = conn.execute(
        "SELECT offset, customers, cohort_size FROM cohort WHERE cohort_month='2010-01' ORDER BY offset"
    ).fetchall()
    assert rows[0][0] == 0
    assert any(offset == 3 and customers >= 1 for offset, customers, _ in rows)


def test_concentration_is_monotonic(warehouse):
    conn, _, _ = warehouse
    rows = conn.execute(
        "SELECT rank_pct, share FROM concentration WHERE dimension='products' ORDER BY rank_pct").fetchall()
    assert rows
    shares = [share for _, share in rows]
    assert shares == sorted(shares)
    assert all(0 <= share <= 1.0001 for share in shares)


def test_service_lines_are_separate_from_products(warehouse):
    conn, _, _ = warehouse
    kinds = dict(conn.execute("SELECT kind, count(*) FROM top_products GROUP BY kind"))
    assert kinds.get("service") == 2
    assert kinds.get("product", 0) >= 1
