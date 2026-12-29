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
"""

from __future__ import annotations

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
)

CONFIG_KEYS = {"uncategorized_accounts"}


@dataclass(frozen=True)
class Header:
    """A year's or period's header, with the worst status of the accounts open in it."""

    name: str
    status: Status
    unofficial: bool
    # The accounts with that status.
    accounts: tuple[str, ...]

    @property
    def tooltip(self) -> str:
        """The status, and the accounts to look at if it isn't complete and official."""
        if self.status is Status.NOT_OPEN:
            return f"{self.name}: no accounts open"
        unofficial = " (unofficial)" if self.unofficial else ""
        named = self.unofficial or self.status is not Status.COMPLETE
        return "\n".join(
            [f"{self.name}: {self.status.value}{unofficial}", *(self.accounts if named else ())]
        )


def header(name: str, accounts: list[AccountPeriods], periods: list[int]) -> Header:
    """The header for the periods at some indexes: the worst status in any of them.

    Between equal statuses, unofficial is worse.
    """
    order = list(Status)
    found = [
        ((order.index(status.status), status.unofficial), account.account)
        for account in accounts
        for status in (account.periods[index] for index in periods)
        if status.status is not Status.NOT_OPEN
    ]
    if not found:
        return Header(name, Status.NOT_OPEN, False, ())
    worst = max(rank for rank, _ in found)
    names = dict.fromkeys(account for rank, account in found if rank == worst)
    return Header(name, order[worst[0]], worst[1], tuple(names))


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

    def errors(self) -> list[str]:
        """Documents with a period that can't be read."""
        return document_errors(self.ledger.all_entries, period_parser(self.ledger))

    @staticmethod
    def years(accounts: list[AccountPeriods]) -> list[tuple[Header, list[Header]]]:
        """The headers of the grid's years, each with those of its periods, e.g. ``Q1``."""
        starts = [status.period.begin for status in accounts[0].periods]
        found = []
        for year, group in groupby(range(len(starts)), lambda index: starts[index].year):
            indexes = list(group)
            periods = [
                header(
                    PERIOD.format_date(starts[index]).removeprefix(f"{year}-"), accounts, [index]
                )
                for index in indexes
            ]
            found.append((header(str(year), accounts, indexes), periods))
        return found

    @staticmethod
    def tooltip(status: AccountPeriod) -> str:
        """The period's status and the reasons for it."""
        title = f"{format_days(status.period)}: {status.status.value}"
        return "\n".join([title, *status.reasons])

    @staticmethod
    def period_url(account: str, period: DateRange) -> str:
        """The account's page, filtered to the period."""
        return url_for("account", name=account, time=format_days(period))
