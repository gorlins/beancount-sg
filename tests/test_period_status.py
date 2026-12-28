import datetime

import pytest
from beancount import loader

from beancount_sg.period_status import (
    Days,
    Quarter,
    Status,
    account_periods,
    gaps,
    is_uncategorized,
    merged,
    row_accounts,
)
from beancount_sg.period_status.cli import main

TODAY = datetime.date(2024, 10, 15)

HEADER = """
2024-01-01 open Equity:Opening
2024-01-01 open Expenses:Food
2024-01-01 open Expenses:Uncategorized
2024-01-01 open Expenses:Unknown
2024-01-01 open Assets:Untracked
"""
CHECKING = """
2024-01-01 open Assets:Checking
  fava-uptodate-indication: TRUE

2024-01-10 * "Opening"
  Assets:Checking  100 USD
  Equity:Opening
"""


def day(text):
    return datetime.date.fromisoformat(text)


def periods(ledger, today=TODAY, **kwargs):
    """Each account's quarters, by name (as in Fava's time filter)."""
    entries, _, _ = loader.load_string(HEADER + ledger)
    return {
        account.account: {str(status.quarter): status for status in account.quarters}
        for account in account_periods(entries, today, **kwargs)
    }


def checking(ledger, **kwargs):
    return periods(CHECKING + ledger, **kwargs)["Assets:Checking"]


def document(tmp_path, start, last, *meta, account="Assets:Checking", keys="period-{}"):
    """A document directive covering the days from ``start`` to ``last``."""
    path = tmp_path / "statement.txt"
    path.touch()
    lines = [
        f'{last} document {account} "{path}"',
        f"{keys.format('start')}: {start}",
        f"{keys.format('end')}: {last}",
        *meta,
    ]
    return "\n  ".join(lines) + "\n"


def test_quarters():
    assert Quarter.of(day("2024-03-31")) == Quarter(2024, 1)
    assert Quarter.of(day("2024-04-01")) == Quarter(2024, 2)
    fourth = Quarter(2024, 4)
    assert (fourth.start, fourth.end) == (day("2024-10-01"), day("2025-01-01"))
    assert str(fourth.next) == "2025-Q1"


def test_gaps():
    def days(start, end):
        return Days(datetime.date(2024, 1, start), datetime.date(2024, 1, end))

    assert gaps(days(5, 20), []) == [days(5, 20)]
    assert gaps(days(5, 20), [days(1, 31)]) == []
    # Overlapping and nested ranges, in any order.
    assert gaps(days(5, 20), [days(12, 15), days(1, 8), days(6, 10), days(7, 8)]) == [
        days(10, 12),
        days(15, 20),
    ]


def test_merged():
    def days(start, end):
        return Days(datetime.date(2024, 1, start), datetime.date(2024, 1, end))

    assert merged([days(10, 12), days(1, 4), days(2, 3), days(4, 6)]) == [days(1, 6), days(10, 12)]


def rows(*opens):
    """The row of each account, opened with metadata such as ``tracked``."""
    keys = {"tracked": "fava-uptodate-indication", "row": "period-status"}
    text = ""
    for line in opens:
        account, *meta = line.split()
        text += f"2024-01-01 open {account}\n"
        for item in sorted(meta):  # the currency first
            key, value = item.split("=")
            if key == "currency":
                text = f"{text[:-1]} {value}\n"
            else:
                text += f"  {keys[key]}: {value}\n"
    entries, errors, _ = loader.load_string(text)
    assert not errors
    return row_accounts(entries)


def test_subaccounts_belong_to_the_tracked_accounts_row():
    assert rows(
        "Assets:Brokerage tracked=TRUE",
        "Assets:Brokerage:VTI tracked=TRUE",  # as uptodate_subaccounts adds
        "Assets:Brokerage:Cash:Sweep",
        "Assets:BrokerageOther",
        "Assets:House",
    ) == dict.fromkeys(
        ["Assets:Brokerage", "Assets:Brokerage:VTI", "Assets:Brokerage:Cash:Sweep"],
        "Assets:Brokerage",
    )


