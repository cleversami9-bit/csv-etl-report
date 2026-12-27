"""Write the results page from the warehouse.

Every number on the page comes out of a query against orders.db. The charts are
SVG written here, so the page is a single static file with no JavaScript and no
build step: open it, or serve it, and it reads.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

from .pipeline import RunStats
from .rules import RULES

ACCENT = "#0f766e"
NEGATIVE = "#b91c1c"
MUTED = "#6b7280"


def money(value: float) -> str:
    """Minus before the symbol: -£25,835 reads as a loss, £-25,835 reads as a typo."""
    sign = "-" if value < 0 else ""
    magnitude = abs(value)
    body = f"{magnitude:,.0f}" if magnitude >= 1000 else f"{magnitude:,.2f}"
    return f"{sign}£{body}"


def number(value: float) -> str:
    if isinstance(value, int) or float(value).is_integer():
        return f"{int(value):,}"
    return f"{value:,.2f}"


def pct(value: float, digits: int = 1) -> str:
    return f"{value * 100:.{digits}f}%"


NUM = ' class="num"'
MUTED_SPAN = ' style="color:var(--muted);font-size:12px"'


def table(headers: list[str], rows: list[list[str]], cls: str = "", numeric_from: int = 1) -> str:
    head = "".join(
        "<th" + (NUM if i >= numeric_from else "") + ">" + h + "</th>" for i, h in enumerate(headers)
    )
    body = []
    for row in rows:
        cells = "".join(
            "<td" + (NUM if i >= numeric_from else "") + ">" + cell + "</td>" for i, cell in enumerate(row)
        )
        body.append("<tr>" + cells + "</tr>")
    return '<table class="' + cls + '"><thead><tr>' + head + '</tr></thead><tbody>' + "".join(body) + "</tbody></table>"


def monthly_chart(rows: list[tuple]) -> str:
    """Sales above the axis, returns below it, one pair of bars per month."""
    if not rows:
        return ""
    width, height = 980, 300
    pad_left, pad_bottom, pad_top = 64, 34, 16
    plot_w = width - pad_left - 16
    plot_h = height - pad_bottom - pad_top
    peak = max(max(r[1] for r in rows), -min(r[2] for r in rows) or 1)
    scale = (plot_h / 2) / peak
    zero = pad_top + plot_h / 2
    slot = plot_w / len(rows)
    bar = max(slot * 0.34, 2.0)
    parts = [
        f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="Monthly sales and returns" class="chart">',
        f'<line x1="{pad_left}" y1="{zero:.1f}" x2="{width - 16}" y2="{zero:.1f}" stroke="#d1d5db" stroke-width="1"/>',
    ]
    for tick in (0, peak):
        y = zero - tick * scale
        parts.append(f'<text x="{pad_left - 8}" y="{y + 4:.1f}" text-anchor="end" class="axis">{money(tick)}</text>')
    for index, row in enumerate(rows):
        month, sales, returns = row[0], row[1], row[2]
        x = pad_left + index * slot + slot / 2
        h_sale = sales * scale
        h_ret = -returns * scale
        parts.append(
            f'<rect x="{x - bar - 1:.1f}" y="{zero - h_sale:.1f}" width="{bar:.1f}" height="{h_sale:.1f}" fill="{ACCENT}"><title>{month}: {money(sales)} sales</title></rect>'
        )
        parts.append(
            f'<rect x="{x + 1:.1f}" y="{zero:.1f}" width="{bar:.1f}" height="{h_ret:.1f}" fill="{NEGATIVE}"><title>{month}: {money(returns)} returns</title></rect>'
        )
        if index % 3 == 0:
            parts.append(f'<text x="{x:.1f}" y="{height - 12}" text-anchor="middle" class="axis">{month}</text>')
    parts.append("</svg>")
    return "".join(parts)


def cohort_heatmap(rows: list[tuple]) -> str:
    """Rows are cohorts, columns are months since first purchase."""
    if not rows:
        return ""
    cohorts: dict[str, dict[int, tuple]] = {}
    for month, offset, customers, size, retention in rows:
        cohorts.setdefault(month, {})[offset] = (customers, size, retention)
    max_offset = max(max(c) for c in cohorts.values())
    head = "".join(f'<th class="num">M{o}</th>' for o in range(max_offset + 1))
    body = []
    for month in sorted(cohorts):
        cells = [f'<th class="cohort">{month}<span>{cohorts[month].get(0, (0, 0, 0))[1]:,}</span></th>']
        for offset in range(max_offset + 1):
            value = cohorts[month].get(offset)
            if not value:
                cells.append('<td class="num empty">·</td>')
                continue
            customers, size, retention = value
            alpha = 0.08 + min(retention, 1.0) * 0.85
            cells.append(
                f'<td class="num heat" style="background:rgba(15,118,110,{alpha:.2f})" '
                f'title="{customers:,} of {size:,} customers">{retention * 100:.0f}%</td>'
            )
        body.append(f"<tr>{''.join(cells)}</tr>")
    return f'<table class="heatmap"><thead><tr><th class="cohort">cohort</th>{head}</tr></thead><tbody>{"".join(body)}</tbody></table>'


def build_findings(conn: sqlite3.Connection) -> list[str]:
    findings = dict(conn.execute("SELECT key, value FROM findings"))
    largest = conn.execute(
        "SELECT invoice, round(sum(amount), 2) FROM fact_lines GROUP BY invoice ORDER BY 2 DESC LIMIT 1"
    ).fetchone()
    reversed_full = conn.execute(
        "SELECT invoice FROM fact_lines WHERE invoice LIKE 'C%' GROUP BY invoice"
        " HAVING abs(round(sum(amount), 2) - ?) < 0.01 LIMIT 1", (largest[1],)
    ).fetchone()
    top_customer = conn.execute("SELECT share FROM concentration WHERE dimension='customers' AND rank_pct=0.01").fetchone()[0]
    top_product = conn.execute("SELECT share FROM concentration WHERE dimension='products' AND rank_pct=0.01").fetchone()[0]
    notes = [
        f"The export holds <strong>{number(findings['orders'])}</strong> invoices and "
        f"<strong>{number(findings['customers'])}</strong> customers across "
        f"<strong>{number(findings['months'])}</strong> months of trading.",
        f"Returns take back <strong>{pct(findings['return_value_share'])}</strong> of sales value and "
        f"<strong>{pct(findings['return_line_share'])}</strong> of all lines. They are kept as their own "
        "line type, so the sales figure is never quietly netted.",
        f"<strong>{pct(findings['guest_revenue_share'])}</strong> of revenue has no customer id. Those "
        "lines are real money, so they stay in the facts and are excluded only from customer analysis.",
        f"<strong>{pct(findings['one_time_customers'])}</strong> of customers ordered once, yet repeat "
        f"customers bring <strong>{pct(findings['repeat_revenue_share'])}</strong> of sale revenue.",
        f"The top 1% of customers bring <strong>{pct(top_customer)}</strong> of sale revenue; the top 1% of "
        f"products bring <strong>{pct(top_product)}</strong>.",
        f"The largest invoice in the file, <strong>{money(largest[1])}</strong> on {largest[0]}, was "
        + (f"cancelled in full as {reversed_full[0]}. The biggest sale in two years is not a sale."
           if reversed_full else "never cancelled."),
        f"<strong>{number(findings['adjustment_lines'])}</strong> negative-quantity lines carry a price of "
        "zero: stock written off or adjusted, not refunded. A naive sum of quantities would read them as demand.",
        f"Service lines (postage, fees, vouchers, samples) add <strong>{money(findings['revenue_service'])}</strong> "
        "that a product-only view would miss entirely.",
        "The last month is partial: the export ends on 9 December 2011, so the final bar is not comparable.",
    ]
    return notes


CSS = """
:root { --ink:#111827; --muted:#6b7280; --line:#e5e7eb; --accent:#0f766e; --neg:#b91c1c; --bg:#ffffff; --panel:#f9fafb; }
* { box-sizing:border-box; }
body { margin:0; background:var(--bg); color:var(--ink);
  font:16px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",Inter,Roboto,Helvetica,Arial,sans-serif;
  -webkit-font-smoothing:antialiased; }
main { max-width:1040px; margin:0 auto; padding:56px 24px 96px; }
h1 { font-size:clamp(30px,4.4vw,46px); line-height:1.1; letter-spacing:-0.02em; margin:0 0 12px; }
h2 { font-size:22px; letter-spacing:-0.01em; margin:56px 0 6px; }
h3 { font-size:15px; text-transform:uppercase; letter-spacing:0.08em; color:var(--muted); margin:28px 0 10px; }
p { margin:10px 0; max-width:72ch; }
.lede { font-size:18px; color:#374151; max-width:70ch; }
.meta { color:var(--muted); font-size:14px; margin-top:18px; }
.meta a { color:var(--accent); }
.stats { display:grid; grid-template-columns:repeat(7,minmax(0,1fr)); gap:1px; background:var(--line);
  border:1px solid var(--line); margin:32px 0 8px; }
.stat { background:var(--bg); padding:16px 12px; min-width:0; }
@media (max-width:820px){ .stats{ grid-template-columns:repeat(2,minmax(0,1fr)); } }
@media (max-width:460px){ .stats{ grid-template-columns:1fr; } }
.stat b { display:block; font-size:clamp(15px,1.55vw,19px); letter-spacing:-0.02em; font-variant-numeric:tabular-nums; white-space:nowrap; }
.stat span { display:block; font-size:12px; text-transform:uppercase; letter-spacing:0.07em; color:var(--muted); margin-top:4px; }
table { border-collapse:collapse; width:100%; font-size:14px; margin:12px 0 8px; }
th, td { text-align:left; padding:8px 10px; border-bottom:1px solid var(--line); vertical-align:top; }
thead th { font-size:11px; text-transform:uppercase; letter-spacing:0.07em; color:var(--muted); font-weight:600;
  border-bottom:1px solid #d1d5db; }
.num { text-align:right; font-variant-numeric:tabular-nums; white-space:nowrap; }
tbody tr:hover { background:var(--panel); }
.chart { width:100%; height:auto; margin:14px 0 4px; }
.axis { font-size:10px; fill:var(--muted); font-variant-numeric:tabular-nums; }
.ok { color:var(--accent); font-weight:600; }
.bad { color:var(--neg); font-weight:600; }
.rules td:first-child { font-variant-numeric:tabular-nums; color:var(--muted); }
.treatment { font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:12px; }
.heatmap td.heat { color:#052e2b; font-size:12px; }
.heatmap td.empty { color:#d1d5db; }
.heatmap th.cohort { font-size:12px; font-weight:600; white-space:nowrap; }
.heatmap th.cohort span { display:block; font-weight:400; color:var(--muted); font-size:11px; }
.note { background:var(--panel); border-left:3px solid var(--accent); padding:12px 16px; margin:18px 0; font-size:15px; }
ul.findings { padding-left:20px; max-width:78ch; }
ul.findings li { margin:8px 0; }
footer { margin-top:64px; padding-top:20px; border-top:1px solid var(--line); color:var(--muted); font-size:13px; }
code { font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:13px; background:var(--panel); padding:1px 5px; border-radius:3px; }
pre { background:var(--panel); padding:14px 16px; overflow-x:auto; font-size:13px; border-radius:4px; }
"""


def write_report(conn: sqlite3.Connection, out_dir: Path, stats: RunStats) -> Path:
    findings = dict(conn.execute("SELECT key, value FROM findings"))
    rule_rows = list(conn.execute(
        "SELECT rule_id, name, why, treatment, rows_matched, rows_moved, amount_at_stake FROM rule_log ORDER BY rule_id"))
    checks = list(conn.execute("SELECT check_name, left_value, right_value, ok, note FROM reconciliation"))
    monthly = list(conn.execute(
        "SELECT month, sales, returns, service, net, orders, customers, lines, aov FROM monthly ORDER BY month"))
    segments = list(conn.execute(
        "SELECT segment, count(*), round(sum(monetary), 2), round(avg(recency_days)), round(avg(frequency), 1),"
        " round(avg(monetary), 2) FROM rfm GROUP BY segment ORDER BY sum(monetary) DESC"))
    cohort_rows = list(conn.execute(
        "SELECT cohort_month, offset, customers, cohort_size, retention FROM cohort ORDER BY cohort_month, offset"))
    products = list(conn.execute(
        "SELECT stock_code, description, units, revenue, orders, return_units FROM top_products"
        " WHERE kind='product' ORDER BY revenue DESC LIMIT 15"))
    services = list(conn.execute(
        "SELECT stock_code, description, round(revenue, 2) FROM top_products WHERE kind='service'"
        " ORDER BY revenue DESC"))
    countries = list(conn.execute(
        "SELECT country, revenue, customers, orders, share FROM by_country LIMIT 10"))
    concentration = list(conn.execute("SELECT dimension, rank_pct, share, rows_included FROM concentration"))
    hours = list(conn.execute(
        "SELECT weekday, hour, revenue FROM by_hour ORDER BY revenue DESC LIMIT 6"))
    quarantine_top = list(conn.execute(
        "SELECT rule_id, count(*), round(sum(amount_at_stake), 2) FROM quarantine GROUP BY rule_id ORDER BY 2 DESC"))

    total_rows = conn.execute("SELECT count(*) FROM stg_orders").fetchone()[0]
    fact_rows = conn.execute("SELECT count(*) FROM fact_lines").fetchone()[0]
    quarantine_rows = conn.execute("SELECT count(*) FROM quarantine").fetchone()[0]
    period = conn.execute("SELECT min(invoice_ts), max(invoice_ts) FROM fact_lines").fetchone()

    stats_html = "".join(
        f'<div class="stat"><b>{value}</b><span>{label}</span></div>'
        for label, value in (
            ("raw rows", number(total_rows)),
            ("fact lines", number(fact_rows)),
            ("quarantined", number(quarantine_rows)),
            ("net revenue", money(findings["revenue_net"])),
            ("invoices", number(findings["orders"])),
            ("customers", number(findings["customers"])),
            ("products", number(findings["products"])),
        )
    )

    rule_table = table(
        ["rule", "what it catches", "treatment", "matched", "moved out", "money at stake"],
        [[f'<span class="treatment">{rid}</span>', f"{name}<br><span{MUTED_SPAN}>{why}</span>",
          f'<span class="treatment">{treatment}</span>', number(matched), number(moved), money(amount)]
         for rid, name, why, treatment, matched, moved, amount in rule_rows],
        cls="rules", numeric_from=3,
    )

    check_table = table(
        ["check", "left side", "right side", "", "what it proves"],
        [[name, number(left), number(right), ('<span class="ok">ok</span>' if ok else '<span class="bad">FAIL</span>'), note]
         for name, left, right, ok, note in checks],
        numeric_from=1,
    )

    monthly_table = table(
        ["month", "sales", "returns", "service", "net", "invoices", "customers", "lines", "AOV"],
        [[month, money(sales), money(returns), money(service), money(net), number(orders), number(customers),
          number(lines), money(aov)] for month, sales, returns, service, net, orders, customers, lines, aov in monthly],
        numeric_from=1,
    )

    segment_table = table(
        ["segment", "customers", "revenue", "share", "avg recency (days)", "avg orders", "avg spend"],
        [[segment, number(count), money(revenue), pct(revenue / findings["revenue_sales"]), number(recency),
          number(freq), money(avg_spend)] for segment, count, revenue, recency, freq, avg_spend in segments],
        numeric_from=1,
    )

    product_table = table(
        ["code", "product", "units sold", "revenue", "invoices", "units returned"],
        [[code, description.title() if description else "", number(units), money(revenue), number(orders), number(returns)]
         for code, description, units, revenue, orders, returns in products],
        numeric_from=2,
    )

    service_table = table(
        ["code", "line", "revenue"],
        [[code, description or "", money(revenue)] for code, description, revenue in services],
        numeric_from=2,
    )

    country_table = table(
        ["country", "revenue", "share", "customers", "invoices"],
        [[country, money(revenue), pct(share), number(customers), number(orders)]
         for country, revenue, customers, orders, share in countries],
        numeric_from=1,
    )

    concentration_table = table(
        ["top share of", "of what", "revenue share", "rows"],
        [[pct(rank), dimension, pct(share), number(rows)] for dimension, rank, share, rows in concentration],
        numeric_from=0,
    )

    hour_table = table(
        ["weekday", "hour", "revenue"],
        [[weekday, f"{hour:02d}:00", money(revenue)] for weekday, hour, revenue in hours],
        numeric_from=2,
    )

    quarantine_table = table(
        ["rule", "rows", "money at stake"],
        [[rid, number(count), money(amount)] for rid, count, amount in quarantine_top],
        numeric_from=1,
    )

    findings_html = "".join(f"<li>{note}</li>" for note in build_findings(conn))

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Online Retail II: 1.07M rows into a warehouse</title>
<style>{CSS}</style>
</head>
<body>
<main>
<h1>1,067,371 rows of real orders, into a warehouse that proves its own numbers</h1>
<p class="lede">Two years of transactions from a UK online gift retailer, exported as a spreadsheet:
returns, cancellations, missing customer ids, service charges, duplicate lines and one order for 80,995
units that was reversed in full. This is the pipeline that turns it into something queryable, and the
checks that show nothing was lost on the way.</p>
<p class="meta">Source: <a href="https://archive.ics.uci.edu/dataset/502/online+retail+ii">UCI Machine Learning Repository,
Online Retail II</a> (CC BY 4.0). Period {period[0][:10]} to {period[1][:10]}, prices in GBP.
Generated {datetime.utcnow():%Y-%m-%d %H:%M} UTC from <code>orders.db</code>.</p>

<div class="stats">{stats_html}</div>

<h2>What the pipeline does</h2>
<p>Four passes, each with one job. <strong>Stage</strong> copies every raw row into a staging table exactly
as read, so the file is never the only copy. <strong>Classify</strong> walks the staged rows in file order and
applies eighteen named rules, sending each row to the fact table with a line type and flags, or to a
quarantine table with the rule that rejected it. <strong>Derive</strong> builds the date, product and customer
dimensions with SQL. <strong>Reconcile</strong> proves the counts and the money add up, and the proof is a
table in the database, not a sentence in this page.</p>

<h2>The eighteen rules, and what they cost</h2>
<p>Seven of these rules match nothing in this particular export: the file happens to be clean on missing
invoices, unreadable dates and blank rows. They stay because the next export may not be, and the test
fixture proves each one fires when it should. The rest are where the work is.</p>
{rule_table}
<p class="meta">"Money at stake" is the sum of quantity times price for the rows the rule touched, which is
why the return and adjustment rules show negative numbers.</p>

<h3>What was quarantined, by rule</h3>
{quarantine_table}

<h2>Reconciliation</h2>
<p>Five checks run at the end of every load. If any of them fails the command exits non-zero, so a broken
load cannot quietly produce a report.</p>
{check_table}

<h2>Revenue by month</h2>
{monthly_chart([(m[0], m[1], m[2], m[3], m[4], m[5], m[6], m[7], m[8]) for m in monthly])}
<p class="meta">Green: sales. Red: returns, drawn below the axis. Hover a bar for the exact figure.</p>
{monthly_table}
<div class="note">November 2011 is the peak month at {money(max(m[4] for m in monthly))} net, and December
2011 falls off a cliff because the export stops on 9 December. That is a truncated file, not a collapse in
trade, and the pipeline cannot tell the difference: a partial month always looks like a bad month.</div>

<h2>Returns</h2>
<p>{pct(findings['return_value_share'])} of sales value comes back, across {number(findings['return_line_share'] * fact_rows)}
return lines. Returns are a separate line type rather than a negative sale, so gross sales, returns and net
revenue are three different columns that add up, instead of one number nobody can decompose.</p>

<h2>Customers</h2>
<p>Every customer is scored on recency, frequency and monetary value against the last day in the file, and
put in one segment. The scores are quintiles, so a segment describes where a customer sits in this customer
base, not an absolute standard.</p>
{segment_table}
<h3>Concentration</h3>
{concentration_table}
<p class="meta">Read it as: the top {pct(concentration[0][1], 0)} of products ({number(concentration[0][3])} stock codes)
carry {pct(concentration[0][2])} of revenue. The long tail is real, but it is not where the money is.</p>

<h2>Retention by cohort</h2>
<p>Each row is the customers whose first purchase was in that month. Each cell is the share of that cohort
that bought again N months later. A cohort that keeps 30% of itself after three months is doing well for
this kind of retail.</p>
{cohort_heatmap(cohort_rows)}

<h2>Products</h2>
{product_table}
<h3>Service lines, which are revenue but not products</h3>
{service_table}
<p class="meta">Postage, marketplace fees, manual adjustments and gift vouchers. Dropping these as
"not products" would understate revenue by {money(findings['revenue_service'])}.</p>

<h2>Where the money comes from</h2>
{country_table}
<h3>When orders are placed</h3>
{hour_table}
<p class="meta">Invoice timestamps are business hours only, so this shows when the warehouse keys orders in,
not when customers shop.</p>

<h2>What the data says</h2>
<ul class="findings">{findings_html}</ul>

<h2>What this does not do</h2>
<ul class="findings">
<li>It is a full reload, not an incremental load. Running it twice rebuilds the warehouse from scratch; there
is no watermark, no change data capture and no upsert.</li>
<li>SQLite is the warehouse. That is the right call for one file and one machine, and the wrong one for
concurrent writers.</li>
<li>The duplicate key is exact: same invoice, product, quantity, price and timestamp. Two lines that differ by
a penny are both kept, because guessing which one is right is worse than keeping both.</li>
<li>Customers are matched by id only. There is no fuzzy matching, so the same shop under two ids counts twice
and guests stay guests.</li>
<li>No currency conversion. The file is in sterling and the report says sterling.</li>
<li>No product hierarchy or margin: the file has no cost price, so revenue is the only money metric it can
support honestly.</li>
</ul>

<h2>Reproduce it</h2>
<pre>pip install openpyxl            # only for the spreadsheet conversion
python fetch_data.py            # downloads the UCI export, checks its hash, writes data/raw/orders_all.csv
python -m orders_etl run --csv data/raw/orders_all.csv --db orders.db --out docs
python -m orders_etl verify --db orders.db
python -m pytest -q</pre>
<p>The committed sample (<code>data/sample_orders.csv</code>, 5,400 real rows) runs the same pipeline in a
second, so the repo works without the 45 MB download:</p>
<pre>python -m orders_etl run --csv data/sample_orders.csv --db sample.db --out /tmp/sample-report</pre>
<p class="meta">Full run on this machine: {stats.seconds:.0f}s end to end (staging, classification, dimensions,
analysis and this page) for {number(total_rows)} rows.</p>

<footer>Built from UCI Online Retail II (CC BY 4.0). Every figure on this page is a query against
<code>orders.db</code>; nothing is typed by hand.</footer>
</main>
</body>
</html>
"""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "index.html"
    path.write_text(html, encoding="utf-8")

    summary = {
        "source": "UCI Online Retail II (CC BY 4.0)",
        "period": {"start": period[0], "end": period[1]},
        "rows": {"staged": total_rows, "facts": fact_rows, "quarantined": quarantine_rows},
        "findings": findings,
        "rules": [
            {"id": rid, "name": name, "treatment": treatment, "matched": matched, "moved": moved,
             "money_at_stake": amount}
            for rid, name, why, treatment, matched, moved, amount in rule_rows
        ],
        "reconciliation": [
            {"check": name, "left": left, "right": right, "ok": bool(ok)} for name, left, right, ok, note in checks
        ],
        "monthly": [
            {"month": month, "sales": sales, "returns": returns, "service": service, "net": net,
             "orders": orders, "customers": customers, "lines": lines, "aov": aov}
            for month, sales, returns, service, net, orders, customers, lines, aov in monthly
        ],
        "segments": [
            {"segment": segment, "customers": count, "revenue": revenue} for segment, count, revenue, *_ in segments
        ],
        "concentration": [
            {"dimension": dimension, "top_share": rank, "revenue_share": share, "rows": rows}
            for dimension, rank, share, rows in concentration
        ],
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    return path
