"""Tests for the financial summary (see ext/test_summary.py for the Fava report)."""

import datetime
from decimal import Decimal

import pytest
from beancount.core.account_types import DEFAULT_ACCOUNT_TYPES

from beancount_sg.cash_flow_roles import CASH, INVESTING, Role, account_roles
from beancount_sg.summary import (
    LINES,
    accounts,
    asset_line,
    bills,
    label,
    last4,
    liability_line,
    summarize,
)
from beancount_sg.summary.cli import main
from beancount_sg.summary.pdf import render
from beancount_sg.testing import load

LEDGER = """
2020-01-01 open Assets:Bank
  institution: "First Bank"
  owner: "Joint (Alex and Sam)"
2020-01-01 open Assets:Bank:Checking USD
  account-number: "000123454321"
2020-01-01 open Assets:Home USD
  owner: "Joint (Alex and Sam)"
2020-01-01 open Liabilities:Home:Mortgage USD
  institution: "Hometown Lending"
  owner: "Alex"
  bill: "Mortgage"
2020-01-01 open Liabilities:CreditCard USD
  institution: "Card Co"
  owner: "Sam"
  account-number: 4111111111113456
  bill: TRUE
2020-01-01 open Assets:Bank:Old USD
  account-number: "88-02"
2020-01-01 open Equity:Opening
2020-01-01 open Expenses:Electric USD
  bill: "Electric"
2020-01-01 open Expenses:Food USD

2023-12-31 * "Opening balances"
  Assets:Bank:Checking  5000 USD
  Assets:Home  300000 USD
  Liabilities:Home:Mortgage  -200000 USD
  Equity:Opening

2024-02-01 * "Mortgage payment"
  Liabilities:Home:Mortgage  1000 USD
  Assets:Bank:Checking

2024-02-08 * "Electric, on the card"
  Expenses:Electric  120 USD
  Liabilities:CreditCard

2024-02-20 * "Groceries, on the card"
  Expenses:Food  300 USD
  Liabilities:CreditCard

2024-02-25 * "Card payment"
  Liabilities:CreditCard  420 USD
  Assets:Bank:Checking

2024-03-08 * "Electric, on the card"
  Expenses:Electric  100 USD
  Liabilities:CreditCard

2024-06-30 close Assets:Bank:Old
"""
TODAY = datetime.date(2024, 12, 31)
OPTIONS = 'option "title" "Test"\noption "operating_currency" "USD"\n'


def summary_of(ledger=LEDGER, date=TODAY):
    entries, options = load(OPTIONS + ledger)
    return summarize(entries, options, date)


def test_last4_and_labels():
    assert last4("0001-2345-4321") == "4321"
    assert last4(Decimal("4111111111113456")) == "3456"
    assert last4("no digits") is None
    assert label("Assets:Bank:Checking") == "Bank › Checking"


def test_accounts_by_line_with_institutions_and_owners():
    summary = summary_of()
    # Assets:Bank, only giving its subaccounts an institution and owner, isn't listed.
    assert [
        (item.account, item.line.key, item.institution, item.owner, item.number)
        for item in summary.open_accounts
    ] == [
        ("Assets:Bank:Checking", "cash", "First Bank", "Joint (Alex and Sam)", "4321"),
        ("Assets:Home", "real-estate", None, "Joint (Alex and Sam)", None),
        ("Liabilities:CreditCard", "credit-cards", "Card Co", "Sam", "3456"),
        ("Liabilities:Home:Mortgage", "mortgages", "Hometown Lending", "Alex", None),
    ]
    [old] = summary.closed_accounts
    assert (old.account, old.institution, old.number, old.closed) == (
        "Assets:Bank:Old",
        "First Bank",
        "8802",
        datetime.date(2024, 6, 30),
    )


def test_the_statement():
    summary = summary_of()
    assert [(line.key, total) for line, _, total in summary.lines(liability=False)] == [
        ("cash", {"USD": 3580}),
        ("real-estate", {"USD": 300000}),
    ]
    # What's owed is positive.
    assert [(line.key, total) for line, _, total in summary.lines(liability=True)] == [
        ("credit-cards", {"USD": 100}),
        ("mortgages", {"USD": 199000}),
    ]
    assert (summary.assets, summary.debts, summary.net_worth) == (
        {"USD": 303580},
        {"USD": 199100},
        {"USD": 104480},
    )


