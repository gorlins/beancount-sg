"""Which quarters of each account are complete, from the ledger alone.

Accounts are tracked with Fava's ``fava-uptodate-indication`` metadata on their
``open`` directive, as in the Update Status report. Each tracked account has a
status for each quarter:

- ``COMPLETE``: its closing balance is confirmed, no data is missing, and
  nothing in it needs review.
- ``REVIEW``: complete, but with uncategorized postings or ``!`` flags.
- ``INCOMPLETE``: data or a balance is missing, or a balance fails.
- ``NOT_OPEN``: the account wasn't open.

**Balances.** A balance assertion checks the balance at the start of its day, so
a quarter's closing balance is confirmed by a passing assertion from the day
after the quarter ends until the end of the next quarter. Statements needn't end
with the quarter: one closing on April 17 confirms everything up to then. Every
currency the account holds at the quarter's end needs one. An account closed at
zero needs no assertion after its last transaction. A failing assertion makes the
quarter it checks incomplete.

**Data.** Without more information, a confirmed balance is taken to mean that the
data is there. A ledger can also record what its imported files cover, with
``document`` directives that have ``period-start`` and ``period-end`` metadata
(both inclusive; ``period_start`` and ``period_end`` work too), on the account or
a parent:

    2024-03-31 document Assets:Bank:Checking "2024-03-31.statement.pdf"
      period-start: 2024-03-01
      period-end: 2024-03-31
      source: "statement"

From the first day an account's documents cover, days that none of them cover
are missing data.

**Unofficial quarters.** A document whose ``source`` is anything but
``statement`` (the default), e.g. ``plaid``, is a feed rather than an official
record, and so is a balance assertion with a ``source`` like that, or with
``plaid_`` metadata, as beancount-yapp's importers add. A quarter is unofficial
if statements don't cover all of it or, where no documents say, if only a feed's
balance confirms it.
"""

from __future__ import annotations

import datetime
import enum
from collections import defaultdict
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from decimal import Decimal

from beancount.core import account as account_lib
from beancount.core.data import Balance, Close, Directive, Document, Open, Transaction

# The Open metadata key Fava uses to show an account's status.
UPTODATE_KEY = "fava-uptodate-indication"

# An account with this component holds uncategorized postings, unless others are configured.
UNCATEGORIZED = "Uncategorized"

# The ``source`` of an official record.
STATEMENT = "statement"

# The prefix of the metadata keys beancount-yapp's importers set.
FEED_META_PREFIX = "plaid_"

REVIEW_FLAG = "!"

ONE_DAY = datetime.timedelta(days=1)


@dataclass(frozen=True, order=True)
class Days:
    """A range of days, from ``start`` up to but not including ``end``."""

    start: datetime.date
    end: datetime.date

    def __str__(self) -> str:
        last = self.end - ONE_DAY
        return f"{self.start}" if last == self.start else f"{self.start} to {last}"


