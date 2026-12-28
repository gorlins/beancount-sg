# Period Status

```beancount
2020-01-01 custom "fava-extension" "beancount_sg.ext.period_status"
```

Shows which quarters of each tracked account are complete, to see what still needs importing or
reviewing. It's computed from the ledger alone: nothing is locked, and a quarter's status changes
with its entries. [Update Status](update-status.md) shows each account's latest balance instead.

![Period Status report](images/period-status.png)

## Choosing accounts

The report has a row for each account that gets statements, rather than every asset and liability.
Add Fava's `fava-uptodate-indication` metadata to the account's `open` directive, as for
[Update Status](update-status.md#tracking-an-account):

```beancount
2020-01-01 open Assets:Bank:Checking USD
  fava-uptodate-indication: TRUE
```

- **Subaccounts share the row.** Everything under a tracked account is part of its row, whether
  tracked itself or not, e.g. each security under a brokerage account. To leave a subaccount out,
  set its `fava-uptodate-indication` to `FALSE`.
- **Currency subaccounts share their parent's row,** even if the parent isn't tracked:
  `Assets:Wise:EUR` and `Assets:Wise:USD`, holding those currencies, are one `Assets:Wise` row.
- **`period-status` metadata overrides this.** `TRUE` gives an account a row of its own, even if
  it's under a tracked one or isn't tracked, and `FALSE` doesn't. For example, for a bank whose
  accounts each get statements, tracked through `uptodate_subaccounts`:

  ```beancount
  plugin "beancount_sg.plugins.uptodate_subaccounts"

  2020-01-01 open Assets:Bank
    fava-uptodate-indication: TRUE
    period-status: FALSE                  ; Checking and Savings get rows instead
  2020-01-01 open Assets:Bank:Checking USD
  2020-01-01 open Assets:Bank:Savings USD
  ```

Quarters count from the row's first `open` date, so an account opened long before its first
transaction is missing balances for the quarters between. Closed accounts are listed too.

## The report

Each row has a cell per quarter, newest first:

- **Green (✓):** complete. Its closing balance is confirmed, no data is missing, and nothing needs
  review.
- **Amber (!):** complete, but with transactions flagged `!` (or whose posting to the account is),
  or with a posting to an uncategorized account.
- **Red (✗):** data or a balance is missing, or a balance assertion fails.
- **Grey:** the account wasn't open.
- **Dashed:** unofficial, covered at least partly by a feed such as Plaid with no statement.

Hover over a cell for the reasons, or click it for the account's transactions in that quarter. Only
quarters that have ended are shown. Statuses come from the whole ledger, whatever Fava's filters,
but the time filter picks which quarters are shown.

### Balances

A quarter's closing balance is confirmed by a passing `balance` assertion dated from the day after
the quarter ends until the end of the next quarter. Statements needn't end with the quarter: one
closing on April 17, asserted on April 18, confirms the first quarter.

- Every currency that the account, or a subaccount in its row, holds at the end of the quarter needs
  an assertion. One on the parent also works, since it checks its subaccounts' total.
- An account closed with nothing left in it needs no final assertion.
- A failing assertion makes the quarter it checks red, even if a later one passes.

### Data

By default, a confirmed closing balance is taken to mean that the quarter's data is there. To also
check for gaps, record what each imported file covers in a `document` directive on the account, or
on a parent account:

```beancount
2024-03-31 document Assets:Bank:Checking "documents/2024-03-31.statement.pdf"
  period-start: 2024-03-01
  period-end: 2024-03-31
  source: "statement"
```

Both dates are included in the period; `period_start` and `period_end` work too. From the first day
that an account's documents cover, days that none of them cover are missing data. Documents without
a period are ignored, and one on a subaccount covers only that subaccount.

### Unofficial quarters

A `source` other than `statement`, e.g. `plaid`, makes a document unofficial; without a `source`,
it counts as a statement. A quarter is unofficial if its documents cover it, but its statements
don't cover all of it.

Where no documents say, it goes by the closing balance: unofficial if the only passing assertions
have a `source` other than `statement`, or metadata starting with `plaid_`, as the importers of
[beancount-yapp](https://github.com/gorlins/beancount-yapp) add.

## Uncategorized accounts

Any account with an `Uncategorized` component counts, e.g. `Expenses:Uncategorized`. To use others
instead, list them; their subaccounts count too:

```beancount
2020-01-01 custom "fava-extension" "beancount_sg.ext.period_status" "{
  'uncategorized_accounts': ['Expenses:Unknown'],
}"
```

## What to download next

The `bean-period-status` command lists the quarters that are missing data or a balance, then the
unofficial ones, which still need a statement. It needs no Fava, and the ledger needn't enable the
extension:

```console
$ bean-period-status ledger.beancount --since 2024-01-01
Missing data or balances:
  Assets:Bank:Savings
    2024-Q4  USD balance on or after 2025-01-01
  Assets:Brokerage
    2024-Q2  USD in Cash balance on or after 2024-07-01
Unofficial, without a statement:
  Assets:Bank:Savings
    2024-Q1  statement for 2024-01-01 to 2024-03-31
    2024-Q2  statement for 2024-04-01 to 2024-06-30
    2024-Q3  statement for 2024-07-01 to 2024-09-30
```

`--since` skips quarters that ended before a date, and `--date` lists them as of another day than
today. Failing balances aren't downloads, so they're reported as the ledger's errors instead.