INVESTMENT, CASH_ROLE = Role(INVESTING), Role(CASH)


@pytest.mark.parametrize(
    ("account", "role", "loans", "key"),
    [
        ("Assets:Bank:Checking", CASH_ROLE, [], "cash"),
        ("Assets:Bank:Savings", CASH_ROLE, [], "savings"),
        ("Assets:Bank:MoneyMarket", CASH_ROLE, [], "savings"),
        ("Assets:Vanguard:RothIRA", INVESTMENT, [], "retirement"),
        ("Assets:Fidelity:401k:Cash", CASH_ROLE, [], "retirement"),  # cash, but retirement
        ("Assets:Schwab:IRA", INVESTMENT, [], "retirement"),
        ("Assets:Receivable:Alex", INVESTMENT, [], "receivables"),
        ("Assets:LifeInsurance:Policy", INVESTMENT, [], "life-insurance"),
        ("Assets:Car", INVESTMENT, [], "automobiles"),
        ("Assets:Home", INVESTMENT, [], "real-estate"),
        ("Assets:Rental:MainSt", INVESTMENT, [], "real-estate"),
        ("Assets:MainSt", INVESTMENT, ["Liabilities:MainSt:Mortgage"], "real-estate"),
        ("Assets:Truck2", INVESTMENT, [], "automobiles"),
        ("Assets:Brokerage", INVESTMENT, [], "stocks-bonds"),
        ("Assets:Brokerage", INVESTMENT, ["Liabilities:Brokerage:Margin"], "stocks-bonds"),
    ],
)
def test_asset_lines_inferred(account, role, loans, key):
    assert asset_line(account, role, {}, loans)[0].key == key


@pytest.mark.parametrize(
    ("account", "secures", "key"),
    [
        ("Liabilities:Home:Mortgage", None, "mortgages"),
        ("Liabilities:HELOC", None, "mortgages"),
        ("Liabilities:CreditCard:Visa", None, "credit-cards"),
        ("Liabilities:Amex", None, "credit-cards"),
        ("Liabilities:PropertyTax", None, "unpaid-taxes"),
        ("Liabilities:CarLoan", None, "auto-loans"),
        ("Liabilities:StudentLoan", None, "installment-loans"),
        ("Liabilities:MainSt:Lender", LINES["real-estate"], "mortgages"),
        ("Liabilities:Boat2:Lender", LINES["automobiles"], "auto-loans"),
        ("Liabilities:BankLoan", None, "notes-payable"),
        ("Liabilities:Owed:Friend", None, "other-liabilities"),
    ],
)
def test_liability_lines_inferred(account, secures, key):
    assert liability_line(account, {}, secures)[0].key == key


def test_declared_types_on_an_account_a_parent_or_a_commodity():
    ledger = (
        LEDGER
        + """
2020-01-01 open Assets:Valuables
  asset-type: "personal-property"
2020-01-01 open Assets:Valuables:Art USD
2020-01-01 commodity MAINST
  asset-type: "real-estate"
2020-01-01 open Assets:Holdings MAINST
2020-01-01 open Liabilities:Family USD
  liability-type: "notes-payable"
2020-01-01 open Assets:Bank:Wrong USD
  asset-type: "mortgages"
2024-01-02 * "Opening"
  Assets:Valuables:Art  5000 USD
  Assets:Holdings  1 MAINST {200000 USD}
  Liabilities:Family  -1000 USD
  Assets:Bank:Wrong  1 USD
  Equity:Opening
"""
    )
    found = {item.account: item for item in summary_of(ledger).open_accounts}
    assert (found["Assets:Valuables:Art"].line.key, found["Assets:Valuables:Art"].reason) == (
        "personal-property",
        "asset-type: personal-property on Assets:Valuables",
    )
    assert (found["Assets:Holdings"].line.key, found["Assets:Holdings"].reason) == (
        "real-estate",
        "asset-type: real-estate on commodity MAINST",
    )
    assert found["Liabilities:Family"].line.key == "notes-payable"
    # A liability type on an asset is ignored.
    assert found["Assets:Bank:Wrong"].line.key == "cash"