def test_subaccounts_can_opt_out():
    assert rows(
        "Assets:Plan tracked=TRUE",
        "Assets:Plan:Unvested tracked=FALSE",
        "Assets:Plan:Unvested:VTI",
        "Assets:Plan:Unvested:Bonds tracked=TRUE",
    ) == {
        "Assets:Plan": "Assets:Plan",
        "Assets:Plan:Unvested:Bonds": "Assets:Plan:Unvested:Bonds",
    }


def test_currency_subaccounts_belong_to_their_parents_row():
    assert rows(
        "Assets:Wise:EUR tracked=TRUE currency=EUR",
        "Assets:Wise:USD tracked=TRUE currency=USD",
        "Assets:Wise:Jar tracked=TRUE currency=USD",
        "Assets:Wise:GBP currency=GBP",
        "Assets:CHF tracked=TRUE currency=CHF",  # not under Assets itself
    ) == {
        "Assets:Wise:EUR": "Assets:Wise",
        "Assets:Wise:USD": "Assets:Wise",
        "Assets:Wise:Jar": "Assets:Wise:Jar",
        "Assets:CHF": "Assets:CHF",
    }


def test_period_status_metadata_overrides_the_rows():
    assert rows(
        "Assets:Bank tracked=TRUE row=FALSE",
        "Assets:Bank:Checking tracked=TRUE",
        "Assets:Bank:Savings tracked=TRUE",
        "Assets:Bank:Savings:Bonds row=TRUE",
        "Assets:Bank:EUR tracked=TRUE currency=EUR",
        "Assets:Cash tracked=TRUE row=FALSE",
        "Assets:Untracked row=TRUE",
    ) == {
        name: name
        for name in [
            "Assets:Bank:Checking",
            "Assets:Bank:EUR",
            "Assets:Bank:Savings",
            "Assets:Bank:Savings:Bonds",
            "Assets:Untracked",
        ]
    }


BROKERAGE = """
2024-01-01 open Assets:Broker
  fava-uptodate-indication: TRUE
2024-01-01 open Assets:Broker:VTI VTI
2024-01-01 open Assets:Broker:Cash USD
2024-01-10 * "Opening"
  Assets:Broker:VTI  3 VTI
  Assets:Broker:Cash  50 USD
  Equity:Opening  -3 VTI
  Equity:Opening  -50 USD
"""


def test_a_row_needs_each_subaccounts_balances():
    found = periods(
        BROKERAGE
        + """
2024-04-01 balance Assets:Broker:VTI  3 VTI
2024-07-01 balance Assets:Broker:VTI  2 VTI
2024-07-01 balance Assets:Broker:Cash  50 USD
2024-10-01 balance Assets:Broker:VTI  3 VTI
2024-10-01 balance Assets:Broker  50 USD
"""
    )
    assert list(found) == ["Assets:Broker"]
    first, second, third = found["Assets:Broker"].values()
    assert first.missing == ("USD in Cash balance on or after 2024-04-01",)
    assert second.failing == ("balance of VTI on 2024-07-01 fails by 1 VTI",)
    assert second.missing == ()
    assert third.status is Status.COMPLETE  # the parent's balance checks the cash


def test_a_subaccount_closed_at_zero_needs_no_balance():
    found = periods(
        BROKERAGE
        + """
2024-04-01 balance Assets:Broker:Cash  50 USD
2024-04-15 * "Transfer out"
  Assets:Broker:VTI  -3 VTI
  Equity:Opening
2024-04-16 close Assets:Broker:VTI
"""
    )["Assets:Broker"]
    assert found["2024-Q1"].status is Status.COMPLETE
    assert found["2024-Q2"].missing == ("USD in Cash balance on or after 2024-07-01",)


def test_a_transfer_within_a_row_is_one_transaction_to_review():
    found = periods(
        BROKERAGE
        + """
2024-02-01 ! "Sweep"
  Assets:Broker  10 USD
  Assets:Broker:Cash  -10 USD
2024-04-01 balance Assets:Broker  50 USD
2024-04-01 balance Assets:Broker:VTI  3 VTI
"""
    )["Assets:Broker"]
    assert found["2024-Q1"].status is Status.REVIEW
    assert found["2024-Q1"].review == ("1 transaction flagged !",)