@dataclass(frozen=True, order=True)
class Quarter:
    """A calendar quarter, with ``number`` from 1 to 4."""

    year: int
    number: int

    @classmethod
    def of(cls, date: datetime.date) -> Quarter:
        return cls(date.year, (date.month + 2) // 3)

    @property
    def start(self) -> datetime.date:
        return datetime.date(self.year, 3 * self.number - 2, 1)

    @property
    def end(self) -> datetime.date:
        """The first day after the quarter."""
        return self.next.start

    @property
    def next(self) -> Quarter:
        if self.number == 4:
            return Quarter(self.year + 1, 1)
        return Quarter(self.year, self.number + 1)

    def __str__(self) -> str:
        """As in Fava's time filter, e.g. ``2024-Q1``."""
        return f"{self.year}-Q{self.number}"


class Status(enum.Enum):
    COMPLETE = "complete"
    REVIEW = "review"
    INCOMPLETE = "incomplete"
    NOT_OPEN = "not-open"


@dataclass(frozen=True)
class QuarterStatus:
    """An account's status in a quarter, and why."""

    quarter: Quarter
    status: Status
    # Covered or confirmed only by a feed, for at least part of the quarter.
    unofficial: bool = False
    # What a new download would fix.
    missing: tuple[str, ...] = ()
    # Balance assertions that fail.
    failing: tuple[str, ...] = ()
    # What needs review.
    review: tuple[str, ...] = ()
    # The part of the quarter the account was open.
    days: Days | None = None

    @property
    def reasons(self) -> list[str]:
        """Why the quarter isn't complete and official, worst first."""
        unofficial = ["unofficial: no statement covers all of it"] if self.unofficial else []
        return [
            *(f"missing {item}" for item in self.missing),
            *self.failing,
            *self.review,
            *unofficial,
        ]


@dataclass(frozen=True)
class AccountPeriods:
    """A tracked account's status in each quarter, oldest first."""

    account: str
    quarters: tuple[QuarterStatus, ...]


def is_feed(entry: Directive) -> bool:
    """Whether a document or balance comes from a feed rather than a statement."""
    source = entry.meta.get("source")
    if source is not None:
        return str(source).strip().lower() != STATEMENT
    return any(key.startswith(FEED_META_PREFIX) for key in entry.meta)


def covered_days(document: Document) -> Days | None:
    """The days a document says it covers, if it does."""
    start, last = (
        document.meta.get(f"period-{end}", document.meta.get(f"period_{end}"))
        for end in ("start", "end")
    )
    if not isinstance(start, datetime.date) or not isinstance(last, datetime.date) or last < start:
        return None
    return Days(start, last + ONE_DAY)


def gaps(days: Days, covered: Iterable[Days]) -> list[Days]:
    """The parts of ``days`` that none of the ``covered`` ranges include."""
    found = []
    start = days.start
    for part in sorted(covered):
        if part.start >= days.end:
            break
        if part.start > start:
            found.append(Days(start, part.start))
        start = max(start, part.end)
    if start < days.end:
        found.append(Days(start, days.end))
    return found


def is_uncategorized(account: str, uncategorized_accounts: Collection[str] | None) -> bool:
    """Whether the account is one of those given, or under one.

    By default (None), it's any account with an ``Uncategorized`` component.
    """
    if uncategorized_accounts is None:
        return UNCATEGORIZED in account_lib.split(account)
    return any(
        account == parent or account.startswith(f"{parent}{account_lib.sep}")
        for parent in uncategorized_accounts
    )


class _Account:
    """What the ledger says about one tracked account."""

    def __init__(self, opened: datetime.date) -> None:
        self.opened = opened
        self.closed: datetime.date | None = None
        self.last_transaction: datetime.date | None = None
        self.assertions: list[Balance] = []
        # The days documents cover, with whether each is from a feed.
        self.documents: list[tuple[Days, bool]] = []
        # Changes in each currency's units, uncategorized transactions and flagged
        # ones, by quarter.
        self.changes: dict[Quarter, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
        self.uncategorized: dict[Quarter, int] = defaultdict(int)
        self.flagged: dict[Quarter, int] = defaultdict(int)

    def add_transaction(
        self, entry: Transaction, uncategorized_accounts: Collection[str] | None, account: str
    ) -> None:
        quarter = Quarter.of(entry.date)
        own = [posting for posting in entry.postings if posting.account == account]
        for posting in own:
            self.changes[quarter][posting.units.currency] += posting.units.number
        self.last_transaction = max(entry.date, self.last_transaction or entry.date)
        if any(is_uncategorized(p.account, uncategorized_accounts) for p in entry.postings):
            self.uncategorized[quarter] += 1
        if REVIEW_FLAG in (entry.flag, *(posting.flag for posting in own)):
            self.flagged[quarter] += 1

    def statuses(self, quarters: Iterable[Quarter]) -> tuple[QuarterStatus, ...]:
        """The account's status in each of the consecutive quarters, from its first."""
        totals: dict[str, Decimal] = defaultdict(Decimal)
        for changes in self.changes.values():
            for currency, number in changes.items():
                totals[currency] += number
        closed_at_zero = self.closed is not None and not any(totals.values())

        held: dict[str, Decimal] = defaultdict(Decimal)
        found = []
        for quarter in quarters:
            for currency, number in self.changes.get(quarter, {}).items():
                held[currency] += number
            currencies = {currency for currency, number in held.items() if number}
            found.append(self._status(quarter, currencies, closed_at_zero))
        return tuple(found)

    def _status(self, quarter: Quarter, held: set[str], closed_at_zero: bool) -> QuarterStatus:
        if self.opened >= quarter.end or (
            self.closed is not None and self.closed <= quarter.start and quarter not in self.changes
        ):
            return QuarterStatus(quarter, Status.NOT_OPEN)
        # An account closed on the quarter's first day was open for that day.
        end = min(quarter.end, max(self.closed or quarter.end, quarter.start + ONE_DAY))
        days = Days(max(quarter.start, self.opened), end)

        missing, unofficial = self._coverage(days)
        failing = [
            entry
            for entry in self.assertions
            if entry.diff_amount and quarter.start < entry.date <= quarter.end
        ]
        if not (closed_at_zero and self.closed < quarter.next.end):
            unconfirmed, failed, feed = self._closing_balance(quarter, held)
            if unconfirmed is not None:
                missing.append(unconfirmed)
            failing += [entry for entry in failed if entry not in failing]
            if unofficial is None:
                unofficial = feed

        review = []
        if count := self.uncategorized.get(quarter):
            review.append(f"{count} uncategorized transaction{'s' if count > 1 else ''}")
        if count := self.flagged.get(quarter):
            review.append(f"{count} transaction{'s' if count > 1 else ''} flagged {REVIEW_FLAG}")

        if missing or failing:
            status = Status.INCOMPLETE
        elif review:
            status = Status.REVIEW
        else:
            status = Status.COMPLETE
        return QuarterStatus(
            quarter,
            status,
            bool(unofficial),
            tuple(missing),
            tuple(
                f"balance on {entry.date} fails by {entry.diff_amount}"
                for entry in sorted(failing, key=lambda entry: entry.date)
            ),
            tuple(review),
            days,
        )

    def _coverage(self, days: Days) -> tuple[list[str], bool | None]:
        """What data the documents miss, and whether part of it is only from a feed.

        The latter is None if the documents don't say anything about these days.
        """
        first = min((covered.start for covered, _ in self.documents), default=None)
        if first is None or first >= days.end:
            return [], None
        recorded = Days(max(days.start, first), days.end)
        missing = gaps(recorded, (covered for covered, _ in self.documents))
        no_statement = gaps(recorded, (covered for covered, feed in self.documents if not feed))
        return [f"data for {gap}" for gap in missing], no_statement != missing

    def _closing_balance(
        self, quarter: Quarter, held: set[str]
    ) -> tuple[str | None, list[Balance], bool]:
        """What balance is missing, which fail, and whether only a feed confirms one."""
        first = quarter.end
        if self.closed is not None and self.closed < quarter.end and self.last_transaction:
            # Nothing can follow the last transaction of a closed account.
            first = min(first, self.last_transaction + ONE_DAY)
        by_currency: dict[str, list[Balance]] = defaultdict(list)
        for entry in self.assertions:
            if first <= entry.date < quarter.next.end:
                by_currency[entry.amount.currency].append(entry)

        # An account holding nothing needs any one balance, e.g. of zero.
        needed = held or set(by_currency)
        absent = sorted(currency for currency in needed if currency not in by_currency)
        failed = []
        feed = False
        for currency in needed & set(by_currency):
            passing = [entry for entry in by_currency[currency] if not entry.diff_amount]
            if not passing:
                failed.append(min(by_currency[currency], key=lambda entry: entry.date))
            elif all(is_feed(entry) for entry in passing):
                feed = True
        if absent or not needed:
            currencies = f"{', '.join(absent)} " if absent else ""
            return f"{currencies}balance on or after {first}", failed, feed
        return None, failed, feed


def account_periods(
    entries: Iterable[Directive],
    today: datetime.date,
    uncategorized_accounts: Collection[str] | None = None,
) -> list[AccountPeriods]:
    """Each tracked account's status in each quarter that ended by ``today``.

    Every account has the same quarters, from the one in which the first was
    opened. Closed accounts are included. Accounts opened since the last quarter
    ended aren't.
    """
    entries = list(entries)
    accounts = {
        entry.account: _Account(entry.date)
        for entry in entries
        if isinstance(entry, Open) and entry.meta.get(UPTODATE_KEY)
    }
    for entry in entries:
        if isinstance(entry, Transaction):
            for name in {posting.account for posting in entry.postings} & accounts.keys():
                accounts[name].add_transaction(entry, uncategorized_accounts, name)
        elif isinstance(entry, Document):
            if days := covered_days(entry):
                for name, account in accounts.items():
                    if name == entry.account or name.startswith(entry.account + account_lib.sep):
                        account.documents.append((days, is_feed(entry)))
        elif isinstance(entry, Balance) and entry.account in accounts:
            accounts[entry.account].assertions.append(entry)
        elif isinstance(entry, Close) and entry.account in accounts:
            accounts[entry.account].closed = entry.date

    current = Quarter.of(today)
    accounts = {
        name: account for name, account in accounts.items() if account.opened < current.start
    }
    if not accounts:
        return []
    quarters = []
    quarter = Quarter.of(min(account.opened for account in accounts.values()))
    while quarter < current:
        quarters.append(quarter)
        quarter = quarter.next
    return [
        AccountPeriods(name, account.statuses(quarters))
        for name, account in sorted(accounts.items())
    ]
