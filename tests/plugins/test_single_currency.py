import pytest
from beancount.core.data import Open

from beancount_sg.plugins.single_currency import single_currency
from beancount_sg.testing import load

PLUGIN = "beancount_sg.plugins.single_currency"

HEADER = """
option "operating_currency" "USD"
option "operating_currency" "EUR"
2020-01-01 commodity USD
2020-01-01 commodity EUR
2020-01-01 commodity VTI
"""


def currencies(ledger: str, plugins=(PLUGIN,), **kwargs) -> dict[str, list[str]]:
    """Each opened account's currencies."""
    entries, _ = load(HEADER + ledger, plugins, **{"auto_open": False, **kwargs})
    return {e.account: e.currencies for e in entries if isinstance(e, Open)}


def error_messages(ledger: str) -> list[str]:
    """The plugin's own errors for a ledger that is otherwise valid."""
    entries, options_map = load(ledger, auto_open=False)
    new_entries, errors = single_currency(entries, options_map)
    assert new_entries == entries
    return [error.message for error in errors]


def test_accounts_are_limited_to_the_first_operating_currency():
    assert currencies("""
2020-01-01 open Assets:Checking
2020-01-01 open Liabilities:CreditCard
2020-01-01 open Equity:Opening-Balances
2020-01-01 open Income:Salary
2020-01-01 open Expenses:Food
""") == {
        "Assets:Checking": ["USD"],
        "Liabilities:CreditCard": ["USD"],
        "Equity:Opening-Balances": ["USD"],
        "Income:Salary": ["USD"],
        "Expenses:Food": ["USD"],
    }


def test_asset_accounts_named_for_a_commodity_are_limited_to_it():
    assert currencies("""
2020-01-01 open Assets:Brokerage:VTI
2020-01-01 open Assets:Wise:EUR
2020-01-01 open Assets:Wise:USD
2020-01-01 open Assets:Brokerage:LATER
2024-01-01 commodity LATER
""") == {
        "Assets:Brokerage:VTI": ["VTI"],
        "Assets:Wise:EUR": ["EUR"],
        "Assets:Wise:USD": ["USD"],
        "Assets:Brokerage:LATER": ["LATER"],
    }


def test_other_accounts_are_limited_to_the_operating_currency():
    assert currencies("""
2020-01-01 commodity BRK.B
2020-01-01 open Assets:Brokerage:BND       ; not declared
2020-01-01 open Assets:Brokerage:BRK-B     ; not exactly the name
2020-01-01 open Assets:VTI:Pending         ; not the last component
2020-01-01 open Income:Dividends:VTI       ; not an asset
""") == {
        "Assets:Brokerage:BND": ["USD"],
        "Assets:Brokerage:BRK-B": ["USD"],
        "Assets:VTI:Pending": ["USD"],
        "Income:Dividends:VTI": ["USD"],
    }


def test_renamed_asset_root():
    assert currencies("""
option "name_assets" "Activos"
2020-01-01 open Activos:Brokerage:VTI
""") == {"Activos:Brokerage:VTI": ["VTI"]}


def test_automatically_opened_accounts_are_limited():
    ledger = """
2024-01-02 * "Buy"
  Assets:Brokerage:VTI  1 VTI {200 USD}
  Assets:Checking
"""
    assert currencies(ledger, auto_open=True) == {
        "Assets:Brokerage:VTI": ["VTI"],
        "Assets:Checking": ["USD"],
    }


def test_posting_in_another_currency_is_an_error():
    with pytest.raises(AssertionError, match="Invalid currency EUR for account 'Assets:Checking'"):
        currencies("""
2020-01-01 open Assets:Checking
2020-01-01 open Assets:Wise:EUR
2024-01-02 * "Transfer"
  Assets:Checking   10 EUR
  Assets:Wise:EUR  -10 EUR
""")


def test_opens_with_currencies_are_left_alone():
    assert (
        error_messages(
            HEADER
            + """
2020-01-01 commodity BRK.B
2020-01-01 open Assets:Brokerage:VTI VTI
2020-01-01 open Assets:Brokerage:BRK-B BRK.B
2020-01-01 open Assets:Wise:EUR EUR, USD
2020-01-01 open Assets:Checking USD, EUR
2020-01-01 open Assets:Savings EUR
2020-01-01 open Income:Dividends:VTI USD
"""
        )
        == []
    )


def test_opens_named_for_a_currency_they_do_not_list_are_errors():
    assert error_messages(
        HEADER
        + """
2020-01-01 open Assets:Brokerage:VTI USD
2020-01-01 open Assets:Wise:EUR USD, VTI
"""
    ) == [
        "Assets:Brokerage:VTI is named for VTI, but is limited to USD",
        "Assets:Wise:EUR is named for EUR, but is limited to USD, VTI",
    ]


def test_operating_currency_is_required():
    assert error_messages("2020-01-01 open Assets:Checking") == [
        "single_currency requires the operating_currency option"
    ]


def test_input_is_not_mutated():
    entries, options_map = load(HEADER + "2020-01-01 open Assets:Checking", auto_open=False)
    new_entries, errors = single_currency(entries, options_map)
    assert errors == []
    assert not entries[0].currencies
    assert new_entries[0].currencies == ["USD"]
