import datetime

from beancount.core.data import Commodity, Open

from beancount_sg.testing import load

PLUGIN = "beancount_sg.plugins.auto_commodities"


def commodities(ledger: str, plugins=(PLUGIN,)) -> dict[str, tuple[str, str]]:
    """Each declared commodity's date and whether the plugin or the ledger declared it."""
    entries, _ = load(ledger, plugins)
    found = [e for e in entries if isinstance(e, Commodity)]
    assert len({e.currency for e in found}) == len(found)
    return {
        e.currency: (
            str(e.date),
            "auto" if e.meta["filename"] == "<auto_commodities>" else "ledger",
        )
        for e in found
    }


def test_declares_commodities_when_first_used():
    assert commodities("""
2024-03-01 * "Buy more"
  Assets:Brokerage   1 VTI {260 USD}
  Assets:Cash
2024-01-02 * "Buy"
  Assets:Brokerage   10 VTI {250 USD}
  Assets:Cash
""") == {"USD": ("2024-01-02", "auto"), "VTI": ("2024-01-02", "auto")}


def test_leaves_declared_commodities_alone():
    assert commodities("""
2024-01-02 * "Buy"
  Assets:Brokerage   10 VTI {250 USD}
  Assets:Cash
2020-01-01 commodity USD
2025-01-01 commodity VTI
""") == {"USD": ("2020-01-01", "ledger"), "VTI": ("2025-01-01", "ledger")}


def test_finds_commodities_wherever_they_are_used():
    ledger = """
2024-01-01 open Assets:Opened AAA,BBB
2024-01-02 balance Assets:Cash 0 CCC
2024-01-03 price DDD 2 EEE
2024-01-04 * "Units, cost, and price"
  Assets:Brokerage   1 FFF {2 GGG}
  Assets:Cash       -2 GGG
2024-01-05 * "Price"
  Assets:Cash        1 HHH @ 2 III
  Assets:Cash       -2 III
"""
    assert commodities(ledger) == {
        "AAA": ("2024-01-01", "auto"),
        "BBB": ("2024-01-01", "auto"),
        "CCC": ("2024-01-02", "auto"),
        "DDD": ("2024-01-03", "auto"),
        "EEE": ("2024-01-03", "auto"),
        "FFF": ("2024-01-04", "auto"),
        "GGG": ("2024-01-04", "auto"),
        "HHH": ("2024-01-05", "auto"),
        "III": ("2024-01-05", "auto"),
    }
    load(ledger, [PLUGIN, "beancount.plugins.check_commodity"])


def test_entries_stay_in_date_order():
    entries, _ = load(
        """
2024-01-02 * "Buy"
  Assets:Brokerage   10 VTI {250 USD}
  Assets:Cash
2024-02-02 price EUR 1.1 USD
""",
        [PLUGIN],
    )
    dates = [entry.date for entry in entries]
    assert dates == sorted(dates)
    assert dates[-1] == datetime.date(2024, 2, 2)


def test_single_currency_sees_the_added_commodities():
    entries, _ = load(
        """
option "operating_currency" "USD"
2024-01-02 * "Buy"
  Assets:Brokerage:VTI   10 VTI {250 USD}
  Assets:Cash
""",
        [PLUGIN, "beancount_sg.plugins.single_currency"],
    )
    assert {e.account: e.currencies for e in entries if isinstance(e, Open)} == {
        "Assets:Brokerage:VTI": ["VTI"],
        "Assets:Cash": ["USD"],
    }


def test_empty_ledger():
    assert commodities("") == {}
