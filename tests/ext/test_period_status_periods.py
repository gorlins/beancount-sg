import datetime
from types import SimpleNamespace

import pytest
from beancount import loader
from beancount.core.data import Document
from beancount.parser.options import OPTIONS_DEFAULTS
from fava.core.fava_options import FavaOptions
from fava.util.date import DateRange

from beancount_sg.ext.period_status import period_parser
from beancount_sg.ext.period_status.periods import (
    Status,
    account_periods,
    covered_days,
    document_errors,
    document_period,
    format_days,
    gaps,
    is_uncategorized,
    row_accounts,
)

PARSE = period_parser(SimpleNamespace(options=OPTIONS_DEFAULTS, fava_options=FavaOptions()))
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


def periods(ledger, today=TODAY, covered=True, **kwargs):
    """Each account's periods, by name (as in Fava's time filter).

    With ``covered``, each tracked account has documents for every period.
    """
    entries, _, _ = loader.load_string(HEADER + ledger)
    if covered:
        entries += [
            Document({"period": "2024"}, today, account, "/statement.pdf", None, None)
            for account in set(row_accounts(entries).values())
        ]
    return {
        account.account: {format_days(status.period): status for status in account.periods}
        for account in account_periods(entries, today, PARSE, **kwargs)
    }


def checking(ledger, **kwargs):
    return periods(CHECKING + ledger, **kwargs)["Assets:Checking"]


def document(period, *meta, account="Assets:Checking", name="/statement.pdf"):
    """A document directive covering the period.

    Its file doesn't exist: only the directive is read. That's a load error, which
    `periods` ignores.
    """
    lines = [f'2024-04-01 document {account} "{name}"', *meta]
    if period:
        lines.insert(1, f'period: "{period}"')
    return "\n  ".join(lines) + "\n"


@pytest.mark.parametrize("text", ["2024-Q1", "2024-01-18 - 2024-02-17", "2024-01-05"])
def test_days_are_written_as_in_favas_time_filter(text):
    assert format_days(PARSE(text)) == text


def test_gaps():
    def days(start, end):
        return DateRange(datetime.date(2024, 1, start), datetime.date(2024, 1, end))

    assert gaps(days(5, 20), []) == [days(5, 20)]
    assert gaps(days(5, 20), [days(1, 31)]) == []
    # Overlapping and nested ranges, in any order.
    assert gaps(days(5, 20), [days(12, 15), days(1, 8), days(6, 10), days(7, 8)]) == [
        days(10, 12),
        days(15, 20),
    ]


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
    assert first.reasons == ["balance confirmed on 2024-07-01"]  # the cash's
    assert second.failing == ("balance of VTI on 2024-07-01 fails by 1 VTI",)
    assert second.missing == ()
    assert third.failing == second.failing  # it starts with that balance
    assert third.missing == ()  # the parent's balance checks the cash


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


def test_a_document_on_any_of_a_rows_accounts_covers_it():
    found = periods(BROKERAGE + document("2024-Q1", account="Assets:Broker:Cash"), covered=False)[
        "Assets:Broker"
    ]
    assert not any("document" in item for item in found["2024-Q1"].missing)
    assert "document for 2024-Q2" in found["2024-Q2"].missing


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


def test_only_tracked_accounts_and_ended_periods():
    found = periods(CHECKING)
    assert list(found) == ["Assets:Checking"]
    assert list(found["Assets:Checking"]) == ["2024-Q1", "2024-Q2", "2024-Q3"]
    # A period ends once its last day is over.
    assert list(checking("", today=day("2024-09-30"))) == ["2024-Q1", "2024-Q2"]
    assert list(checking("", today=day("2024-10-01"))) == ["2024-Q1", "2024-Q2", "2024-Q3"]


def test_no_periods_yet():
    assert periods(CHECKING, today=day("2024-02-01")) == {}