RETIREMENT = """
2020-01-01 commodity MMF
  asset-type: "cash"
2020-01-01 open Assets:Taxable:MMF MMF
2020-01-01 open Assets:IRA:MMF MMF
2020-01-01 open Assets:IRA:VTI VTI
2020-01-01 open Assets:Rollover
  retirement: TRUE
2020-01-01 open Assets:Rollover:Stable
  asset-type: "cash"
2020-01-01 open Assets:RothFamilyTrust USD
  retirement: FALSE
2020-01-01 open Assets:Old USD
  asset-type: "retirement"
2024-01-02 * "Opening"
  Assets:Taxable:MMF  100 MMF {1.00 USD}
  Assets:IRA:MMF  200 MMF {1.00 USD}
  Assets:IRA:VTI  10 VTI {100 USD}
  Assets:Rollover:Stable  300 USD
  Assets:RothFamilyTrust  400 USD
  Assets:Old  500 USD
  Equity:Opening
"""


def test_retirement_accounts_are_on_their_line_whatever_they_hold():
    found = {
        item.account: (item.line.key, item.reason)
        for item in summary_of(LEDGER + RETIREMENT).open_accounts
    }
    assert found["Assets:Taxable:MMF"] == ("cash", "asset-type: cash on commodity MMF")
    # The IRA's money market fund is part of it, like its other funds.
    assert found["Assets:IRA"] == ("retirement", "by its name")
    assert not {"Assets:IRA:MMF", "Assets:IRA:VTI"} & found.keys()
    assert found["Assets:Rollover:Stable"] == ("retirement", "retirement: TRUE on Assets:Rollover")
    assert found["Assets:RothFamilyTrust"][0] == "stocks-bonds"
    # It isn't an asset type.
    assert found["Assets:Old"][0] == "stocks-bonds"


def test_a_subaccount_stays_apart_if_only_it_is_for_retirement():
    ledger = (
        LEDGER
        + """
2020-01-01 open Assets:Brokerage
2020-01-01 open Assets:Brokerage:VTI VTI
2020-01-01 open Assets:Brokerage:TDF TDF
  retirement: TRUE
2024-01-02 * "Opening"
  Assets:Brokerage:VTI  10 VTI {100 USD}
  Assets:Brokerage:TDF  10 TDF {50 USD}
  Equity:Opening
"""
    )
    found = {item.account: item.line.key for item in summary_of(ledger).open_accounts}
    assert found["Assets:Brokerage:TDF"] == "retirement"
    assert found["Assets:Brokerage"] == "stocks-bonds"
    assert "Assets:Brokerage:VTI" not in found


def test_real_estate_and_vehicles():
    [home] = summary_of().properties
    assert home.asset.account == "Assets:Home"
    [mortgage] = home.loans
    assert (mortgage.account.account, mortgage.account.institution) == (
        "Liabilities:Home:Mortgage",
        "Hometown Lending",
    )
    assert mortgage.payments.last_amount == {"USD": 1000}
    assert (home.value, home.owed, home.equity) == (
        {"USD": 300000},
        {"USD": 199000},
        {"USD": 101000},
    )


def test_a_property_without_a_loan():
    ledger = (
        LEDGER
        + "2020-01-01 open Assets:Car USD\n"
        + '2024-01-02 * "Car"\n  Assets:Car  9000 USD\n  Equity:Opening\n'
    )
    [car] = [item for item in summary_of(ledger).properties if item.asset.account == "Assets:Car"]
    assert (car.loans, car.equity) == ([], {"USD": 9000})


def test_bills():
    entries, _ = load(LEDGER)
    found = {bill.name: bill.payments for bill in bills(entries, DEFAULT_ACCOUNT_TYPES, TODAY)}
    assert sorted(found) == ["CreditCard", "Electric", "Mortgage"]  # TRUE: the account's label
    electric = found["Electric"]
    assert (electric.last_paid, electric.last_amount, electric.paid_from) == (
        datetime.date(2024, 3, 8),
        {"USD": 100},
        ["Liabilities:CreditCard"],
    )
    assert (electric.count, electric.yearly) == (2, {"USD": 220})
    # Paying the card: the payment adds to it; charges don't.
    card = found["CreditCard"]
    assert (card.count, card.last_amount, card.paid_from) == (
        1,
        {"USD": 420},
        ["Assets:Bank:Checking"],
    )


