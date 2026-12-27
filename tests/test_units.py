"""The parsers decide what counts as data, so they get their own tests."""
import pytest

from orders_etl.pipeline import normalise_customer, parse_date, parse_float, parse_int
from orders_etl.rules import service_kind


@pytest.mark.parametrize("raw,expected", [("12", 12), (" 12 ", 12), ("12.0", 12), ("-3", -3), ("", None),
                                          ("abc", None), ("1.5", None), ("1,200", 1200)])
def test_parse_int(raw, expected):
    assert parse_int(raw) == expected


@pytest.mark.parametrize("raw,expected", [("6.95", 6.95), (" 0 ", 0.0), ("-2.5", -2.5), ("", None),
                                          ("xyz", None), ("1,200.50", 1200.5)])
def test_parse_float(raw, expected):
    assert parse_float(raw) == expected


def test_parse_date_accepts_the_formats_in_the_file():
    assert parse_date("2010-01-05 10:00:00").year == 2010
    assert parse_date("05/03/2010 09:00:00").month == 3
    assert parse_date("2010-01-05").day == 5
    assert parse_date("31/02/2010") is None       # not a real date
    assert parse_date("2010-13-01") is None
    assert parse_date("") is None


def test_customer_normalisation():
    assert normalise_customer("13085") == "13085"
    assert normalise_customer("13085.0") == "13085"
    assert normalise_customer("  ") is None
    assert normalise_customer("") is None


def test_service_codes():
    assert service_kind("POST") == "postage"
    assert service_kind("post") == "postage"
    assert service_kind("GIFT_0001_20") == "gift voucher"
    assert service_kind("DCGS0058") == "gift voucher"
    assert service_kind("85123A") is None
