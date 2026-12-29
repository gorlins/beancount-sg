"""Subaccounts for a single currency or commodity, recognized by their names.

E.g. ``Assets:Wise:EUR`` and ``Assets:Wise:USD``, or ``Assets:Brokerage:VTI``: a
real-world account split by what it holds, rather than accounts of their own.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from beancount.core import account as account_lib
from beancount.core.data import Directive, Open


def is_named_for(account: str, currency: str) -> bool:
    """Whether an account's last component is the currency, e.g. ``Assets:Brokerage:VTI``.

    Punctuation is ignored, as account names can't have all of a currency's: e.g.
    ``Assets:Brokerage:BRK-B`` is named for ``BRK.B``.
    """
    return _plain(account_lib.leaf(account) or "") == _plain(currency)


def _plain(name: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", name.upper())


def currency_subaccounts(entries: Iterable[Directive]) -> dict[str, str]:
    """The accounts limited to the one currency they're named for, and the parent each is part of.

    The ``open`` directive has to say so, e.g. ``open Assets:Wise:EUR EUR``. One directly
    under the root, e.g. ``Assets:USD``, has no account to be part of.
    """
    return {
        entry.account: account_lib.parent(entry.account)
        for entry in entries
        if isinstance(entry, Open)
        and len(entry.currencies or ()) == 1
        and is_named_for(entry.account, entry.currencies[0])
        and len(account_lib.split(entry.account)) > 2
    }
