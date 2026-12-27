"""Every cleaning decision in one place.

A rule is a named, testable statement about the raw export. Each one records why
it exists, what it does to a row, and how much money the rows it touched are
worth, so the report can show the cost of the mess instead of just describing it.

Treatments:
  exclude     the row carries no information at all
  quarantine  the row cannot be trusted, so it leaves the fact table but is kept
              in a quarantine table with the rule that rejected it
  keep        the row is real data with a tag (a return, a service line, a guest)
  dedupe      the row is a double entry of a row already counted
"""
from __future__ import annotations

from dataclasses import dataclass

# Stock codes that are not products. Postage, fees, samples and vouchers are real
# revenue, so they stay in the fact table tagged as service lines rather than
# being dropped: dropping them would silently understate what the business took.
SERVICE_CODES = {
    "POST": "postage",
    "DOT": "carriage",
    "C2": "carriage",
    "M": "manual",
    "S": "samples",
    "D": "discount",
    "BANK CHARGES": "bank charges",
    "AMAZONFEE": "marketplace fee",
    "ADJUST": "adjustment",
    "CRUK": "charity",
    "PADS": "pads",
}

SERVICE_PREFIXES = {
    "GIFT_": "gift voucher",
    "DCGS": "gift voucher",
}


@dataclass(frozen=True)
class Rule:
    id: str
    name: str
    why: str
    treatment: str
    tag: str | None = None


RULES: tuple[Rule, ...] = (
    Rule("R01", "blank row", "The export ends with empty rows; they carry nothing.", "exclude"),
    Rule("R02", "no invoice number", "Without an invoice a line cannot be tied to an order.", "quarantine"),
    Rule("R03", "no stock code", "Without a stock code the line cannot be tied to a product.", "quarantine"),
    Rule("R04", "quantity is not a number", "A line whose quantity cannot be read cannot be summed.", "quarantine"),
    Rule("R05", "price is not a number", "A line whose price cannot be read cannot be summed.", "quarantine"),
    Rule("R06", "date will not parse", "A line with no date cannot sit in a time series.", "quarantine"),
    Rule("R07", "date outside the export window", "The file covers Dec 2009 to Dec 2011; anything outside it is a typo.", "quarantine"),
    Rule("R08", "cancelled invoice", "Invoices starting with C reverse an earlier sale. Kept as returns, never netted into sales.", "keep", "return"),
    Rule("R09", "negative quantity on a live invoice", "A negative quantity without a C invoice is still stock going back; tagged so it is not read as a sale.", "keep", "return"),
    Rule("R10", "zero price", "Free replacements and write-offs. Real lines with no revenue, kept so the row count reconciles.", "keep", "zero_price"),
    Rule("R11", "negative price", "Price corrections. Kept and tagged so they never look like sales.", "keep", "adjustment"),
    Rule("R12", "quantity above 10,000", "Bulk pallet orders are real, but they distort averages; flagged, not deleted.", "keep", "sale"),
    Rule("R13", "no customer id", "Guest checkouts. Kept: they are real revenue, but they cannot join a customer.", "keep", "sale"),
    Rule("R14", "no description", "The product is known from other lines; the description is filled from the stock code.", "keep", "sale"),
    Rule("R15", "duplicate line", "The same invoice, product, quantity, price and timestamp twice is a double entry, not two sales.", "dedupe"),
    Rule("R16", "service line", "Postage, fees, vouchers and samples are revenue but not products.", "keep", "service"),
    Rule("R17", "zero quantity", "A line with no units moves no stock and no money.", "quarantine"),
    Rule("R18", "unit price above 10,000", "A price that large is usually a keying error; flagged so a human looks.", "keep", "sale"),
)

RULE_BY_ID = {r.id: r for r in RULES}


def service_kind(stock_code: str) -> str | None:
    code = (stock_code or "").strip().upper()
    if code in SERVICE_CODES:
        return SERVICE_CODES[code]
    for prefix, kind in SERVICE_PREFIXES.items():
        if code.startswith(prefix):
            return kind
    return None
