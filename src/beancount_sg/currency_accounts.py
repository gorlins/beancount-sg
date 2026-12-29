"""Subaccounts for a single currency or commodity, recognized by their names.

E.g. ``Assets:Wise:EUR`` and ``Assets:Wise:USD``, or ``Assets:Brokerage:VTI``: a
real-world account split by what it holds, rather than accounts of their own.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable

from beancount.core import account as account_lib
from beancount.core.data import Directive, Open, Transaction


def is_named_for(account: str, currency: str) -> bool:
    """Whether an account's last component is the currency, e.g. ``Assets:Brokerage:VTI``.

    Punctuation is ignored, as account names can't have all of a currency's: e.g.
    ``Assets:Brokerage:BRK-B`` is named for ``BRK.B``.
    """
    return _plain(account_lib.leaf(account) or "") == _plain(currency)


def _plain(name: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", name.upper())


def currencies_by_account(entries: Iterable[Directive]) -> dict[str, set[str]]:
    """The currencies each account was opened for or has postings in."""
    found: dict[str, set[str]] = defaultdict(set)
    for entry in entries:
        if isinstance(entry, Open):
            found[entry.account].update(entry.currencies or ())
        elif isinstance(entry, Transaction):
            for posting in entry.postings:
                found[posting.account].add(posting.units.currency)
    return dict(found)


def currency_subaccounts(entries: Iterable[Directive]) -> dict[str, str]:
    """The accounts named for a currency they hold, and the parent each is part of.

    One directly under the root, e.g. ``Assets:USD``, has no account to be part of.
    """
    return {
        name: account_lib.parent(name)
        for name, currencies in currencies_by_account(entries).items()
        if len(account_lib.split(name)) > 2
        and any(is_named_for(name, currency) for currency in currencies)
    }