def test_bills_count_only_the_last_12_months():
    entries, _ = load(LEDGER)
    later = datetime.date(2025, 2, 15)
    found = {bill.name: bill.payments for bill in bills(entries, DEFAULT_ACCOUNT_TYPES, later)}
    # The February 8th payment is more than a year before.
    assert (found["Electric"].count, found["Electric"].yearly) == (1, {"USD": 100})


def test_values_at_market_value():
    ledger = (
        LEDGER
        + """
2020-01-01 open Assets:Brokerage
2024-04-01 * "Buy"
  Assets:Brokerage  10 VTI {100 USD}
  Assets:Bank:Checking
2024-12-30 price VTI  150 USD
2024-06-01 * "Euros, without a price"
  Assets:Brokerage  20 EUR
  Equity:Opening
"""
    )
    summary = summary_of(ledger)
    found = {item.account: item for item in summary.open_accounts}
    assert found["Assets:Brokerage"].value == {"USD": 1500, "EUR": 20}
    assert summary.net_worth == {"USD": 104980, "EUR": 20}
    assert summary.money(summary.net_worth) == "20.00 EUR, 104,980.00 USD"


def test_summarize_as_of_a_date():
    summary = summary_of(date=datetime.date(2024, 2, 10))
    found = {item.account: item for item in summary.open_accounts}
    # Not the card payment on the 25th, or the old account's closing in June.
    assert found["Liabilities:CreditCard"].amount == {"USD": 120}
    assert not summary.closed_accounts


def test_accounts_are_by_institution_within_a_line():
    ledger = LEDGER + (
        '2020-01-01 open Assets:Bank:Zebra USD\n  institution: "A Credit Union"\n'
        '2024-01-05 * "Deposit"\n  Assets:Bank:Zebra  10 USD\n  Equity:Opening\n'
    )
    cash = [item.account for item in summary_of(ledger).open_accounts if item.line.key == "cash"]
    assert cash == ["Assets:Bank:Zebra", "Assets:Bank:Checking"]  # A Credit Union, First Bank


def test_a_parent_with_its_own_balance_is_listed():
    entries, _ = load(LEDGER)
    roles, _ = account_roles(entries, DEFAULT_ACCOUNT_TYPES)
    values = {"Assets:Bank": {"USD": Decimal(5)}}
    open_accounts, _ = accounts(entries, roles, DEFAULT_ACCOUNT_TYPES, values)
    assert "Assets:Bank" in [item.account for item in open_accounts]


CURRENCY_SUBACCOUNTS = """
2021-01-01 open Assets:Wise:EUR EUR
  institution: "Wise"
  account-number: "1111"
2020-06-01 open Assets:Wise:USD USD
  institution: "Wise"
  account-number: "2222"
2020-01-01 open Assets:Brokerage
  institution: "Broker"
  account-number: "9876"
2020-01-01 open Assets:Brokerage:USD USD
  cash-flow-role: "cash"
2020-01-01 open Assets:Brokerage:VTI VTI
2020-01-01 open Assets:Brokerage:BRK-B BRK.B
2020-01-01 open Assets:Brokerage:XYZ XYZ

2024-01-02 * "Opening"
  Assets:Wise:EUR  100 EUR
  Assets:Wise:USD  50 USD
  Assets:Brokerage:USD  500 USD
  Assets:Brokerage:VTI  10 VTI {100 USD}
  Assets:Brokerage:BRK-B  1 BRK.B {400 USD}
  Equity:Opening
2024-01-02 price EUR  1.10 USD
2024-01-02 price VTI  100 USD
2024-01-02 price BRK.B  400 USD
2024-02-01 close Assets:Brokerage:XYZ
"""


