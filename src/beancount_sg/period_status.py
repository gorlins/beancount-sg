"""Which periods of each account are complete, from the ledger alone.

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

**Periods.** A calendar quarter, for now. Everything below follows from the
ledger's directives; nothing else is known about a period:

- **Balanced:** each currency that each of the row's accounts holds at the period's
  end has a passing balance assertion dated in the *next* period (from its first day
  to its last), on the account or on a parent in the row, and no assertion that
  checks a day in the period fails. An assertion checks the total of everything
  before its date, so this confirms the closing balance, and that nothing up to it
  is missing except what cancels out. A row holding nothing needs any one
  assertion, e.g. of zero; an account closed at zero needs none.
- **Covered:** no gaps in its documents' periods, from the first day any of them
  covers. Beancount can't tell whether transactions are missing, so this is only
  checked for accounts with documents that say what period they cover.
- **Reviewed:** none of its transactions are flagged ``!`` or have an uncategorized
  posting.
- **Complete:** balanced, covered and reviewed.

The balance before the period needn't be confirmed: if it isn't, that shows on the
period before. An assertion after the next period doesn't count, or the latest
one would hide every missing statement before it.

**Documents.** A document covers the period in its ``period`` metadata, or that its
file is named for, e.g. ``2024-Q1.statement.pdf``; see `document_period`. Its date
doesn't matter. It applies to its account and that account's subaccounts:

    2024-04-01 document Assets:Bank:Checking "2024-Q1.statement.pdf"
      period: "2024-Q1"

**Unofficial.** A document or balance is from a statement unless its ``source``
metadata is something other than ``statement``, e.g. ``plaid``, or, without a
``source``, it has ``plaid_`` metadata, as beancount-yapp's importers add. Those are
from a feed. A period is unofficial if statements alone don't cover all that its
documents do or, without documents, if only feeds' assertions balance it.
"""

from __future__ import annotations

import datetime
import enum
import os
import re
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Iterator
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

# The Document metadata key for the period it covers.
PERIOD_KEY = "period"

# A period at the start of a file name: a range of dates, a quarter or a month.
FILE_PERIOD = re.compile(
    r"(\d{4}-\d{2}-\d{2} - \d{4}-\d{2}-\d{2}|\d{4}-(Q[1-4]|(0[1-9]|1[0-2])(?!-\d)))(?![0-9A-Za-z])"
)