def test_a_subaccounts_documents_cover_only_itself(tmp_path):
    found = periods(
        BROKERAGE
        + document(tmp_path, "2024-01-01", "2024-03-31", account="Assets:Broker:Cash")
        + document(tmp_path, "2024-01-01", "2024-01-31", account="Assets:Broker:VTI")
    )["Assets:Broker"]
    assert found["2024-Q1"].missing[0] == "data for 2024-02-01 to 2024-03-31"


def test_an_untracked_parents_balance_checks_its_currency_subaccounts():
    found = periods("""
2024-01-01 open Assets:Wise
2024-01-01 open Assets:Wise:EUR EUR
  fava-uptodate-indication: TRUE
2024-01-10 * "Opening"
  Assets:Wise:EUR  5 EUR
  Equity:Opening
2024-04-01 balance Assets:Wise  5 EUR
""")
    assert found["Assets:Wise"]["2024-Q1"].status is Status.COMPLETE


def test_only_tracked_accounts_and_ended_quarters():
    found = periods(CHECKING)
    assert list(found) == ["Assets:Checking"]
    assert list(found["Assets:Checking"]) == ["2024-Q1", "2024-Q2", "2024-Q3"]
    # A quarter ends once its last day is over.
    assert list(checking("", today=day("2024-09-30"))) == ["2024-Q1", "2024-Q2"]
    assert list(checking("", today=day("2024-10-01"))) == ["2024-Q1", "2024-Q2", "2024-Q3"]


def test_no_quarters_yet():
    assert periods(CHECKING, today=day("2024-02-01")) == {}


@pytest.mark.parametrize(
    "date, status",
    [
        ("2024-03-31", Status.INCOMPLETE),  # doesn't check March 31's transactions
        ("2024-04-01", Status.COMPLETE),
        ("2024-04-18", Status.COMPLETE),
        ("2024-06-30", Status.COMPLETE),
        ("2024-07-01", Status.INCOMPLETE),  # the next quarter's closing balance
    ],
)
def test_the_closing_balance_is_checked_by_the_end_of_the_next_quarter(date, status):
    quarter = checking(f"{date} balance Assets:Checking  100 USD")["2024-Q1"]
    assert quarter.status is status
    missing = ("USD balance on or after 2024-04-01",) if status is Status.INCOMPLETE else ()
    assert quarter.missing == missing


def test_failing_balances():
    found = checking("""
2024-02-01 balance Assets:Checking  90 USD
2024-04-01 balance Assets:Checking  100 USD
2024-08-01 balance Assets:Checking  70 USD
""")
    # One within the quarter counts, though a later one passes.
    assert found["2024-Q1"].status is Status.INCOMPLETE
    assert found["2024-Q1"].failing == ("balance on 2024-02-01 fails by 10 USD",)
    # The only check of Q2's closing balance fails, in Q3.
    assert found["2024-Q2"].failing == ("balance on 2024-08-01 fails by 30 USD",)
    assert found["2024-Q2"].missing == ()
    assert found["2024-Q3"].failing == ("balance on 2024-08-01 fails by 30 USD",)
    assert found["2024-Q3"].missing == ("USD balance on or after 2024-10-01",)


def test_a_later_passing_balance_confirms_the_quarter():
    found = checking("""
2024-04-05 balance Assets:Checking  90 USD
2024-05-05 balance Assets:Checking  100 USD
""")
    assert found["2024-Q1"].status is Status.COMPLETE
    assert found["2024-Q2"].status is Status.INCOMPLETE


def test_every_currency_held_needs_a_balance():
    found = checking("""
2024-01-11 * "Euros"
  Assets:Checking  50 EUR
  Equity:Opening

2024-04-01 balance Assets:Checking  100 USD
2024-05-01 * "No more euros"
  Assets:Checking  -50 EUR
  Equity:Opening
2024-07-01 balance Assets:Checking  100 USD
""")
    assert found["2024-Q1"].missing == ("EUR balance on or after 2024-04-01",)
    assert found["2024-Q2"].status is Status.COMPLETE


