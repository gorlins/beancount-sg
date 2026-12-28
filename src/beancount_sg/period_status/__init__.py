"""Which quarters of each account are complete, from the ledger alone.

**Rows.** There's a row for each account that gets statements, not for every
account. Accounts are tracked with Fava's ``fava-uptodate-indication`` metadata on
their ``open`` directive, as in the Update Status report, and:

- An account under a tracked one belongs to its row, tracked or not, e.g. every
  security under a brokerage account. One that sets the metadata to ``FALSE`` is
  left out, with its own subaccounts.
- An account named for its currency belongs to its parent's row, even if only the
  subaccounts are tracked, e.g. ``Assets:Wise:EUR`` and ``Assets:Wise:USD``.
- ``period-status`` metadata overrides this: ``TRUE`` gives an account a row of its
  own, and ``FALSE`` doesn't. If it's ``FALSE`` on a tracked parent, e.g. a bank,
  its tracked subaccounts have their own rows.

Each row has a status for each quarter:

- ``COMPLETE``: its closing balance is confirmed, no data is missing, and
  nothing in it needs review.
- ``REVIEW``: complete, but with uncategorized postings or ``!`` flags.
- ``INCOMPLETE``: data or a balance is missing, or a balance fails.
- ``NOT_OPEN``: the account wasn't open.

**Balances.** A balance assertion checks the balance at the start of its day, so
a quarter's closing balance is confirmed by a passing assertion from the day
after the quarter ends until the end of the next quarter. Statements needn't end
with the quarter: one closing on April 17 confirms everything up to then. Every
currency that each of the row's accounts holds at the quarter's end needs one, on
the account or on a parent in the row, which checks its subaccounts' total. An
account closed at zero needs no assertion after its last transaction. A failing assertion makes the
quarter it checks incomplete.

**Data.** Without more information, a confirmed balance is taken to mean that the
data is there. A ledger can also record what its imported files cover, with
``document`` directives that have ``period-start`` and ``period-end`` metadata
(both inclusive; ``period_start`` and ``period_end`` work too), on the account or
a parent (one on a subaccount covers only that):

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
from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass, field
from decimal import Decimal

from beancount.core import account as account_lib
from beancount.core.data import Balance, Close, Directive, Document, Open, Transaction

# The Open metadata key Fava uses to show an account's status.
UPTODATE_KEY = "fava-uptodate-indication"

# The Open metadata key that says whether an account has a row of its own.
ROW_KEY = "period-status"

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
    """A row's account, with its status in each quarter, oldest first."""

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


def merged(ranges: Iterable[Days]) -> list[Days]:
    """The days in any of the ranges, as separate ranges in order."""
    found: list[Days] = []
    for days in sorted(ranges):
        if found and days.start <= found[-1].end:
            found[-1] = Days(found[-1].start, max(found[-1].end, days.end))
        else:
            found.append(days)
    return found


def is_within(account: str, parent: str) -> bool:
    """Whether the account is ``parent`` or under it."""
    return account == parent or account.startswith(f"{parent}{account_lib.sep}")


def is_uncategorized(account: str, uncategorized_accounts: Collection[str] | None) -> bool:
    """Whether the account is one of those given, or under one.

    By default (None), it's any account with an ``Uncategorized`` component.
    """
    if uncategorized_accounts is None:
        return UNCATEGORIZED in account_lib.split(account)
    return any(is_within(account, parent) for parent in uncategorized_accounts)


@dataclass
class _Member:
    """What the ledger says about one of a row's accounts."""

    opened: datetime.date
    closed: datetime.date | None = None
    # Its balance in each currency, at the end of the quarter reached so far.
    held: dict[str, Decimal] = field(default_factory=lambda: defaultdict(Decimal))
    # Whether it was closed with nothing left in it.
    closed_at_zero: bool = False


