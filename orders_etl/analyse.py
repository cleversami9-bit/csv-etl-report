"""The analysis that only makes sense once the table is a million rows.

Everything here is SQL against the loaded warehouse, plus two rankings that are
easier to read in Python. No numbers are typed by hand: if a figure appears in
the report, a query produced it.
"""
from __future__ import annotations

import sqlite3

from .pipeline import RunStats

REVENUE_TYPES = "('sale','service','zero_price','adjustment')"

MONTHLY = f"""
INSERT INTO monthly
SELECT substr(invoice_ts,1,7) AS month,
       round(sum(CASE WHEN line_type='sale' THEN amount ELSE 0 END), 2) AS sales,
       round(sum(CASE WHEN line_type='return' THEN amount ELSE 0 END), 2) AS returns,
       round(sum(CASE WHEN line_type='service' THEN amount ELSE 0 END), 2) AS service,
       round(sum(CASE WHEN line_type IN {REVENUE_TYPES} OR line_type='return' THEN amount ELSE 0 END), 2) AS net,
       count(DISTINCT CASE WHEN line_type IN ('sale','return','service') THEN invoice END) AS orders,
       count(DISTINCT customer_id) AS customers,
       count(*) AS lines,
       round(sum(CASE WHEN line_type IN {REVENUE_TYPES} OR line_type='return' THEN amount ELSE 0 END)
             / NULLIF(count(DISTINCT CASE WHEN line_type IN ('sale','return','service') THEN invoice END), 0), 2) AS aov
FROM fact_lines GROUP BY month ORDER BY month;
"""

RFM = """
WITH ref AS (SELECT julianday(max(invoice_ts)) + 1 AS day FROM fact_lines),
base AS (
  SELECT customer_id,
         CAST(julianday((SELECT day FROM ref)) - julianday(max(invoice_ts)) AS INTEGER) AS recency_days,
         count(DISTINCT invoice) AS frequency,
         round(sum(amount), 2) AS monetary
  FROM fact_lines
  WHERE line_type = 'sale' AND customer_id IS NOT NULL
  GROUP BY customer_id
),
scored AS (
  SELECT customer_id, recency_days, frequency, monetary,
         6 - ntile(5) OVER (ORDER BY recency_days ASC) AS r_score,
         ntile(5) OVER (ORDER BY frequency ASC) AS f_score,
         ntile(5) OVER (ORDER BY monetary ASC) AS m_score
  FROM base
)
INSERT INTO rfm
SELECT s.customer_id,
       (SELECT country FROM dim_customer c WHERE c.customer_id = s.customer_id),
       recency_days, frequency, monetary, r_score, f_score, m_score,
       CASE
         WHEN r_score >= 4 AND f_score >= 4 AND m_score >= 4 THEN 'champions'
         WHEN r_score <= 2 AND f_score >= 4 THEN 'at risk'
         WHEN r_score <= 2 AND m_score >= 4 THEN 'cannot lose'
         WHEN f_score >= 4 AND m_score >= 3 THEN 'loyal'
         WHEN r_score >= 4 AND f_score >= 2 THEN 'potential loyalist'
         WHEN r_score >= 4 AND f_score = 1 THEN 'new'
         WHEN r_score <= 2 AND f_score <= 2 THEN 'hibernating'
         ELSE 'needs attention'
       END
FROM scored s;
"""

COHORT = """
WITH first_buy AS (
  SELECT customer_id, min(substr(invoice_ts,1,7)) AS cohort_month
  FROM fact_lines WHERE line_type='sale' AND customer_id IS NOT NULL
  GROUP BY customer_id
),
sizes AS (SELECT cohort_month, count(*) AS cohort_size FROM first_buy GROUP BY cohort_month),
activity AS (
  SELECT f.cohort_month,
         (CAST(substr(a.invoice_ts,1,4) AS INTEGER) - CAST(substr(f.cohort_month,1,4) AS INTEGER)) * 12
         + (CAST(substr(a.invoice_ts,6,2) AS INTEGER) - CAST(substr(f.cohort_month,6,2) AS INTEGER)) AS offset,
         count(DISTINCT a.customer_id) AS customers
  FROM fact_lines a
  JOIN first_buy f ON f.customer_id = a.customer_id
  WHERE a.line_type='sale'
  GROUP BY f.cohort_month, offset
)
INSERT INTO cohort
SELECT a.cohort_month, a.offset, a.customers, s.cohort_size, round(1.0 * a.customers / s.cohort_size, 4)
FROM activity a JOIN sizes s ON s.cohort_month = a.cohort_month
WHERE a.offset BETWEEN 0 AND 12;
"""