def test_an_empty_account_needs_any_balance():
    ledger = "2024-01-01 open Assets:Empty\n  fava-uptodate-indication: TRUE\n"
    found = periods(ledger + "2024-04-01 balance Assets:Empty  0 USD")["Assets:Empty"]
    assert found["2024-Q1"].status is Status.COMPLETE
    assert found["2024-Q2"].missing == ("balance on or after 2024-07-01",)


def test_review():
    found = checking("""
2024-02-01 * "Uncategorized"
  Assets:Checking  -10 USD
  Expenses:Uncategorized
2024-02-02 ! "Flagged"
  Assets:Checking  -10 USD
  Expenses:Food
2024-02-03 * "Flagged posting"
  ! Assets:Checking  -10 USD
  Expenses:Food
2024-04-01 balance Assets:Checking  70 USD
2024-05-03 * "Another account's flag"
  Assets:Checking  -10 USD
  ! Expenses:Food
2024-07-01 balance Assets:Checking  60 USD
""")
    assert found["2024-Q1"].status is Status.REVIEW
    assert found["2024-Q1"].review == ("1 uncategorized transaction", "2 transactions flagged !")
    assert found["2024-Q2"].status is Status.COMPLETE


def test_missing_outranks_review():
    quarter = checking("""
2024-02-02 ! "Flagged"
  Assets:Checking  -10 USD
  Expenses:Food
""")["2024-Q1"]
    assert quarter.status is Status.INCOMPLETE
    assert quarter.reasons == [
        "missing USD balance on or after 2024-04-01",
        "1 transaction flagged !",
    ]


def test_configured_uncategorized_accounts():
    ledger = """
2024-02-01 * "Unknown"
  Assets:Checking  -10 USD
  Expenses:Unknown
2024-04-01 balance Assets:Checking  90 USD
"""
    assert checking(ledger)["2024-Q1"].status is Status.COMPLETE
    configured = checking(ledger, uncategorized_accounts=["Expenses:Unknown"])
    assert configured["2024-Q1"].status is Status.REVIEW


def test_is_uncategorized():
    assert is_uncategorized("Expenses:Uncategorized:Bank", None)
    assert not is_uncategorized("Expenses:UncategorizedStuff", None)
    assert is_uncategorized("Expenses:Unknown:Bank", ["Expenses:Unknown"])
    assert not is_uncategorized("Expenses:Unknowns", ["Expenses:Unknown"])
    assert not is_uncategorized("Expenses:Uncategorized", [])


def test_not_open_before_the_open_and_after_the_close():
    found = periods(
        CHECKING
        + """
2024-04-10 open Assets:Short
  fava-uptodate-indication: TRUE
2024-04-10 * "In"
  Assets:Short  10 USD
  Equity:Opening
2024-05-10 * "Out"
  Assets:Short  -10 USD
  Equity:Opening
2024-05-11 close Assets:Short
"""
    )["Assets:Short"]
    assert found["2024-Q1"].status is Status.NOT_OPEN
    assert found["2024-Q2"].status is Status.COMPLETE  # closed at zero
    assert found["2024-Q2"].days == Days(day("2024-04-10"), day("2024-05-11"))
    assert found["2024-Q3"].status is Status.NOT_OPEN


def test_closing_at_zero_confirms_the_quarter_before():
    found = checking("""
2024-04-05 * "Out"
  Assets:Checking  -100 USD
  Equity:Opening
2024-04-05 close Assets:Checking
""")
    assert [status.status for status in found.values()] == [
        Status.COMPLETE,
        Status.COMPLETE,
        Status.NOT_OPEN,
    ]


def test_closing_with_a_balance_left():
    assert checking("2024-02-05 close Assets:Checking")["2024-Q1"].missing == (
        "USD balance on or after 2024-01-11",
    )
    closed = checking("""
2024-01-20 balance Assets:Checking  100 USD
2024-02-05 close Assets:Checking
""")
    assert closed["2024-Q1"].status is Status.COMPLETE


BALANCES = """
2024-04-01 balance Assets:Checking  100 USD
2024-07-01 balance Assets:Checking  100 USD
2024-10-01 balance Assets:Checking  100 USD
"""


