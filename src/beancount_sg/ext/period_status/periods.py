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

- **Balanced:** the nearest balance assertions on both sides of the period pass, and so
  do those that check a day in it. That's the last one dated by its first day, if
  any, and the next one dated after its last day, however much later, which there
  must be. They're looked up for each currency that each of the row's accounts
  holds, on the account or on a parent in the row. An assertion checks the total of
  everything before its date, so nothing between the two is missing except what
  cancels out. A row holding nothing needs any one assertion, e.g. of zero; an
  account closed at zero needs none.
- **Covered:** documents cover every day of it that the row was open. A row is an
  account that gets statements, so each period should have them.
- **Clean:** none of its transactions are flagged ``!`` or have an uncategorized
  posting.
- **Complete:** balanced, covered, and clean.

A later assertion can confirm several periods, so it doesn't show that each one's
statement is there; documents do.

**Documents.** A document covers the period in its ``period`` metadata, or that its
file is named for, e.g. ``2024-Q1.statement.pdf``; see `document_period`. Its date
doesn't matter, and one without a period is ignored. It can be on any of the row's
accounts, or a parent of the row:

    2024-04-01 document Assets:Bank:Checking "2024-Q1.statement.pdf"
      period: "2024-Q1"

**Unofficial.** A document or balance is from a statement unless its ``source``
metadata is something other than ``statement``, in which case it's from a feed. A
period is unofficial if feeds' documents cover days that statements
don't or, if no documents cover any of it, if the next assertion is a feed's.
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
from fava.util.date import ONE_DAY, DateRange, Interval, Quarter, dateranges

from beancount_sg.plugins.uptodate_subaccounts import META_KEY as UPTODATE_KEY

# The Open metadata key that says whether an account has a row of its own.
ROW_KEY = "period-status"

# An account with this component holds uncategorized postings, unless others are configured.
UNCATEGORIZED = "Uncategorized"

# The ``source`` of an official record.
STATEMENT = "statement"

REVIEW_FLAG = "!"

# The Document metadata key for the period it covers.
PERIOD_KEY = "period"

# A date or period at the start of a file name, or a range between two. What follows can't be
# more of one, so that a mistyped one (``2024-Q5``) isn't read as the year it starts with.
_FILE_PART = r"\d{4}(?:-(?:\d{2}-\d{2}|0[1-9]|1[0-2]|H[12]|Q[1-4]))?"
FILE_PERIOD = re.compile(rf"({_FILE_PART})( - {_FILE_PART})?(?![0-9A-Za-z]|-\d|-[HQW]\d| - \d)")

# A half-year, which Fava's time filter doesn't have.
HALF = re.compile(r"(\d{4})-H([12])")

# Reads a period in Fava's time filter syntax, or raises a ValueError.
ParsePeriod = Callable[[str], DateRange]

# The length of a period, as Fava knows it.
PERIOD: Interval = Quarter


def format_days(days: DateRange) -> str:
    """The days in Fava's time filter syntax: ``2024-Q1`` or ``2024-01-18 - 2024-02-17``."""
    if days == period_of(days.begin):
        return PERIOD.format_date(days.begin)
    if days.begin == days.end_inclusive:
        return f"{days.begin}"
    return f"{days.begin} - {days.end_inclusive}"


def period_of(date: datetime.date) -> DateRange:
    """The period the date is in."""
    return DateRange(PERIOD.get_prev(date), PERIOD.get_next(date))


class Status(enum.Enum):
    """An account's status in a period, from best to worst, if it was open."""

    COMPLETE = "complete"
    REVIEW = "review"  # balanced and covered, but not clean
    MISSING = "missing"  # no balance, or no document for part of it
    FAILING = "failing"  # a balance assertion fails
    NOT_OPEN = "not-open"


@dataclass(frozen=True)
class AccountPeriod:
    """An account's status in a period, and why."""

    period: DateRange
    status: Status
    # Covered or confirmed only by a feed, for at least part of the period.
    unofficial: bool = False
    # Balances and documents the ledger lacks.
    missing: tuple[str, ...] = ()
    # Balance assertions that fail.
    failing: tuple[str, ...] = ()
    # What needs review.
    review: tuple[str, ...] = ()
    # When its closing balance was confirmed, if that's after the next period.
    confirmed_later: datetime.date | None = None

    @property
    def reasons(self) -> list[str]:
        """Why the period isn't complete and official, worst first, and any late balance."""
        unofficial = ["unofficial: no statement covers all of it"] if self.unofficial else []
        return [
            *self.failing,
            *(f"missing {item}" for item in self.missing),
            *self.review,
            *unofficial,
            *([f"balance confirmed on {self.confirmed_later}"] if self.confirmed_later else []),
        ]


@dataclass(frozen=True)
class AccountPeriods:
    """A row's account, with its status in each period, oldest first."""

    account: str
    periods: tuple[AccountPeriod, ...]


def is_feed(entry: Directive) -> bool:
    """Whether a document or balance comes from a feed rather than a statement."""
    return str(entry.meta.get("source", STATEMENT)).strip().lower() != STATEMENT