class _Row:
    """What the ledger says about a row's accounts, together."""

    def __init__(self, name: str, members: dict[str, _Member]) -> None:
        self.name = name
        self.members = members
        self.opened = min(member.opened for member in members.values())
        closes = [member.closed for member in members.values()]
        self.closed = None if None in closes else max(closes)
        self.last_transaction: datetime.date | None = None
        self.assertions: list[Balance] = []
        # The days documents cover, with their account and whether they're from a feed.
        self.documents: list[tuple[str, Days, bool]] = []
        # Changes in each account's units by currency, uncategorized transactions and
        # flagged ones, by quarter.
        self.changes: dict[Quarter, dict[tuple[str, str], Decimal]] = defaultdict(
            lambda: defaultdict(Decimal)
        )
        self.uncategorized: dict[Quarter, int] = defaultdict(int)
        self.flagged: dict[Quarter, int] = defaultdict(int)

    def add_transaction(
        self, entry: Transaction, uncategorized_accounts: Collection[str] | None
    ) -> None:
        quarter = Quarter.of(entry.date)
        own = [posting for posting in entry.postings if posting.account in self.members]
        for posting in own:
            key = (posting.account, posting.units.currency)
            self.changes[quarter][key] += posting.units.number
        self.last_transaction = max(entry.date, self.last_transaction or entry.date)
        if any(is_uncategorized(p.account, uncategorized_accounts) for p in entry.postings):
            self.uncategorized[quarter] += 1
        if REVIEW_FLAG in (entry.flag, *(posting.flag for posting in own)):
            self.flagged[quarter] += 1

    def statuses(self, quarters: Iterable[Quarter]) -> tuple[QuarterStatus, ...]:
        """The row's status in each of the consecutive quarters, from its first."""
        totals: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
        for changes in self.changes.values():
            for (account, currency), number in changes.items():
                totals[account][currency] += number
        for account, member in self.members.items():
            member.closed_at_zero = member.closed is not None and not any(totals[account].values())

        found = []
        for quarter in quarters:
            for (account, currency), number in self.changes.get(quarter, {}).items():
                self.members[account].held[currency] += number
            found.append(self._status(quarter))
        return tuple(found)

    def _status(self, quarter: Quarter) -> QuarterStatus:
        if self.opened >= quarter.end or (
            self.closed is not None and self.closed <= quarter.start and quarter not in self.changes
        ):
            return QuarterStatus(quarter, Status.NOT_OPEN)
        days = _open_days(quarter, self.opened, self.closed)

        missing, unofficial = self._coverage(quarter)
        failing = [
            entry
            for entry in self.assertions
            if entry.diff_amount and quarter.start < entry.date <= quarter.end
        ]
        unconfirmed, failed, feed = self._closing_balance(quarter)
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
            unofficial,
            tuple(missing),
            tuple(
                self._failure(entry)
                for entry in sorted(failing, key=lambda entry: (entry.date, entry.account))
            ),
            tuple(review),
            days,
        )

    def _failure(self, entry: Balance) -> str:
        subaccount = self._relative(entry.account)
        of = f" of {subaccount}" if subaccount else ""
        return f"balance{of} on {entry.date} fails by {entry.diff_amount}"

    def _relative(self, account: str) -> str:
        """The account's name within the row, or empty for the row's own account."""
        return account[len(self.name) + 1 :]

    def _label(self, account: str, currency: str) -> str:
        """A balance's currency, and its subaccount unless that's named for the currency."""
        subaccount = self._relative(account)
        if not subaccount or account_lib.leaf(account) == currency:
            return currency
        return f"{currency} in {subaccount}"

    def _coverage(self, quarter: Quarter) -> tuple[list[str], bool | None]:
        """What data the documents miss, and whether part of it is only from a feed.

        The latter is None if the documents don't say anything about the quarter. An
        account goes by its own documents and its parents'.
        """
        missing: list[Days] = []
        unofficial = None
        for name, member in self.members.items():
            if member.opened >= quarter.end or (member.closed and member.closed <= quarter.start):
                continue
            documents = [
                (covered, feed)
                for account, covered, feed in self.documents
                if is_within(name, account)
            ]
            days = _open_days(quarter, member.opened, member.closed)
            first = min((covered.start for covered, _ in documents), default=None)
            if first is None or first >= days.end:
                continue
            recorded = Days(max(days.start, first), days.end)
            absent = gaps(recorded, (covered for covered, _ in documents))
            no_statement = gaps(recorded, (covered for covered, feed in documents if not feed))
            missing += absent
            unofficial = bool(unofficial) or no_statement != absent
        return [f"data for {gap}" for gap in merged(missing)], unofficial

    def _closing_balance(self, quarter: Quarter) -> tuple[str | None, list[Balance], bool]:
        """What balance is missing, which fail, and whether only a feed confirms one."""
        # An account closed at zero by the end of the next quarter needs no assertion.
        unsettled = {
            name: member
            for name, member in self.members.items()
            if not (member.closed_at_zero and member.closed < quarter.next.end)
        }
        if not unsettled:
            return None, [], False

        first = quarter.end
        if self.closed is not None and self.closed < quarter.end and self.last_transaction:
            # Nothing can follow the last transaction of a closed account.
            first = min(first, self.last_transaction + ONE_DAY)
        asserted = [entry for entry in self.assertions if first <= entry.date < quarter.next.end]

        # Accounts holding nothing need any one balance, e.g. of zero.
        needed = {
            (name, currency)
            for name, member in unsettled.items()
            for currency, number in member.held.items()
            if number
        } or {(entry.account, entry.amount.currency) for entry in asserted}
        absent = []
        failed: list[Balance] = []
        feed = False
        for name, currency in sorted(needed):
            # An assertion on a parent checks its subaccounts' total.
            checks = [
                entry
                for entry in asserted
                if entry.amount.currency == currency and is_within(name, entry.account)
            ]
            passing = [entry for entry in checks if not entry.diff_amount]
            if not checks:
                absent.append(self._label(name, currency))
            elif not passing:
                earliest = min(checks, key=lambda entry: entry.date)
                if earliest not in failed:
                    failed.append(earliest)
            elif all(is_feed(entry) for entry in passing):
                feed = True
        if absent or not needed:
            currencies = f"{', '.join(absent)} " if absent else ""
            return f"{currencies}balance on or after {first}", failed, feed
        return None, failed, feed