TOP_PRODUCTS = """
INSERT INTO top_products
SELECT stock_code, description,
       CASE WHEN stock_code IN (SELECT stock_code FROM fact_lines WHERE line_type='service')
            THEN 'service' ELSE 'product' END,
       units, revenue, orders, return_units FROM (
  SELECT f.stock_code AS stock_code,
         coalesce((SELECT p.description FROM dim_product p WHERE p.stock_code = f.stock_code), '') AS description,
         sum(CASE WHEN f.line_type IN ('sale','service') THEN f.quantity ELSE 0 END) AS units,
         round(sum(CASE WHEN f.line_type IN ('sale','service') THEN f.amount ELSE 0 END), 2) AS revenue,
         count(DISTINCT CASE WHEN f.line_type='sale' THEN f.invoice END) AS orders,
         sum(CASE WHEN f.line_type='return' THEN -f.quantity ELSE 0 END) AS return_units
  FROM fact_lines f GROUP BY f.stock_code
) ORDER BY revenue DESC;
"""

BY_COUNTRY = """
INSERT INTO by_country
SELECT country,
       round(sum(CASE WHEN line_type IN ('sale','service','adjustment') THEN amount ELSE 0 END), 2),
       count(DISTINCT customer_id), count(DISTINCT invoice), 0
FROM fact_lines GROUP BY country ORDER BY 2 DESC;
UPDATE by_country SET share = round(revenue / (SELECT sum(revenue) FROM by_country), 4);
"""

BY_HOUR = """
INSERT INTO by_hour
SELECT CASE strftime('%w', invoice_ts)
         WHEN '0' THEN 'Sunday' WHEN '1' THEN 'Monday' WHEN '2' THEN 'Tuesday'
         WHEN '3' THEN 'Wednesday' WHEN '4' THEN 'Thursday' WHEN '5' THEN 'Friday'
         ELSE 'Saturday' END AS weekday,
       CAST(substr(invoice_ts,12,2) AS INTEGER) AS hour,
       round(sum(amount), 2), count(DISTINCT invoice)
FROM fact_lines
WHERE line_type IN ('sale','service')
GROUP BY weekday, hour;
"""

FINDINGS_SQL: tuple[str, ...] = (
    """INSERT INTO findings SELECT 'orders', count(DISTINCT invoice),
        'distinct invoice numbers in the fact table' FROM fact_lines""",
    """INSERT INTO findings SELECT 'customers', count(*),
        'customers with at least one sale' FROM rfm""",
    f"""INSERT INTO findings SELECT 'revenue_net',
        round(sum(CASE WHEN line_type IN {REVENUE_TYPES} OR line_type='return' THEN amount ELSE 0 END), 2),
        'sales plus returns plus service' FROM fact_lines""",
    """INSERT INTO findings SELECT 'revenue_sales',
        round(sum(CASE WHEN line_type='sale' THEN amount ELSE 0 END), 2), 'sale lines only' FROM fact_lines""",
    """INSERT INTO findings SELECT 'revenue_returns',
        round(sum(CASE WHEN line_type='return' THEN amount ELSE 0 END), 2), 'return lines only, negative' FROM fact_lines""",
    """INSERT INTO findings SELECT 'revenue_service',
        round(sum(CASE WHEN line_type='service' THEN amount ELSE 0 END), 2),
        'postage, fees and vouchers' FROM fact_lines""",
    """INSERT INTO findings SELECT 'guest_revenue_share',
        round((SELECT sum(amount) FROM fact_lines WHERE customer_id IS NULL AND line_type IN ('sale','service'))
              / NULLIF((SELECT sum(amount) FROM fact_lines WHERE line_type IN ('sale','service')), 0), 4),
        'share of revenue with no customer id'""",
    """INSERT INTO findings SELECT 'return_value_share',
        round(-1.0 * (SELECT sum(amount) FROM fact_lines WHERE line_type='return')
              / NULLIF((SELECT sum(amount) FROM fact_lines WHERE line_type='sale'), 0), 4),
        'returned value as a share of sales'""",
    """INSERT INTO findings SELECT 'return_line_share',
        round(1.0 * (SELECT count(*) FROM fact_lines WHERE line_type='return')
              / (SELECT count(*) FROM fact_lines), 4), 'share of lines that are returns'""",
    """INSERT INTO findings SELECT 'one_time_customers',
        round(1.0 * sum(CASE WHEN frequency = 1 THEN 1 ELSE 0 END) / count(*), 4),
        'share of customers with a single order' FROM rfm""",
    """INSERT INTO findings SELECT 'repeat_revenue_share',
        round((SELECT sum(monetary) FROM rfm WHERE frequency > 1) / NULLIF((SELECT sum(monetary) FROM rfm), 0), 4),
        'share of sale revenue from repeat customers'""",
    """INSERT INTO findings SELECT 'avg_order_value',
        round((SELECT sum(amount) FROM fact_lines WHERE line_type='sale')
              / NULLIF((SELECT count(DISTINCT invoice) FROM fact_lines WHERE line_type='sale'), 0), 2),
        'sale revenue per invoice'""",
    """INSERT INTO findings SELECT 'median_order_value',
        round((SELECT avg(total) FROM (SELECT sum(amount) AS total FROM fact_lines WHERE line_type='sale'
               GROUP BY invoice ORDER BY total
               LIMIT 2 - (SELECT count(DISTINCT invoice) FROM fact_lines WHERE line_type='sale') % 2
               OFFSET (SELECT (count(DISTINCT invoice) - 1) / 2 FROM fact_lines WHERE line_type='sale'))), 2),
        'middle invoice value'""",
    """INSERT INTO findings SELECT 'top_customer_share',
        round((SELECT max(monetary) FROM rfm) / NULLIF((SELECT sum(monetary) FROM rfm), 0), 4),
        'the single largest customer'""",
    """INSERT INTO findings SELECT 'products', (SELECT count(*) FROM dim_product), 'distinct stock codes'""",
    """INSERT INTO findings SELECT 'countries', (SELECT count(*) FROM by_country), 'shipping countries'""",
    """INSERT INTO findings SELECT 'months', (SELECT count(*) FROM monthly), 'months with activity'""",
    """INSERT INTO findings SELECT 'adjustment_lines',
        (SELECT count(*) FROM fact_lines WHERE line_type='return' AND unit_price=0),
        'negative-quantity lines at zero price: stock written off, not refunded'""",
    """INSERT INTO findings SELECT 'largest_invoice_value',
        (SELECT round(max(total),2) FROM (SELECT sum(amount) AS total FROM fact_lines GROUP BY invoice)),
        'the largest single invoice in two years'""",
)