# Reads a period in Fava's time filter syntax, as its first day and the day after
# its last, or raises a ValueError.
ParsePeriod = Callable[[str], tuple[datetime.date, datetime.date]]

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
class Period:
    """A calendar quarter, with ``number`` from 1 to 4.

    The rest of the module only relies on ``of``, ``start``, ``end``, ``next``,
    order, and ``str`` in Fava's time filter syntax, whatever the period's length.
    """

    year: int
    number: int

    @classmethod
    def of(cls, date: datetime.date) -> Period:
        return cls(date.year, (date.month + 2) // 3)

    @property
    def start(self) -> datetime.date:
        return datetime.date(self.year, 3 * self.number - 2, 1)

    @property
    def end(self) -> datetime.date:
        """The first day after the period."""
        return self.next.start

    @property
    def next(self) -> Period:
        if self.number == 4:
            return Period(self.year + 1, 1)
        return Period(self.year, self.number + 1)

    def __str__(self) -> str:
        """As in Fava's time filter, e.g. ``2024-Q1``."""
        return f"{self.year}-Q{self.number}"


class Status(enum.Enum):
    COMPLETE = "complete"
    REVIEW = "review"  # balanced and covered, but not reviewed
    MISSING = "missing"  # no balance, or a gap between documents
    FAILING = "failing"  # a balance assertion fails
    NOT_OPEN = "not-open"


@dataclass(frozen=True)
class AccountPeriod:
    """An account's status in a period, and why."""

    period: Period
    status: Status
    # Covered or confirmed only by a feed, for at least part of the period.
    unofficial: bool = False
    # Balances and data the ledger lacks.
    missing: tuple[str, ...] = ()
    # Balance assertions that fail.
    failing: tuple[str, ...] = ()
    # What needs review.
    review: tuple[str, ...] = ()

    @property
    def reasons(self) -> list[str]:
        """Why the period isn't complete and official, worst first."""
        unofficial = ["unofficial: no statement covers all of it"] if self.unofficial else []
        return [
            *self.failing,
            *(f"missing {item}" for item in self.missing),
            *self.review,
            *unofficial,
        ]


@dataclass(frozen=True)
class AccountPeriods:
    """A row's account, with its status in each period, oldest first."""

    account: str
    periods: tuple[AccountPeriod, ...]


def is_feed(entry: Directive) -> bool:
    """Whether a document or balance comes from a feed rather than a statement."""
    source = entry.meta.get("source")
    if source is not None:
        return str(source).strip().lower() != STATEMENT
    return any(key.startswith(FEED_META_PREFIX) for key in entry.meta)


def document_period(document: Document) -> str | None:
    """The period a document says it covers, in Fava's time filter syntax.

    That's its ``period`` metadata, e.g. ``"2024-Q1"``, ``"2024-03"`` or
    ``"2024-01-18 - 2024-02-17"``, or else the quarter, month or range of dates that
    its file name starts with. A single date in a file name is the document's date,
    and a year alone is too often something else, such as a tax form.
    """
    if PERIOD_KEY in document.meta:
        return str(document.meta[PERIOD_KEY])
    match = FILE_PERIOD.match(os.path.basename(document.filename))
    return match[0] if match else None


def covered_days(document: Document, parse_period: ParsePeriod) -> Days | None:
    """The days a document says it covers, or None if it doesn't say.

    Raises:
        ValueError: if its ``period`` metadata isn't a period. Metadata must be
            quoted: Beancount reads an unquoted ``2024-01`` as a subtraction.
    """
    text = document_period(document)
    if text is None:
        return None
    if PERIOD_KEY in document.meta and not isinstance(document.meta[PERIOD_KEY], str):
        raise ValueError(f'period must be quoted, e.g. "2024-Q1"; got {text}')
    # Fava also reads periods relative to today, such as "month".
    if not text[:1].isdigit() and not text.startswith("FY"):
        raise ValueError(f"not a period: {text!r}")
    return Days(*parse_period(text))


def document_errors(entries: Iterable[Directive], parse_period: ParsePeriod) -> list[str]:
    """What's wrong with the ``period`` metadata of documents, which are then ignored."""
    errors = []
    for entry in entries:
        if isinstance(entry, Document) and PERIOD_KEY in entry.meta:
            try:
                covered_days(entry, parse_period)
            except ValueError as error:
                errors.append(f"{entry.date} document {entry.account}: {error}")
    return errors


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
    # Its balance in each currency, at the end of the period reached so far.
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
        # flagged ones, by period.
        self.changes: dict[Period, dict[tuple[str, str], Decimal]] = defaultdict(
            lambda: defaultdict(Decimal)
        )
        self.uncategorized: dict[Period, int] = defaultdict(int)
        self.flagged: dict[Period, int] = defaultdict(int)

    def add_transaction(
        self, entry: Transaction, uncategorized_accounts: Collection[str] | None
    ) -> None:
        period = Period.of(entry.date)
        own = [posting for posting in entry.postings if posting.account in self.members]
        for posting in own:
            key = (posting.account, posting.units.currency)
            self.changes[period][key] += posting.units.number
        self.last_transaction = max(entry.date, self.last_transaction or entry.date)
        if any(is_uncategorized(p.account, uncategorized_accounts) for p in entry.postings):
            self.uncategorized[period] += 1
        if REVIEW_FLAG in (entry.flag, *(posting.flag for posting in own)):
            self.flagged[period] += 1

    def statuses(self, periods: Iterable[Period]) -> tuple[AccountPeriod, ...]:
        """The row's status in each of the consecutive periods, from its first."""
        totals: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
        for changes in self.changes.values():
            for (account, currency), number in changes.items():
                totals[account][currency] += number
        for account, member in self.members.items():
            member.closed_at_zero = member.closed is not None and not any(totals[account].values())

        found = []
        for period in periods:
            for (account, currency), number in self.changes.get(period, {}).items():
                self.members[account].held[currency] += number
            found.append(self._status(period))
        return tuple(found)

    def _status(self, period: Period) -> AccountPeriod:
        if self.opened >= period.end or (
            self.closed is not None and self.closed <= period.start and period not in self.changes
        ):
            return AccountPeriod(period, Status.NOT_OPEN)

        missing, unofficial = self._coverage(period)
        failing = [
            entry
            for entry in self.assertions
            if entry.diff_amount and period.start < entry.date <= period.end
        ]
        unconfirmed, failed, feed = self._closing_balance(period)
        if unconfirmed is not None:
            missing.append(unconfirmed)
        failing += [entry for entry in failed if entry not in failing]
        if unofficial is None:
            unofficial = feed

        review = []
        if count := self.uncategorized.get(period):
            review.append(f"{count} uncategorized transaction{'s' if count > 1 else ''}")
        if count := self.flagged.get(period):
            review.append(f"{count} transaction{'s' if count > 1 else ''} flagged {REVIEW_FLAG}")

        if failing:
            status = Status.FAILING
        elif missing:
            status = Status.MISSING
        elif review:
            status = Status.REVIEW
        else:
            status = Status.COMPLETE
        return AccountPeriod(
            period,
            status,
            unofficial,
            tuple(missing),
            tuple(
                self._failure(entry)
                for entry in sorted(failing, key=lambda entry: (entry.date, entry.account))
            ),
            tuple(review),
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

    def _coverage(self, period: Period) -> tuple[list[str], bool | None]:
        """What data the documents miss, and whether part of it is only from a feed.

        The latter is None if the documents don't say anything about the period. An
        account goes by its own documents and its parents'.
        """
        missing: list[Days] = []
        unofficial = None
        for name, member in self.members.items():
            if member.opened >= period.end or (member.closed and member.closed <= period.start):
                continue
            documents = [
                (covered, feed)
                for account, covered, feed in self.documents
                if is_within(name, account)
            ]
            days = _open_days(period, member.opened, member.closed)
            first = min((covered.start for covered, _ in documents), default=None)
            if first is None or first >= days.end:
                continue
            recorded = Days(max(days.start, first), days.end)
            absent = gaps(recorded, (covered for covered, _ in documents))
            no_statement = gaps(recorded, (covered for covered, feed in documents if not feed))
            missing += absent
            unofficial = bool(unofficial) or no_statement != absent
        return [f"data for {gap}" for gap in merged(missing)], unofficial

    def _closing_balance(self, period: Period) -> tuple[str | None, list[Balance], bool]:
        """What balance is missing, which fail, and whether only a feed confirms one."""
        # An account closed at zero by the end of the next period needs no assertion.
        unsettled = {
            name: member
            for name, member in self.members.items()
            if not (member.closed_at_zero and member.closed < period.next.end)
        }
        if not unsettled:
            return None, [], False

        first = period.end
        if self.closed is not None and self.closed < period.end and self.last_transaction:
            # Nothing can follow the last transaction of a closed account.
            first = min(first, self.last_transaction + ONE_DAY)
        asserted = [entry for entry in self.assertions if first <= entry.date < period.next.end]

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


def _open_days(period: Period, opened: datetime.date, closed: datetime.date | None) -> Days:
    """The part of the period an account was open.

    One closed on the period's first day was open for that day.
    """
    end = min(period.end, max(closed or period.end, period.start + ONE_DAY))
    return Days(max(period.start, opened), end)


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
    parse_period: ParsePeriod,
    uncategorized_accounts: Collection[str] | None = None,
) -> list[AccountPeriods]:
    """Each row's status in each period that ended by ``today``, by account name.

    Every row has the same periods, from the one in which the first account was
    opened. Closed accounts are included. Accounts opened since the last period
    ended aren't. Documents whose period can't be read are ignored; see
    `document_errors`.
    """
    entries = list(entries)
    current = Period.of(today)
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
            try:
                days = covered_days(entry, parse_period)
            except ValueError:
                continue
            if days:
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
    periods = []
    period = Period.of(min(row.opened for row in rows.values()))
    while period < current:
        periods.append(period)
        period = period.next
    return [AccountPeriods(name, row.statuses(periods)) for name, row in sorted(rows.items())]