def document_period(document: Document) -> str | None:
    """The period a document says it covers, in Fava's time filter syntax or a half-year.

    That's its ``period`` metadata, e.g. ``"2024-Q1"``, ``"2024-H1"``, ``"2024-03"`` or
    ``"2024-01-18 - 2024-02-17"``, or else the year, half-year, quarter, month or
    range that its file name starts with. A single date in a file name is the document's
    date. A year alone only counts if the document is dated in it or the next one, since
    a name can start with another number, e.g. ``1099.form.pdf``.
    """
    if PERIOD_KEY in document.meta:
        return str(document.meta[PERIOD_KEY])
    match = FILE_PERIOD.match(os.path.basename(document.filename))
    if not match:
        return None
    start, end = match.groups()
    if not end:
        if len(start) == len("2024-01-01"):
            return None
        if len(start) == len("2024") and document.date.year - int(start) not in (0, 1):
            return None
    return match[0]


def without_halves(text: str) -> str:
    """The period with any half-years as quarters, which Fava can read.

    ``2024-H1`` is ``2024-Q1 - 2024-Q2``, and in a range, the first or last of those.
    """
    first, dash, last = text.partition(" - ")
    first_half, last_half = HALF.fullmatch(first), HALF.fullmatch(last if dash else first)
    if first_half:
        first = f"{first_half[1]}-Q{2 * int(first_half[2]) - 1}"
    if last_half:
        dash, last = " - ", f"{last_half[1]}-Q{2 * int(last_half[2])}"
    return f"{first}{dash}{last}"


def covered_days(document: Document, parse_period: ParsePeriod) -> DateRange | None:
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
    try:
        return parse_period(without_halves(text))
    except ValueError as error:
        raise ValueError(f"not a period: {text!r}") from error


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


def gaps(days: DateRange, covered: Iterable[DateRange]) -> list[DateRange]:
    """The parts of ``days`` that none of the ``covered`` ranges include."""
    found = []
    start = days.begin
    for part in sorted(covered, key=lambda part: part.begin):
        if part.begin >= days.end:
            break
        if part.begin > start:
            found.append(DateRange(start, part.begin))
        start = max(start, part.end)
    if start < days.end:
        found.append(DateRange(start, days.end))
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


