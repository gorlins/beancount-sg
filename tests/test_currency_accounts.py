"""Tests for recognizing currency subaccounts."""

import pytest

from beancount_sg.currency_accounts import currency_subaccounts, is_named_for
from beancount_sg.testing import load


@pytest.mark.parametrize(
    ("account", "currency", "named"),
    [
        ("Assets:Brokerage:VTI", "VTI", True),
        ("Assets:Brokerage:BRK-B", "BRK.B", True),
        ("Assets:Brokerage:BRKB", "BRK.B", True),
        ("Assets:Brokerage:VTI", "VT", False),
        ("Assets:Brokerage", "VTI", False),
    ],
)
def test_is_named_for(account, currency, named):
    assert is_named_for(account, currency) is named


def test_currency_subaccounts():
    entries, _ = load("""
2020-01-01 open Assets:Wise:EUR EUR
2020-01-01 open Assets:Brokerage:BRK-B BRK.B
2020-01-01 open Assets:Brokerage:VTI
2020-01-01 open Assets:Brokerage:VXUS VXUS, USD
2020-01-01 open Assets:Brokerage:Cash USD
2020-01-01 open Assets:USD USD
""")
    # Not ones open to any currency, or to others, or directly under the root.
    assert currency_subaccounts(entries) == {
        "Assets:Wise:EUR": "Assets:Wise",
        "Assets:Brokerage:BRK-B": "Assets:Brokerage",
    }
