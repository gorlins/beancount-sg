"""A Fava report of which periods of each tracked account are complete.

Enable it in the ledger, optionally with the first day that documents are required
for (default: each account's first), and the accounts that hold uncategorized
postings (default: any account with an ``Uncategorized`` component):

    2020-01-01 custom "fava-extension" "beancount_sg.ext.period_status" "{
      'documents_since': '2024-01-01',
      'uncategorized_accounts': ['Expenses:Unknown'],
    }"

The "Period Status" report is a grid by period, newest first, of the accounts with
Fava's ``fava-uptodate-indication`` metadata, each with its subaccounts; see
`beancount_sg.period_status` for how rows are chosen and what each status means.
Only periods that have ended are shown. Statuses come from the whole ledger,
whatever Fava's filters, but the time filter picks which periods are shown.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from itertools import groupby

from fava.application import url_for
from fava.context import g
from fava.core import FavaLedger
from fava.core.filters import FilterError, TimeFilter
from fava.ext import FavaExtensionBase
from fava.helpers import FavaAPIError
from fava.util.date import local_today

from beancount_sg.period_status import (
    AccountPeriod,
    AccountPeriods,
    ParsePeriod,
    Period,
    Status,
    account_periods,
    document_errors,
)

CONFIG_KEYS = {"documents_since", "uncategorized_accounts"}


@dataclass(frozen=True)
class Config:
    """The extension's settings."""

    # The accounts of uncategorized postings, if not those named so.
    uncategorized_accounts: list[str] | None = None
    # The first day that documents are required for, if not all.
    documents_since: datetime.date | None = None


def parse_config(config: object) -> Config:
    """The extension's settings, from its config.

    Raises:
        ValueError: if the config isn't a dict of known keys, or a setting is invalid.
    """
    if config is None:
        return Config()
    if not isinstance(config, dict) or config.keys() - CONFIG_KEYS:
        raise ValueError(f"config must be a dict with keys {sorted(CONFIG_KEYS)}; got {config!r}")
    accounts = config.get("uncategorized_accounts")
    if accounts is not None and not (
        isinstance(accounts, list) and all(isinstance(account, str) for account in accounts)
    ):
        raise ValueError(f"uncategorized_accounts must be a list of accounts; got {accounts!r}")
    since = config.get("documents_since")
    if since is not None:
        try:
            since = datetime.date.fromisoformat(since)
        except (TypeError, ValueError) as error:
            raise ValueError(
                f"documents_since must be a date, e.g. '2024-01-01'; got {since!r}"
            ) from error
    return Config(accounts, since)


def period_parser(ledger: FavaLedger) -> ParsePeriod:
    """A reader of periods as in Fava's time filter, with the ledger's fiscal year."""

    def parse(text: str) -> tuple[datetime.date, datetime.date]:
        try:
            days = TimeFilter(ledger.options, ledger.fava_options, text).date_range
        except FilterError as error:
            raise ValueError(f"not a period: {text!r}") from error
        return days.begin, days.end

    return parse


class PeriodStatus(FavaExtensionBase):
    """Fava report of which periods of each tracked account are complete."""

    report_title = "Period Status"

    def accounts(self) -> list[AccountPeriods]:
        """The tracked accounts' periods, newest first, that the time filter selects.

        Accounts that weren't open in any of them are left out.
        """
        try:
            config = parse_config(self.config)
        except ValueError as error:
            raise FavaAPIError(f"beancount_sg.ext.period_status: {error}") from error
        shown = g.filtered.date_range
        found = []
        for account in account_periods(
            self.ledger.all_entries,
            local_today(),
            period_parser(self.ledger),
            config.uncategorized_accounts,
            config.documents_since,
        ):
            periods = tuple(
                status
                for status in reversed(account.periods)
                if shown is None
                or (status.period.start < shown.end and status.period.end > shown.begin)
            )
            if any(status.status is not Status.NOT_OPEN for status in periods):
                found.append(AccountPeriods(account.account, periods))
        return found

    def errors(self) -> list[str]:
        """Documents with a period that can't be read."""
        return document_errors(self.ledger.all_entries, period_parser(self.ledger))

    @staticmethod
    def years(accounts: list[AccountPeriods]) -> list[tuple[int, list[Period]]]:
        """The grid's periods, by year."""
        periods = [status.period for status in accounts[0].periods]
        return [(year, list(group)) for year, group in groupby(periods, lambda period: period.year)]

    @staticmethod
    def tooltip(status: AccountPeriod) -> str:
        """The period's status and the reasons for it."""
        title = f"{status.period}: {status.status.value}"
        return "\n".join([title, *status.reasons])

    @staticmethod
    def period_url(account: str, period: Period) -> str:
        """The account's page, filtered to the period."""
        return url_for("account", name=account, time=str(period))