@dataclass
class _NearestBalances:
    """What the assertions nearest to a period say about it."""

    # The balances with no assertion after the period, if any.
    missing: str | None = None
    failing: list[Balance] = field(default_factory=list)
    # The latest of the dates that the closing balances are next asserted on.
    confirmed: datetime.date | None = None
    # Whether only a feed asserts one of those.
    feed: bool = False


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
        # The days documents cover, with whether they're from a feed.
        self.documents: list[tuple[DateRange, bool]] = []
        # Changes in each account's units by currency, uncategorized transactions and
        # flagged ones, by the first day of their period.
        self.changes: dict[datetime.date, dict[tuple[str, str], Decimal]] = defaultdict(
            lambda: defaultdict(Decimal)
        )
        self.uncategorized: dict[datetime.date, int] = defaultdict(int)
        self.flagged: dict[datetime.date, int] = defaultdict(int)
        self._checks_by_balance: dict[tuple[str, str], list[Balance]] = {}

    def add_transaction(
        self, entry: Transaction, uncategorized_accounts: Collection[str] | None
    ) -> None:
        period = PERIOD.get_prev(entry.date)
        own = [posting for posting in entry.postings if posting.account in self.members]
        for posting in own:
            key = (posting.account, posting.units.currency)
            self.changes[period][key] += posting.units.number
        self.last_transaction = max(entry.date, self.last_transaction or entry.date)
        if any(is_uncategorized(p.account, uncategorized_accounts) for p in entry.postings):
            self.uncategorized[period] += 1
        if REVIEW_FLAG in (entry.flag, *(posting.flag for posting in own)):
            self.flagged[period] += 1

    def statuses(self, periods: Iterable[DateRange]) -> tuple[AccountPeriod, ...]:
        """The row's status in each of the consecutive periods, from its first."""
        totals: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
        for changes in self.changes.values():
            for (account, currency), number in changes.items():
                totals[account][currency] += number
        for account, member in self.members.items():
            member.closed_at_zero = member.closed is not None and not any(totals[account].values())

        found = []
        for period in periods:
            opening = self._held()
            for (account, currency), number in self.changes.get(period.begin, {}).items():
                self.members[account].held[currency] += number
            found.append(self._status(period, opening))
        return tuple(found)

    def _status(self, period: DateRange, opening: set[tuple[str, str]]) -> AccountPeriod:
        if self.opened >= period.end or (
            self.closed is not None
            and self.closed <= period.begin
            and period.begin not in self.changes
        ):
            return AccountPeriod(period, Status.NOT_OPEN)

        missing, unofficial = self._coverage(_open_days(period, self.opened, self.closed))
        failing = [
            entry
            for entry in self.assertions
            if entry.diff_amount and period.begin < entry.date <= period.end
        ]
        balances = self._nearest_balances(period, opening)
        if balances.missing is not None:
            missing.append(balances.missing)
        failing += [entry for entry in balances.failing if entry not in failing]
        if unofficial is None:
            unofficial = balances.feed
        confirmed_later = None
        if balances.confirmed and balances.confirmed >= PERIOD.get_next(period.end):
            confirmed_later = balances.confirmed

        review = []
        if count := self.uncategorized.get(period.begin):
            review.append(f"{count} uncategorized transaction{'s' if count > 1 else ''}")
        if count := self.flagged.get(period.begin):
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
            None if failing or balances.missing else confirmed_later,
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

    def _coverage(self, days: DateRange) -> tuple[list[str], bool | None]:
        """What documents are missing, and whether part of it is only from a feed.

        The latter is None if no documents cover any of these days.
        """
        missing = gaps(days, (covered for covered, _ in self.documents))
        no_statement = gaps(days, (covered for covered, feed in self.documents if not feed))
        unofficial = None if missing == [days] else no_statement != missing
        return [f"document for {format_days(gap)}" for gap in missing], unofficial

    def _checks(self, name: str, currency: str) -> list[Balance]:
        """The assertions that check an account's balance in a currency.

        One on a parent does too, since it checks its subaccounts' total.
        """
        key = (name, currency)
        if key not in self._checks_by_balance:
            self._checks_by_balance[key] = [
                entry
                for entry in self.assertions
                if entry.amount.currency == currency and is_within(name, entry.account)
            ]
        return self._checks_by_balance[key]

    def _nearest_balances(
        self, period: DateRange, opening: set[tuple[str, str]]
    ) -> _NearestBalances:
        """The last assertions before the period and the next ones after it.

        They're looked up for each account and currency held at its start, in
        ``opening``, or its end.
        """
        first = period.end
        if self.closed is not None and self.closed < period.end and self.last_transaction:
            # Nothing can follow the last transaction of a closed account.
            first = min(first, self.last_transaction + ONE_DAY)

        closing = self._held()
        absent = []
        if not closing:
            # Accounts holding nothing need any one balance, e.g. of zero.
            upcoming = _on_nearest_date(self.assertions, min, lambda date: date >= first)
            closing = {(entry.account, entry.amount.currency) for entry in upcoming}
            if not closing and not all(member.closed_at_zero for member in self.members.values()):
                absent.append("")

        found = _NearestBalances()
        for name, currency in sorted(opening | closing):
            checks = self._checks(name, currency)
            nearest = _on_nearest_date(checks, max, lambda date: date <= period.begin)
            if (name, currency) in closing:
                after = _on_nearest_date(checks, min, lambda date: date >= first)
                if after:
                    found.confirmed = max(after[0].date, found.confirmed or after[0].date)
                    found.feed |= all(is_feed(entry) for entry in after)
                # Closing an account at zero confirms its balance too.
                elif name not in self.members or not self.members[name].closed_at_zero:
                    absent.append(self._label(name, currency))
                nearest += after
            found.failing += [
                entry for entry in nearest if entry.diff_amount and entry not in found.failing
            ]
        if absent:
            currencies = f"{', '.join(absent)} " if any(absent) else ""
            found.missing = f"{currencies}balance on or after {first}"
        return found

    def _held(self) -> set[tuple[str, str]]:
        """The accounts and currencies with a balance, at the end of the period reached so far."""
        return {
            (name, currency)
            for name, member in self.members.items()
            for currency, number in member.held.items()
            if number
        }


def _on_nearest_date(
    entries: Iterable[Balance],
    nearest: Callable[[Iterable[datetime.date]], datetime.date],
    is_candidate: Callable[[datetime.date], bool],
) -> list[Balance]:
    """The assertions on the first (``min``) or last (``max``) of the candidate dates."""
    candidates = [entry for entry in entries if is_candidate(entry.date)]
    if not candidates:
        return []
    date = nearest(entry.date for entry in candidates)
    return [entry for entry in candidates if entry.date == date]


def _open_days(period: DateRange, opened: datetime.date, closed: datetime.date | None) -> DateRange:
    """The part of the period an account was open.

    One closed the day it was opened, or on the period's first day, was open for that day.
    """
    begin = max(period.begin, opened)
    end = min(period.end, max(closed or period.end, begin + ONE_DAY))
    return DateRange(begin, end)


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
    current = PERIOD.get_prev(today)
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
                        row.documents.append((days, is_feed(entry)))
        elif isinstance(entry, Balance):
            # A row's own account might not be tracked itself.
            name = row_names.get(entry.account, entry.account)
            if name in rows:
                rows[name].assertions.append(entry)

    rows = {name: row for name, row in rows.items() if row.opened < current}
    if not rows:
        return []
    opened = min(row.opened for row in rows.values())
    periods = dateranges(opened, current, PERIOD, complete=True)
    return [AccountPeriods(name, row.statuses(periods)) for name, row in sorted(rows.items())]