def _open_days(quarter: Quarter, opened: datetime.date, closed: datetime.date | None) -> Days:
    """The part of the quarter an account was open.

    One closed on the quarter's first day was open for that day.
    """
    end = min(quarter.end, max(closed or quarter.end, quarter.start + ONE_DAY))
    return Days(max(quarter.start, opened), end)


def row_accounts(entries: Iterable[Directive]) -> dict[str, str]:
    """The account whose row each account belongs to, for those in one.

    See the module's documentation for how rows are chosen.
    """
    opens: dict[str, Open] = {}
    currencies: dict[str, set[str]] = defaultdict(set)
    for entry in entries:
        if isinstance(entry, Open):
            opens[entry.account] = entry
            currencies[entry.account].update(entry.currencies or ())
        elif isinstance(entry, Transaction):
            for posting in entry.postings:
                currencies[posting.account].add(posting.units.currency)

    rows: dict[str, str | None] = {}
    # Parents sort before their subaccounts.
    for name in sorted(opens, key=account_lib.split):
        own_row = opens[name].meta.get(ROW_KEY)
        tracked = opens[name].meta.get(UPTODATE_KEY)
        parent_row = next((rows[parent] for parent in _parents(name) if parent in rows), None)
        if own_row:
            rows[name] = name
        elif own_row is None and tracked is not None and not tracked:
            rows[name] = None
        elif parent_row is not None:
            rows[name] = parent_row
        elif own_row is None and tracked:
            rows[name] = name
            parent = account_lib.parent(name)
            # E.g. Assets:Wise:EUR belongs to Assets:Wise, unless that says it isn't a row.
            if (
                account_lib.leaf(name) in currencies[name]
                and account_lib.parent(parent)
                and (parent not in opens or opens[parent].meta.get(ROW_KEY) is None)
            ):
                rows[name] = parent
        else:
            rows[name] = None
    return {name: row for name, row in rows.items() if row is not None}


def _parents(account: str) -> Iterator[str]:
    """The account's parents, nearest first."""
    while account := account_lib.parent(account) or "":
        yield account


def account_periods(
    entries: Iterable[Directive],
    today: datetime.date,
    uncategorized_accounts: Collection[str] | None = None,
) -> list[AccountPeriods]:
    """Each row's status in each quarter that ended by ``today``, by account name.

    Every row has the same quarters, from the one in which the first account was
    opened. Closed accounts are included. Accounts opened since the last quarter
    ended aren't.
    """
    entries = list(entries)
    current = Quarter.of(today)
    row_names = row_accounts(entries)
    closes = {entry.account: entry.date for entry in entries if isinstance(entry, Close)}
    members: dict[str, dict[str, _Member]] = defaultdict(dict)
    for entry in entries:
        if isinstance(entry, Open) and entry.account in row_names:
            member = _Member(entry.date, closes.get(entry.account))
            members[row_names[entry.account]][entry.account] = member
    rows = {name: _Row(name, accounts) for name, accounts in members.items()}

    for entry in entries:
        if isinstance(entry, Transaction):
            for name in {row_names.get(posting.account) for posting in entry.postings} - {None}:
                rows[name].add_transaction(entry, uncategorized_accounts)
        elif isinstance(entry, Document):
            if days := covered_days(entry):
                for name, row in rows.items():
                    if entry.account in row.members or is_within(name, entry.account):
                        row.documents.append((entry.account, days, is_feed(entry)))
        elif isinstance(entry, Balance):
            # A row's own account might not be tracked itself.
            name = row_names.get(entry.account, entry.account)
            if name in rows:
                rows[name].assertions.append(entry)

    rows = {name: row for name, row in rows.items() if row.opened < current.start}
    if not rows:
        return []
    quarters = []
    quarter = Quarter.of(min(row.opened for row in rows.values()))
    while quarter < current:
        quarters.append(quarter)
        quarter = quarter.next
    return [AccountPeriods(name, row.statuses(quarters)) for name, row in sorted(rows.items())]