@pytest.mark.parametrize(
    "date, status",
    [
        ("2024-03-31", Status.MISSING),  # doesn't check March 31's transactions
        ("2024-04-01", Status.COMPLETE),
        ("2024-04-18", Status.COMPLETE),
        ("2024-06-30", Status.COMPLETE),
        ("2024-10-10", Status.COMPLETE),  # however much later
    ],
)
def test_the_closing_balance_is_checked_after_the_period(date, status):
    period = checking(f"{date} balance Assets:Checking  100 USD")["2024-Q1"]
    assert period.status is status
    missing = ("USD balance on or after 2024-04-01",) if status is Status.MISSING else ()
    assert period.missing == missing


def test_failing_balances():
    found = checking("""
2024-02-01 balance Assets:Checking  90 USD
2024-04-01 balance Assets:Checking  100 USD
2024-08-01 balance Assets:Checking  70 USD
""")
    # One within the period counts, though a later one passes.
    assert found["2024-Q1"].status is Status.FAILING
    assert found["2024-Q1"].failing == ("balance on 2024-02-01 fails by 10 USD",)
    # The only check of Q2's closing balance fails, in Q3.
    assert found["2024-Q2"].failing == ("balance on 2024-08-01 fails by 30 USD",)
    assert found["2024-Q2"].missing == ()
    assert found["2024-Q3"].failing == ("balance on 2024-08-01 fails by 30 USD",)
    assert found["2024-Q3"].missing == ("USD balance on or after 2024-10-01",)


def test_the_next_balance_after_the_period_must_pass():
    found = checking("""
2024-04-05 balance Assets:Checking  90 USD
2024-05-05 balance Assets:Checking  100 USD
2024-07-01 balance Assets:Checking  100 USD
2024-10-01 balance Assets:Checking  100 USD
""")
    assert found["2024-Q1"].failing == ("balance on 2024-04-05 fails by 10 USD",)
    assert found["2024-Q2"].failing == ("balance on 2024-04-05 fails by 10 USD",)
    assert found["2024-Q3"].status is Status.COMPLETE


@pytest.mark.parametrize("date", ["2024-02-01", "2024-04-01"])
def test_the_last_balance_before_the_period_must_pass(date):
    found = checking(f"""
{date} balance Assets:Checking  90 USD
2024-07-01 balance Assets:Checking  100 USD
2024-10-01 balance Assets:Checking  100 USD
""")
    assert found["2024-Q2"].failing == (f"balance on {date} fails by 10 USD",)
    assert found["2024-Q3"].status is Status.COMPLETE


