"""Limit asset accounts to a single currency, unless their ``open`` says otherwise.

An asset account opened without a currency is limited to the ledger's main
operating currency, i.e. the first ``operating_currency`` option, unless its last
component is exactly the name of a declared commodity, which it's then limited to:

    option "operating_currency" "USD"
    2020-01-01 commodity VTI

    2020-01-01 open Assets:Checking         ; limited to USD
    2020-01-01 open Assets:Brokerage:VTI    ; limited to VTI
    2020-01-01 open Expenses:Food           ; not an asset, so not limited

This plugin adds the currency to each asset account's ``open`` without one, and
Beancount then reports any posting or balance in another currency, as if the
ledger had said ``open Assets:Checking USD``.

An ``open`` that already lists one or more currencies is left as it is. It's
reported as a likely mistake if the asset account is named for a declared
commodity that isn't among them, e.g. ``open Assets:Brokerage:VTI USD``. Other
accounts, such as income and expenses, are never changed or checked.

A commodity is declared by a ``commodity`` directive, whatever its date. The
ledger needs an ``operating_currency``; without one, that's the only error and
no account is limited.

List it after any plugins that open accounts, such as ``auto_accounts``.

Usage::

    plugin "beancount_sg.plugins.single_currency"
"""

from __future__ import annotations

from typing import Any, NamedTuple

from beancount.core import account as account_lib
from beancount.core import account_types
from beancount.core.data import (
    BeancountError,
    Commodity,
    Directive,
    Meta,
    Open,
    new_metadata,
)
from beancount.parser import options

__plugins__ = ("single_currency",)


class SingleCurrencyError(NamedTuple):
    """Conforms to `beancount.core.data.BeancountError`."""

    source: Meta
    message: str
    entry: Directive | None


def single_currency(
    entries: list[Directive], options_map: dict[str, Any]
) -> tuple[list[Directive], list[BeancountError]]:
    """Limit asset accounts opened without currencies; report ones that contradict their name."""
    if not options_map["operating_currency"]:
        meta = new_metadata(options_map.get("filename") or "<single_currency>", 0)
        message = "single_currency requires the operating_currency option"
        return entries, [SingleCurrencyError(meta, message, None)]
    main_currency = options_map["operating_currency"][0]
    assets = options.get_account_types(options_map).assets
    commodities = {entry.currency for entry in entries if isinstance(entry, Commodity)}

    new_entries: list[Directive] = []
    errors: list[BeancountError] = []
    for entry in entries:
        if isinstance(entry, Open) and account_types.is_account_type(assets, entry.account):
            leaf = account_lib.leaf(entry.account)
            named_for = leaf if leaf in commodities else None
            if not entry.currencies:
                entry = entry._replace(currencies=[named_for or main_currency])
            elif named_for and named_for not in entry.currencies:
                message = (
                    f"{entry.account} is named for {named_for}, "
                    f"but is limited to {', '.join(entry.currencies)}"
                )
                errors.append(SingleCurrencyError(entry.meta, message, entry))
        new_entries.append(entry)
    return new_entries, errors
