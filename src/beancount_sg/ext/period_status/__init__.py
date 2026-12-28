"""A Fava report of which periods of each tracked account are complete.

Enable it in the ledger, optionally with the accounts that hold uncategorized
postings (default: any account with an ``Uncategorized`` component):

    2020-01-01 custom "fava-extension" "beancount_sg.ext.period_status" "{
      'uncategorized_accounts': ['Expenses:Unknown'],
    }"

The "Period Status" report is a grid by period, oldest to newest, of the accounts
with Fava's ``fava-uptodate-indication`` metadata, each with its subaccounts; see
`beancount_sg.ext.period_status.periods` for how rows are chosen and what each status means.
Only periods that have ended are shown. Statuses come from the whole ledger,
whatever Fava's filters, but the time filter picks which periods are shown.
Each account also has Fava's up-to-date indicator, the worst of its subaccounts'.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from itertools import groupby

from fava.application import url_for
from fava.context import g
from fava.core import FavaLedger
from fava.core.filters import FilterError, TimeFilter
from fava.ext import FavaExtensionBase
from fava.helpers import FavaAPIError
from fava.util.date import DateRange, local_today

from .periods import (
    PERIOD,
    AccountPeriod,
    AccountPeriods,
    ParsePeriod,
    Status,
    account_periods,
    document_errors,
    format_days,
    row_accounts,
)

CONFIG_KEYS = {"uncategorized_accounts"}
# Fava's up-to-date statuses, worst first, with its descriptions of them.
INDICATORS = {
    "red": "The last entry is a failing balance check.",
    "yellow": "The last entry is not a balance check.",
    "green": "The last entry is a passing balance check.",
}


@dataclass(frozen=True)
class Indicator:
    """A row's up-to-date indicator, from Fava's for the accounts in it."""

    color: str
    tooltip: str
    # Balance directives for today, for the accounts that aren't up to date.
    balances: str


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


def period_parser(ledger: FavaLedger) -> ParsePeriod:
    """A reader of periods as in Fava's time filter, with the ledger's fiscal year."""

    def parse(text: str) -> DateRange:
        try:
            return TimeFilter(ledger.options, ledger.fava_options, text).date_range
        except FilterError as error:
            raise ValueError(f"not a period: {text!r}") from error

    return parse


class PeriodStatus(FavaExtensionBase):
    """Fava report of which periods of each tracked account are complete."""

    report_title = "Period Status"

    def accounts(self) -> list[AccountPeriods]:
        """The tracked accounts' periods that the time filter selects.

        Accounts that weren't open in any of them are left out.
        """
        try:
            uncategorized = uncategorized_accounts(self.config)
        except ValueError as error:
            raise FavaAPIError(f"beancount_sg.ext.period_status: {error}") from error
        shown = g.filtered.date_range
        found = []
        for account in account_periods(
            self.ledger.all_entries,
            local_today(),
            period_parser(self.ledger),
            uncategorized,
        ):
            periods = tuple(
                status
                for status in account.periods
                if shown is None
                or (status.period.begin < shown.end and status.period.end > shown.begin)
            )
            if any(status.status is not Status.NOT_OPEN for status in periods):
                found.append(AccountPeriods(account.account, periods))
        return found

    def indicators(self) -> dict[str, Indicator]:
        """Each row's up-to-date indicator: the worst of its open accounts'.

        Fava only has one for an account that's tracked itself and has entries,
        so rows without any such account are left out.
        """
        colors: dict[str, dict[str, str]] = defaultdict(dict)
        for name, row in sorted(row_accounts(self.ledger.all_entries).items()):
            data = self.ledger.accounts[name]
            if data.uptodate_status and data.close_date is None:
                colors[row][name] = data.uptodate_status
        found = {}
        for row, accounts in colors.items():
            worst = min(accounts.values(), key=list(INDICATORS).index)
            tooltip = INDICATORS[worst]
            if accounts.keys() != {row}:
                names = [name for name, color in accounts.items() if color == worst]
                tooltip = "\n".join([tooltip, *names])
            balances = "".join(self.ledger.accounts[name].balance_string or "" for name in accounts)
            found[row] = Indicator(worst, tooltip, balances)
        return found

    def errors(self) -> list[str]:
        """Documents with a period that can't be read."""
        return document_errors(self.ledger.all_entries, period_parser(self.ledger))

    @staticmethod
    def years(accounts: list[AccountPeriods]) -> list[tuple[int, list[str]]]:
        """The names of the grid's periods within each year, e.g. ``Q1``, by year."""
        starts = [status.period.begin for status in accounts[0].periods]
        return [
            (year, [PERIOD.format_date(start).removeprefix(f"{year}-") for start in group])
            for year, group in groupby(starts, lambda start: start.year)
        ]

    @staticmethod
    def tooltip(status: AccountPeriod) -> str:
        """The period's status and the reasons for it."""
        title = f"{format_days(status.period)}: {status.status.value}"
        return "\n".join([title, *status.reasons])

    @staticmethod
    def period_url(account: str, period: DateRange) -> str:
        """The account's page, filtered to the period."""
        return url_for("account", name=account, time=format_days(period))
