"""Declare the commodities a ledger uses without a ``commodity`` directive.

The counterpart for commodities of Beancount's ``auto_accounts``, which opens
accounts that aren't opened. In a ledger that never declares ``VTI``:

    2024-01-02 * "Buy"
      Assets:Brokerage:VTI   10 VTI {250 USD}
      Assets:Brokerage:Cash

this plugin adds ``2024-01-02 commodity VTI``, dated when it's first used, and
the same for ``USD``. Commodities the ledger declares itself, at any date, are
left alone.

A commodity is used if it's in a posting (its units, cost, or price), a
``balance``, a ``price``, or the currencies of an ``open``: the uses Beancount's
``check_commodity`` checks. Commodities only mentioned in metadata, ``custom``
directives, or options aren't declared.

The added directives have the filename ``<auto_commodities>`` in their metadata,
like the ``<auto_accounts>`` of ``auto_accounts``, so tools that write entries
back to files can leave them out.

List it before plugins that look for declared commodities, such as
``single_currency`` and ``check_commodity``.

Usage::

    plugin "beancount_sg.plugins.auto_commodities"
"""

from __future__ import annotations

import datetime
from collections.abc import Iterator
from typing import Any

from beancount.core.data import (
    Balance,
    Commodity,
    Directive,
    Open,
    Price,
    Transaction,
    entry_sortkey,
    new_metadata,
)

__plugins__ = ("auto_commodities",)

FILENAME = "<auto_commodities>"


def auto_commodities(
    entries: list[Directive], options_map: dict[str, Any]
) -> tuple[list[Directive], list[Any]]:
    """Add a commodity directive, at its first use, for each commodity without one."""
    declared = {entry.currency for entry in entries if isinstance(entry, Commodity)}
    first_used: dict[str, datetime.date] = {}
    for entry in entries:  # in date order
        for currency in used_currencies(entry):
            if currency not in declared:
                first_used.setdefault(currency, entry.date)

    added = [
        Commodity(new_metadata(FILENAME, index), date, currency)
        for index, (currency, date) in enumerate(sorted(first_used.items()))
    ]
    return sorted([*added, *entries], key=entry_sortkey), []


def used_currencies(entry: Directive) -> Iterator[str]:
    """The currencies a directive uses, with repeats."""
    if isinstance(entry, Transaction):
        for posting in entry.postings:
            for amount in (posting.units, posting.cost, posting.price):
                if amount is not None:
                    yield amount.currency
    elif isinstance(entry, Open):
        yield from entry.currencies or ()
    elif isinstance(entry, Balance):
        yield entry.amount.currency
    elif isinstance(entry, Price):
        yield entry.currency
        yield entry.amount.currency