def test_a_failing_balance_of_something_sold_since_is_forgotten():
    found = checking("""
2024-01-11 * "Euros"
  Assets:Checking  50 EUR
  Equity:Opening
2024-02-01 balance Assets:Checking  40 EUR
2024-05-01 * "No more euros"
  Assets:Checking  -50 EUR
  Equity:Opening
2024-07-01 balance Assets:Checking  100 USD
2024-10-01 balance Assets:Checking  100 USD
""")
    assert found["2024-Q2"].status is Status.FAILING  # held at its start
    assert found["2024-Q3"].status is Status.COMPLETE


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
    period = checking("""
2024-02-02 ! "Flagged"
  Assets:Checking  -10 USD
  Expenses:Food
""")["2024-Q1"]
    assert period.status is Status.MISSING
    assert period.reasons == [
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
    assert found["2024-Q3"].status is Status.NOT_OPEN


def test_closing_at_zero_confirms_the_period_before():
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


def test_closing_an_account_the_day_it_was_opened():
    found = checking("2024-01-01 close Assets:Checking", covered=False)
    assert "document for 2024-01-01" in found["2024-Q1"].missing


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


def test_every_period_needs_documents():
    # An account with none is missing them all.
    found = checking(BALANCES, covered=False)
    assert [status.missing for status in found.values()] == [
        ("document for 2024-Q1",),
        ("document for 2024-Q2",),
        ("document for 2024-Q3",),
    ]
    # Documents for other periods don't cover one without any.
    found = checking(BALANCES + document("2024-Q1") + document("2024-Q3"), covered=False)
    assert [status.status for status in found.values()] == [
        Status.COMPLETE,
        Status.MISSING,
        Status.COMPLETE,
    ]


def test_every_day_needs_a_document():
    found = checking(
        BALANCES + document("2024-02-15 - 2024-04-14") + document("2024-05-15 - 2024-09-30"),
        covered=False,
    )
    assert found["2024-Q1"].missing == ("document for 2024-01-01 - 2024-02-14",)
    assert found["2024-Q2"].missing == ("document for 2024-04-15 - 2024-05-14",)
    assert found["2024-Q3"].status is Status.COMPLETE
    assert not any(status.unofficial for status in found.values())


def test_documents_are_only_required_while_the_account_is_open():
    found = periods(
        """
2024-02-10 open Assets:Short
  fava-uptodate-indication: TRUE
2024-04-20 close Assets:Short
""",
        covered=False,
    )["Assets:Short"]
    assert [status.missing for status in found.values()] == [
        ("document for 2024-02-10 - 2024-03-31",),
        ("document for 2024-04-01 - 2024-04-19",),
        (),
    ]


def test_a_parents_documents_cover_its_subaccounts():
    ledger = """
2024-01-01 open Assets:Brokerage
2024-01-01 open Assets:Brokerage:VTI
  fava-uptodate-indication: TRUE
"""
    found = periods(
        ledger + document("2024-01-01 - 2024-02-28", account="Assets:Brokerage"),
        covered=False,
    )
    assert (
        "document for 2024-02-29 - 2024-03-31" in found["Assets:Brokerage:VTI"]["2024-Q1"].missing
    )


def test_documents_without_a_period_are_ignored():
    found = checking(BALANCES + '2024-01-31 document Assets:Checking "/statement.pdf"')
    assert {status.status for status in found.values()} == {Status.COMPLETE}


def test_feed_documents_are_unofficial():
    feed = 'source: "feed"'
    found = checking(
        BALANCES
        + document("2024-01-01 - 2024-09-30", feed)
        + document("2024-01-01 - 2024-03-31", 'source: "statement"')
        + document("2024-04-01 - 2024-04-30"),
        covered=False,
    )
    assert {status.status for status in found.values()} == {Status.COMPLETE}
    # Q2 has a statement for only part of it.
    assert [status.unofficial for status in found.values()] == [False, True, True]


def test_feed_balances_are_unofficial():
    found = checking(
        """
2024-04-01 balance Assets:Checking  100 USD
  source: "feed"
2024-07-01 balance Assets:Checking  100 USD
  source: "feed"
2024-07-02 balance Assets:Checking  100 USD
2024-10-01 balance Assets:Checking  100 USD
  source: "statement"
""",
        covered=False,
    )
    # Only the next balance counts, and Q3's says it's from a statement.
    assert [status.unofficial for status in found.values()] == [True, True, False]


@pytest.mark.parametrize(
    "name, period",
    [
        ("2024-Q1.statement.pdf", "2024-Q1"),
        ("2024-Q1_statement.pdf", "2024-Q1"),
        ("2024-H1.transactions.ofx", "2024-H1"),
        ("2024-03.statement.pdf", "2024-03"),
        ("2024-03-statement.pdf", "2024-03"),
        ("2024-01-18 - 2024-02-17.pdf", "2024-01-18 - 2024-02-17"),
        ("2024-03-31.statement.pdf", None),  # the document's date
        ("2024.statement.pdf", "2024"),
        ("2024-statement.pdf", "2024"),
        ("2023.statement.pdf", "2023"),  # the year before the document's date
        ("2022.statement.pdf", None),
        ("1099.form.pdf", None),
        ("2024-01 - 2024-12.statement.pdf", "2024-01 - 2024-12"),
        ("2024-Q1 - 2024-Q4.pdf", "2024-Q1 - 2024-Q4"),
        ("2023-H2 - 2024-H1.pdf", "2023-H2 - 2024-H1"),
        ("2023 - 2024.pdf", "2023 - 2024"),
        ("2024-01 - 2024-13.pdf", None),
        ("2024-W05.pdf", None),
        ("2024-13.pdf", None),
        ("2024-Q1a.pdf", None),
        ("2024-H3.pdf", None),
        ("statement 2024-Q1.pdf", None),
    ],
)
def test_a_period_in_a_file_name(name, period):
    path = f"/2023-Q4/{name}"
    assert document_period(Document({}, TODAY, "Assets:A", path, None, None)) == period
    # Metadata overrides it.
    meta = {"period": "2024-Q2"}
    assert document_period(Document(meta, TODAY, "Assets:A", path, None, None)) == "2024-Q2"


def test_file_names_and_metadata_cover_periods():
    found = checking(
        BALANCES + document(None, name="/2024-Q1.statement.pdf") + document("2024-04 - 2024-05"),
        covered=False,
    )
    assert found["2024-Q1"].status is Status.COMPLETE
    assert found["2024-Q2"].status is Status.MISSING
    assert found["2024-Q2"].missing == ("document for 2024-06-01 - 2024-06-30",)


@pytest.mark.parametrize(
    "text, quarters",
    [
        ("2024-H1", "2024-Q1 - 2024-Q2"),
        ("2024-H2", "2024-Q3 - 2024-Q4"),
        ("2023-H2 - 2024-H1", "2023-Q3 - 2024-Q2"),
        ("2024-H1 - 2024-08", "2024-Q1 - 2024-08"),
        ("2024-02 - 2024-H1", "2024-02 - 2024-Q2"),
    ],
)
def test_half_years_are_two_quarters(text, quarters):
    [entry] = loader.load_string(document(text))[0]
    assert covered_days(entry, PARSE) == PARSE(quarters)


def test_a_half_years_file_covers_both_quarters():
    found = checking(BALANCES + document(None, name="/2024-H1.transactions.ofx"), covered=False)
    assert [status.status for status in found.values()] == [
        Status.COMPLETE,
        Status.COMPLETE,
        Status.MISSING,
    ]


@pytest.mark.parametrize("name", ["2024.statement.pdf", "2024-01 - 2024-12.statement.pdf"])
def test_a_years_file_covers_all_its_quarters(name):
    found = checking(BALANCES + document(None, name=f"/{name}"), covered=False)
    assert [status.status for status in found.values()] == [Status.COMPLETE] * 3


def test_unreadable_periods_are_reported_and_ignored():
    text = "".join(
        document(None, f"period: {value}")
        for value in (
            "2024-01",
            '"month"',
            '"2024-Q7"',
            '"2024-H3"',
            '"2024-02 - 2024-01"',
            '"2024-Q1"',
        )
    )
    entries, _, _ = loader.load_string(HEADER + CHECKING + text)
    assert document_errors(entries, PARSE) == [
        '2024-04-01 document Assets:Checking: period must be quoted, e.g. "2024-Q1"; got 2023',
        "2024-04-01 document Assets:Checking: not a period: 'month'",
        "2024-04-01 document Assets:Checking: not a period: '2024-Q7'",
        "2024-04-01 document Assets:Checking: not a period: '2024-H3'",
        "2024-04-01 document Assets:Checking: not a period: '2024-02 - 2024-01'",
    ]
    found = checking(BALANCES + document("month"))
    assert {status.status for status in found.values()} == {Status.COMPLETE}


def test_a_balance_confirms_every_period_since_the_last_one():
    found = checking("2024-07-01 balance Assets:Checking  100 USD")
    assert [status.status for status in found.values()] == [
        Status.COMPLETE,
        Status.COMPLETE,
        Status.MISSING,
    ]
    assert found["2024-Q1"].reasons == ["balance confirmed on 2024-07-01"]
    assert found["2024-Q2"].reasons == []
