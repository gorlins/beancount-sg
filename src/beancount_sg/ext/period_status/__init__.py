"""A Fava report of which quarters of each tracked account are complete.

Enable it in the ledger, optionally with the accounts that hold uncategorized
postings (default: any account with an ``Uncategorized`` component):

    2020-01-01 custom "fava-extension" "beancount_sg.ext.period_status" "{
      'uncategorized_accounts': ['Expenses:Unknown'],
    }"

The "Period Status" report is a grid by quarter, newest first, of the accounts with
Fava's ``fava-uptodate-indication`` metadata, each with its subaccounts; see
`beancount_sg.period_status` for how rows are chosen and what each status means.
Only quarters that have ended are shown. Statuses come from the whole ledger,
whatever Fava's filters, but the time filter picks which quarters are shown.
"""

from __future__ import annotations

from itertools import groupby

from fava.application import url_for
from fava.context import g
from fava.ext import FavaExtensionBase
from fava.helpers import FavaAPIError
from fava.util.date import local_today

from beancount_sg.period_status import (
    AccountPeriods,
    Quarter,
    QuarterStatus,
    Status,
    account_periods,
)

CONFIG_KEYS = {"uncategorized_accounts"}


def uncategorized_accounts(config: object) -> list[str] | None:
    """The accounts of uncategorized postings, from the extension's config.

    Raises:
        ValueError: if the config isn't a dict of known keys, or the accounts
            aren't a list of names.
    """
    if config is None:
        return None
    if not isinstance(config, dict) or config.keys() - CONFIG_KEYS:
        raise ValueError(f"config must be a dict with keys {sorted(CONFIG_KEYS)}; got {config!r}")
    accounts = config.get("uncategorized_accounts")
    if accounts is not None and not (
        isinstance(accounts, list) and all(isinstance(account, str) for account in accounts)
    ):
        raise ValueError(f"uncategorized_accounts must be a list of accounts; got {accounts!r}")
    return accounts


class PeriodStatus(FavaExtensionBase):
    """Fava report of which quarters of each tracked account are complete."""

    report_title = "Period Status"

    def accounts(self) -> list[AccountPeriods]:
        """The tracked accounts' quarters, newest first, that the time filter selects.

        Accounts that weren't open in any of them are left out.
        """
        try:
            uncategorized = uncategorized_accounts(self.config)
        except ValueError as error:
            raise FavaAPIError(f"beancount_sg.ext.period_status: {error}") from error
        shown = g.filtered.date_range
        found = []
        for account in account_periods(self.ledger.all_entries, local_today(), uncategorized):
            quarters = tuple(
                status
                for status in reversed(account.quarters)
                if shown is None
                or (status.quarter.start < shown.end and status.quarter.end > shown.begin)
            )
            if any(status.status is not Status.NOT_OPEN for status in quarters):
                found.append(AccountPeriods(account.account, quarters))
        return found

    @staticmethod
    def years(accounts: list[AccountPeriods]) -> list[tuple[int, list[Quarter]]]:
        """The grid's quarters, by year."""
        quarters = [status.quarter for status in accounts[0].quarters]
        return [(year, list(group)) for year, group in groupby(quarters, lambda q: q.year)]

    @staticmethod
    def tooltip(status: QuarterStatus) -> str:
        """The quarter's status and the reasons for it."""
        title = f"{status.quarter}: {status.status.value}"
        return "\n".join([title, *status.reasons])

    @staticmethod
    def quarter_url(account: str, quarter: Quarter) -> str:
        """The account's page, filtered to the quarter."""
        return url_for("account", name=account, time=str(quarter))
