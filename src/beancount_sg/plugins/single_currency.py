"""Limit accounts to a single currency, unless their ``open`` says otherwise.

An account opened without a currency is limited to the ledger's main operating
currency, i.e. the first ``operating_currency`` option, unless it's an asset
account whose last component is exactly the name of a declared commodity, which
is limited to that commodity:

    option "operating_currency" "USD"
    2020-01-01 commodity VTI

    2020-01-01 open Assets:Checking         ; limited to USD
    2020-01-01 open Assets:Brokerage:VTI    ; limited to VTI
    2020-01-01 open Expenses:Food           ; limited to USD

This plugin adds the currency to each ``open`` directive without one, and
Beancount then reports any posting or balance in another currency, as if the
ledger had said ``open Assets:Checking USD``.

An ``open`` that already lists one or more currencies is left as it is. It's
reported as a likely mistake if the account is an asset account named for a
declared commodity that isn't among them, e.g. ``open Assets:Brokerage:VTI USD``.

A commodity is declared by a ``commodity`` directive, whatever its date. The
ledger needs an ``operating_currency``; without one, that's the only error and
no account is limited.

List it after any plugins that open accounts, such as ``auto_accounts``.

Usage::

    plugin "beancount_sg.plugins.single_currency"
"""

from __future__ import annotations

from collections.abc import Set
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
    """Limit each open without currencies to one; report opens that contradict their name."""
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
        if isinstance(entry, Open):
            named_for = named_commodity(entry.account, commodities, assets)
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


def named_commodity(account: str, commodities: Set[str], assets: str = "Assets") -> str | None:
    """The commodity that an asset account's last component is exactly the name of, if any.

    ``assets`` is the root of asset accounts, as the ledger can rename it.
    """
    leaf = account_lib.leaf(account)
    if leaf in commodities and account_types.is_account_type(assets, account):
        return leaf
    return None