TARGETS = (0.01, 0.05, 0.10, 0.20)


def concentration(conn: sqlite3.Connection) -> None:
    """Pareto curves: what share of revenue the top 1, 5, 10 and 20% bring in.

    The ranking is the whole point, so the cut is taken at the row nearest each
    target share of the population rather than at a rounded row number.
    """
    rows = []
    for dimension, sql in (
        ("products", "SELECT sum(amount) AS revenue FROM fact_lines"
                     " WHERE line_type IN ('sale','service') GROUP BY stock_code ORDER BY revenue DESC"),
        ("customers", "SELECT sum(amount) AS revenue FROM fact_lines"
                      " WHERE line_type='sale' AND customer_id IS NOT NULL"
                      " GROUP BY customer_id ORDER BY revenue DESC"),
    ):
        values = [row[0] or 0 for row in conn.execute(sql)]
        total = sum(values) or 1
        running = 0
        taken: set[int] = set()
        for index, value in enumerate(values, start=1):
            running += value
            share_of_count = index / len(values)
            for target in TARGETS:
                if target not in taken and share_of_count >= target:
                    taken.add(target)
                    rows.append((dimension, target, round(running / total, 4), index))
    conn.executemany("INSERT OR REPLACE INTO concentration VALUES (?,?,?,?)", rows)


ANALYSIS_TABLES = ("monthly", "rfm", "cohort", "top_products", "by_country", "by_hour",
                   "concentration", "findings", "reconciliation")


def run_analysis(conn: sqlite3.Connection) -> None:
    """Re-runnable: the analysis tables are rebuilt, the facts are left alone."""
    for table in ANALYSIS_TABLES:
        conn.execute(f"DELETE FROM {table}")
    conn.commit()
    for statement in (MONTHLY, RFM, COHORT, TOP_PRODUCTS, BY_COUNTRY, BY_HOUR, *FINDINGS_SQL):
        conn.executescript(statement)
    concentration(conn)
    conn.commit()


def reconcile(conn: sqlite3.Connection, stats: RunStats) -> list[tuple]:
    checks: list[tuple] = []

    def check(name: str, left: float, right: float, note: str) -> None:
        ok = 1 if abs(left - right) < 0.01 else 0
        checks.append((name, round(left, 2), round(right, 2), ok, note))

    fact_rows = conn.execute("SELECT count(*) FROM fact_lines").fetchone()[0]
    quarantined = conn.execute("SELECT count(*) FROM quarantine").fetchone()[0]
    staged = conn.execute("SELECT count(*) FROM stg_orders").fetchone()[0]
    check("row count", staged, fact_rows + quarantined + stats.excluded,
          "every staged row is a fact, quarantined, or a blank line")

    fact_money = conn.execute("SELECT coalesce(sum(amount),0) FROM fact_lines").fetchone()[0]
    quarantine_money = conn.execute("SELECT coalesce(sum(amount_at_stake),0) FROM quarantine").fetchone()[0]
    check("money in equals money out", stats.staged_money, fact_money + quarantine_money,
          "the sum of every raw line equals the facts plus the quarantined rows")

    by_type = dict(conn.execute("SELECT line_type, round(sum(amount),2) FROM fact_lines GROUP BY line_type"))
    check("line types add up", sum(by_type.values()), fact_money,
          "sale + return + service + zero_price + adjustment equals the fact total")

    monthly_net = conn.execute("SELECT round(sum(net),2) FROM monthly").fetchone()[0]
    check("monthly net equals fact net", monthly_net or 0, fact_money,
          "the monthly table is a re-grouping of the same money, not a second calculation")

    log_moved = conn.execute("SELECT coalesce(sum(rows_moved),0) FROM rule_log").fetchone()[0]
    check("rule log covers quarantine", log_moved, quarantined,
          "every quarantined row is attributed to exactly one rule")

    conn.executemany("INSERT OR REPLACE INTO reconciliation VALUES (?,?,?,?,?)", checks)
    conn.commit()
    return checks
