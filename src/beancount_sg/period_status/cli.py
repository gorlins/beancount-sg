"""``bean-period-status``: list what to download next, without Fava.

    bean-period-status ledger.beancount
    bean-period-status ledger.beancount --since 2024-01-01

For each account tracked with ``fava-uptodate-indication`` metadata, it lists the
quarters missing data or a balance, then those covered only by a feed, which
still need a statement; see `beancount_sg.period_status`. Errors in the ledger,
such as failing balances, are reported, but don't stop the list.
"""

from __future__ import annotations

import argparse
import datetime
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path

from beancount import loader
from beancount.parser import printer

from . import AccountPeriods, account_periods


def downloads(accounts: Iterable[AccountPeriods], since: datetime.date) -> Iterator[str]:
    """The lines listing what to download, for quarters ending after ``since``."""
    missing: dict[str, list[str]] = {}
    unofficial: dict[str, list[str]] = {}
    for account in accounts:
        for quarter in account.quarters:
            if quarter.quarter.end <= since:
                continue
            if quarter.missing:
                line = f"{quarter.quarter}  {'; '.join(quarter.missing)}"
                missing.setdefault(account.account, []).append(line)
            elif quarter.unofficial:
                line = f"{quarter.quarter}  statement for {quarter.days}"
                unofficial.setdefault(account.account, []).append(line)
    for title, found in (
        ("Missing data or balances:", missing),
        ("Unofficial, without a statement:", unofficial),
    ):
        if found:
            yield title
            for name, lines in found.items():
                yield f"  {name}"
                yield from (f"    {line}" for line in lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="bean-period-status",
        description="List the data, balances and statements to download next, by quarter.",
    )
    parser.add_argument("ledger", type=Path, help="the Beancount ledger file")
    parser.add_argument(
        "-s",
        "--since",
        type=datetime.date.fromisoformat,
        default=datetime.date.min,
        help="skip quarters that ended before this date, YYYY-MM-DD (default: none)",
    )
    parser.add_argument(
        "-d",
        "--date",
        type=datetime.date.fromisoformat,
        default=datetime.date.today(),
        help="list quarters that ended before this date, YYYY-MM-DD (default: today)",
    )
    args = parser.parse_args(argv)
    if not args.ledger.is_file():
        parser.error(f"no such ledger: {args.ledger}")
    entries, errors, _ = loader.load_file(str(args.ledger))
    if errors:
        printer.print_errors(errors, file=sys.stderr)
    accounts = account_periods(entries, args.date)
    if not accounts:
        print("No tracked accounts: add fava-uptodate-indication: TRUE to their open directives.")
        return 0
    lines = list(downloads(accounts, args.since))
    print("\n".join(lines) if lines else "Nothing to download.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
