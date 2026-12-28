import datetime
import html
import re

import pytest
from fava.application import create_app

from beancount_sg.ext.period_status import Config, parse_config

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
  source: "plaid"
2023-05-01 * "Mystery"
  Assets:Checking  -10 USD
  Expenses:Unknown
2023-07-01 balance Assets:Checking  90 USD
"""


NO_DOCUMENTS = "\"{'documents_since': '2100-01-01'}\""


def page(tmp_path, config=NO_DOCUMENTS, query="?time=2023", ledger=LEDGER):
    path = tmp_path / "main.beancount"
    path.write_text(f"{EXTENSION} {config}\n{ledger}")
    client = create_app([path], load=True).test_client()
    return client.get(f"/test/extension/PeriodStatus/{query}").get_data(as_text=True)


def cells(body, account):
    """The classes and tooltip of each of an account's periods."""
    [row] = re.findall(rf"<tr>(?:(?!</tr>).)*>{re.escape(account)}</a>.*?</tr>", body, re.DOTALL)
    found = re.findall(r'class="ps-cell ([^"]*)".*?title="([^"]*)"', row, re.DOTALL)
    return [(classes, html.unescape(tooltip)) for classes, tooltip in found]


def test_grid_is_newest_first(tmp_path):
    body = page(tmp_path)
    assert re.findall(r"<th>(Q\d)</th>", body) == ["Q4", "Q3", "Q2", "Q1"]
    assert cells(body, "Assets:Checking") == [
        ("ps-missing", "2023-Q4: missing\nmissing USD balance on or after 2024-01-01"),
        ("ps-missing", "2023-Q3: missing\nmissing USD balance on or after 2023-10-01"),
        ("ps-complete", "2023-Q2: complete"),
        (
            "ps-complete ps-unofficial",
            "2023-Q1: complete\nunofficial: no statement covers all of it",
        ),
    ]
    old = [classes for classes, _ in cells(body, "Assets:Old")]
    assert old == ["ps-not-open", "ps-complete", "ps-not-open", "ps-not-open"]
    assert "Assets:Untracked</a>" not in body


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
        "\"{'documents_since': '2100-01-01', 'uncategorized_accounts': ['Expenses:Unknown']}\"",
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


def test_documents_are_required_by_default(tmp_path):
    assert (
        "ps-missing",
        "2023-Q2: missing\nmissing document for 2023-04-01 to 2023-06-30",
    ) in cells(page(tmp_path, config=""), "Assets:Checking")


def test_config():
    assert parse_config(None) == Config()
    assert parse_config({}) == Config()
    assert parse_config(
        {"uncategorized_accounts": ["Expenses:A"], "documents_since": "2024-01-01"}
    ) == Config(["Expenses:A"], datetime.date(2024, 1, 1))
    for invalid in (
        "Expenses:A",
        {"uncategorized_accounts": "Expenses:A"},
        {"documents_since": "2024"},
        {"documents_since": 2024},
    ):
        with pytest.raises(ValueError):
            parse_config(invalid)
