import html
import re

import pytest
from fava.application import create_app

from beancount_sg.ext.period_status import uncategorized_accounts

EXTENSION = '2020-01-01 custom "fava-extension" "beancount_sg.ext.period_status"'
LEDGER = """
option "title" "Test"
2023-01-01 open Equity:Opening
2023-01-01 open Expenses:Unknown
2023-01-01 open Assets:Untracked
2023-01-01 open Assets:Checking USD
  fava-uptodate-indication: TRUE
2023-07-01 open Assets:Old USD
  fava-uptodate-indication: TRUE
2023-09-30 close Assets:Old

2023-01-10 * "Opening"
  Assets:Checking  100 USD
  Equity:Opening
2023-04-01 balance Assets:Checking  100 USD
2023-05-01 * "Mystery"
  Assets:Checking  -10 USD
  Expenses:Unknown
2023-07-01 balance Assets:Checking  90 USD
"""
# Documents for every period, with only a feed's for the first.
LEDGER += """
2023-04-01 document Assets:Checking "statement.pdf"
  period: "2023-Q1"
  source: "feed"
2023-12-31 document Assets:Checking "statement.pdf"
  period: "2023-04 - 2023-12"
2023-09-30 document Assets:Old "statement.pdf"
  period: "2023-Q3"
"""


def page(tmp_path, config="", query="?time=2023", ledger=LEDGER):
    path = tmp_path / "main.beancount"
    path.write_text(f"{EXTENSION} {config}\n{ledger}")
    client = create_app([path], load=True).test_client()
    return client.get(f"/test/extension/PeriodStatus/{query}").get_data(as_text=True)


def cells(body, account):
    """The classes and tooltip of each of an account's periods."""
    [row] = re.findall(rf"<tr>(?:(?!</tr>).)*>{re.escape(account)}</a>.*?</tr>", body, re.DOTALL)
    found = re.findall(r'class="ps-cell ([^"]*)".*?title="([^"]*)"', row, re.DOTALL)
    return [(classes, html.unescape(tooltip)) for classes, tooltip in found]


def test_grid_is_oldest_to_newest(tmp_path):
    body = page(tmp_path)
    assert re.findall(r"<th>(Q\d)</th>", body) == ["Q1", "Q2", "Q3", "Q4"]
    assert cells(body, "Assets:Checking") == [
        (
            "ps-complete ps-unofficial",
            "2023-Q1: complete\nunofficial: no statement covers all of it",
        ),
        ("ps-complete", "2023-Q2: complete"),
        ("ps-missing", "2023-Q3: missing\nmissing USD balance on or after 2023-10-01"),
        ("ps-missing", "2023-Q4: missing\nmissing USD balance on or after 2024-01-01"),
    ]
    old = [classes for classes, _ in cells(body, "Assets:Old")]
    assert old == ["ps-not-open", "ps-not-open", "ps-complete", "ps-not-open"]
    assert "Assets:Untracked</a>" not in body


def test_accounts_have_favas_indicator(tmp_path):
    [cell] = re.findall(r">Assets:Checking</a>(.*?)</td>", page(tmp_path), re.DOTALL)
    assert 'class="status-indicator status-green"' in cell
    later = '2023-12-01 * "Later"\n  Assets:Checking  -1 USD\n  Expenses:Unknown\n'
    body = page(tmp_path, ledger=LEDGER + later)
    [cell] = re.findall(r">Assets:Checking</a>(.*?)</td>", body, re.DOTALL)
    assert 'class="status-indicator status-yellow"' in cell


def test_periods_link_to_the_accounts_transactions(tmp_path):
    assert "/test/account/Assets:Checking/?time=2023-Q2" in html.unescape(page(tmp_path))


def test_the_time_filter_only_picks_periods(tmp_path):
    body = page(tmp_path, query="?time=2023-Q2&account=Assets:Old")
    # Its closing balance is asserted after the filter's end.
    assert cells(body, "Assets:Checking") == [("ps-complete", "2023-Q2: complete")]
    assert "Assets:Old</a>" not in body  # not open then


def test_uncategorized_accounts_setting(tmp_path):
    body = page(
        tmp_path,
        "\"{'uncategorized_accounts': ['Expenses:Unknown']}\"",
    )
    assert ("ps-review", "2023-Q2: review\n1 uncategorized transaction") in cells(
        body, "Assets:Checking"
    )


def test_without_tracked_accounts(tmp_path):
    body = page(tmp_path, ledger=LEDGER.replace("fava-uptodate-indication", "note"))
    assert "No tracked accounts" in body
    assert "<table" not in body


def test_invalid_config_is_reported(tmp_path):
    assert "config must be a dict with keys" in page(tmp_path, "\"{'unknown': 1}\"")


def test_unreadable_document_periods_are_shown(tmp_path):
    document = '2023-04-01 document Assets:Checking "statement.pdf"\n  period: "Q1"\n'
    assert "document Assets:Checking: not a period" in page(tmp_path, ledger=LEDGER + document)


def test_config():
    assert uncategorized_accounts(None) is None
    assert uncategorized_accounts({}) is None
    assert uncategorized_accounts({"uncategorized_accounts": ["Expenses:A"]}) == ["Expenses:A"]
    for invalid in ("Expenses:A", {"uncategorized_accounts": "Expenses:A"}):
        with pytest.raises(ValueError):
            uncategorized_accounts(invalid)