@pytest.mark.parametrize("keys", ["period-{}", "period_{}"])
def test_gaps_between_documents_are_missing_data(tmp_path, keys):
    found = checking(
        BALANCES
        # The first document starts mid-quarter: earlier days are left to the balance.
        + document(tmp_path, "2024-02-15", "2024-04-14", keys=keys)
        + document(tmp_path, "2024-05-15", "2024-06-30", keys=keys)
    )
    assert found["2024-Q1"].status is Status.COMPLETE
    assert found["2024-Q2"].missing == ("data for 2024-04-15 to 2024-05-14",)
    assert found["2024-Q3"].missing == ("data for 2024-07-01 to 2024-09-30",)
    assert not any(status.unofficial for status in found.values())


def test_a_parents_documents_cover_its_subaccounts(tmp_path):
    ledger = """
2024-01-01 open Assets:Brokerage
2024-01-01 open Assets:Brokerage:VTI
  fava-uptodate-indication: TRUE
"""
    found = periods(
        ledger + document(tmp_path, "2024-01-01", "2024-02-28", account="Assets:Brokerage")
    )
    assert "data for 2024-02-29 to 2024-03-31" in found["Assets:Brokerage:VTI"]["2024-Q1"].missing


def test_documents_without_a_period_are_ignored(tmp_path):
    (tmp_path / "a.pdf").touch()
    found = checking(BALANCES + f'2024-01-31 document Assets:Checking "{tmp_path / "a.pdf"}"')
    assert {status.status for status in found.values()} == {Status.COMPLETE}


def test_feed_documents_are_unofficial(tmp_path):
    feed = 'source: "plaid"'
    found = checking(
        BALANCES
        + document(tmp_path, "2024-01-01", "2024-09-30", feed)
        + document(tmp_path, "2024-01-01", "2024-03-31", 'source: "statement"')
        + document(tmp_path, "2024-04-01", "2024-04-30")
    )
    assert {status.status for status in found.values()} == {Status.COMPLETE}
    # Q2 has a statement for only part of it.
    assert [status.unofficial for status in found.values()] == [False, True, True]


def test_feed_balances_are_unofficial():
    found = checking("""
2024-04-01 balance Assets:Checking  100 USD
  plaid_as_of: "2024-04-01T00:00:00Z"
2024-07-01 balance Assets:Checking  100 USD
  source: "plaid"
2024-07-02 balance Assets:Checking  100 USD
2024-10-01 balance Assets:Checking  100 USD
  plaid_as_of: "2024-10-01T00:00:00Z"
  source: "statement"
""")
    # Q2 has another balance too, and Q3's says it's from a statement.
    assert [status.unofficial for status in found.values()] == [True, False, False]


@pytest.fixture
def ledger(tmp_path):
    path = tmp_path / "main.beancount"
    path.write_text(
        HEADER
        + CHECKING
        + """
2024-04-01 balance Assets:Checking  100 USD
  source: "plaid"
2024-10-01 balance Assets:Checking  100 USD
"""
    )
    return path


def test_the_command_lists_what_to_download(ledger, capsys):
    assert main([str(ledger), "--date", "2024-10-15"]) == 0
    assert capsys.readouterr().out == (
        "Missing data or balances:\n"
        "  Assets:Checking\n"
        "    2024-Q2  USD balance on or after 2024-07-01\n"
        "Unofficial, without a statement:\n"
        "  Assets:Checking\n"
        "    2024-Q1  statement for 2024-01-01 to 2024-03-31\n"
    )


def test_the_command_since_a_date(ledger, capsys):
    main([str(ledger), "--date", "2024-10-15", "--since", "2024-06-30"])
    assert "2024-Q2" in capsys.readouterr().out
    main([str(ledger), "--date", "2024-10-15", "--since", "2024-07-01"])
    assert capsys.readouterr().out == "Nothing to download.\n"


def test_the_command_without_tracked_accounts(tmp_path, capsys):
    path = tmp_path / "main.beancount"
    path.write_text(HEADER)
    assert main([str(path)]) == 0
    assert "No tracked accounts" in capsys.readouterr().out


def test_the_command_needs_a_ledger(tmp_path):
    with pytest.raises(SystemExit):
        main([str(tmp_path / "missing.beancount")])