def test_currency_subaccounts_are_part_of_their_parent():
    summary = summary_of(LEDGER + CURRENCY_SUBACCOUNTS)
    found = {item.account: item for item in summary.open_accounts}
    assert [name for name in found if name.startswith(("Assets:Wise", "Assets:Brokerage"))] == [
        "Assets:Brokerage",
        "Assets:Wise",
    ]
    wise, brokerage = found["Assets:Wise"], found["Assets:Brokerage"]
    # Their institution, as they agree; not a number, as they don't.
    assert (wise.institution, wise.number, wise.opened) == (
        "Wise",
        None,
        datetime.date(2020, 6, 1),
    )
    assert wise.value == {"USD": 160}
    # On one line, though its dollars are cash.
    assert (brokerage.line.key, brokerage.number) == ("stocks-bonds", "9876")
    assert brokerage.value == {"USD": 1900}
    # A holding sold off isn't a closed account.
    assert [item.account for item in summary.closed_accounts] == ["Assets:Bank:Old"]
    assert summary.net_worth == {"USD": 104480 + 160 + 1900}


def test_an_account_is_closed_with_its_last_currency_subaccount():
    ledger = LEDGER + CURRENCY_SUBACCOUNTS + "2024-03-01 close Assets:Wise:EUR\n"
    found = [item.account for item in summary_of(ledger).open_accounts]
    assert "Assets:Wise" in found
    ledger += "2024-04-01 close Assets:Wise:USD\n"
    closed = {item.account: item.closed for item in summary_of(ledger).closed_accounts}
    assert closed["Assets:Wise"] == datetime.date(2024, 4, 1)


def test_currency_subaccounts_with_their_own_line_stay_apart():
    ledger = (
        LEDGER
        + """
2020-01-01 commodity MAINST
  asset-type: "real-estate"
2020-01-01 open Assets:Holdings:MAINST MAINST
2020-01-01 open Assets:Holdings:GOLD GOLD
  asset-type: "personal-property"
2020-01-01 open Assets:Holdings:VTI VTI
2020-01-01 open Assets:USD USD
2024-01-02 * "Opening"
  Assets:Holdings:MAINST  1 MAINST {200000 USD}
  Assets:Holdings:VTI  10 VTI {100 USD}
  Equity:Opening
"""
    )
    found = {item.account: item.line.key for item in summary_of(ledger).open_accounts}
    assert found["Assets:Holdings:MAINST"] == "real-estate"
    assert found["Assets:Holdings:GOLD"] == "personal-property"
    assert "Assets:Holdings:VTI" not in found
    assert "Assets:USD" in found  # directly under the root


def test_bills_on_and_from_currency_subaccounts():
    ledger = (
        LEDGER
        + """
2020-01-01 open Liabilities:Amex:USD USD
  bill: "Amex"
2020-01-01 open Assets:Wise:USD USD
2020-01-01 open Assets:Wise:EUR EUR
2024-05-01 * "Card payment, in two currencies"
  Liabilities:Amex:USD  210 USD
  Assets:Wise:USD  -100 USD
  Assets:Wise:EUR  -100 EUR @ 1.10 USD
"""
    )
    [amex] = [bill.payments for bill in summary_of(ledger).bills if bill.name == "Amex"]
    assert (amex.account, amex.last_amount, amex.paid_from_labels) == (
        "Liabilities:Amex",
        {"USD": 210},
        "Wise",
    )


def test_missing_details():
    assert [item.account for item in summary_of().missing_details] == ["Assets:Home"]


def test_render_is_a_pdf():
    assert render(summary_of()).startswith(b"%PDF")


def test_the_command_writes_the_pdf(tmp_path, capsys):
    ledger = tmp_path / "main.beancount"
    ledger.write_text(OPTIONS + LEDGER)
    output = tmp_path / "out.pdf"
    assert main([str(ledger), "--output", str(output), "--date", "2024-12-31"]) == 0
    assert output.read_bytes().startswith(b"%PDF")
    assert capsys.readouterr().out == f"Wrote {output}\n"


def test_the_command_names_the_pdf_by_date(tmp_path, monkeypatch):
    ledger = tmp_path / "main.beancount"
    ledger.write_text(OPTIONS + LEDGER)
    monkeypatch.chdir(tmp_path)
    main([str(ledger), "--date", "2024-12-31"])
    assert (tmp_path / "financial-summary-2024-12-31.pdf").exists()
