# Period Status

```beancount
2020-01-01 custom "fava-extension" "beancount_sg.ext.period_status"
```

Shows which periods of each tracked account are complete, to see what still needs importing or
reviewing. [Update Status](update-status.md) shows each account's latest balance instead.

![Period Status report](images/period-status.png)

## What the statuses mean

A **period** is a calendar quarter. Everything about it is worked out from the ledger's directives:
nothing is locked or stored, and a period's status changes with its entries.

A period is **complete** if it's balanced, covered, and reviewed:

| | Means | From |
| --- | --- | --- |
| **Balanced** | Its closing balance is confirmed | `balance` directives |
| **Covered** | There are no gaps between its documents, for accounts that have any with a period | `document` directives |
| **Reviewed** | None of its transactions are flagged `!` or uncategorized | transactions |

Beancount can't tell whether a transaction is missing. A passing balance assertion is the evidence
that none is, since the total would be wrong (unless the missing ones cancel out). Documents are an
optional second check.

Each cell shows the first of these that applies:

- **Grey:** the account wasn't open.
- **Red (✗), failing:** a balance assertion that checks the period fails, so the ledger is wrong.
- **Light red (?), missing:** no balance assertion confirms the period, or its documents have a gap.
  Nothing is known to be wrong, but there's something to import.
- **Amber (!), needs review:** balanced and covered, but not reviewed.
- **Green (✓), complete.**

A **dashed** cell of any color is [unofficial](#unofficial-periods): it relies on a feed such as
Plaid rather than statements.

### Balanced

Beancount checks a `balance` at the start of its day, against everything before it. A period is
balanced if:

1. **Each balance held at its end has a passing assertion dated in the next period,** from that
   period's first day to its last. For the first quarter, that's April 1 to June 30. Statements
   needn't end with the period: one that closes on April 17, asserted on April 18, confirms the
   first quarter. With no assertion then, the period is missing a balance; if there are some but
   they all fail, it's failing.
2. **No assertion that checks a day in the period fails,** even if a later one passes. For the first
   quarter, those are dated January 2 to April 1.

An assertion after the next period doesn't count. It would also confirm the total, but then the
latest balance would hide every missing statement before it.

The balance before the period needn't be confirmed. If it isn't, that shows on the period before, so
one missing statement marks one period.

"Each balance held" is each currency in the account and in each subaccount in its row. An assertion
on the parent also works, since it checks its subaccounts' total. An account holding nothing needs
any one assertion, such as of zero, and an account closed with nothing left in it needs none. If
it's closed during the period with something left, any assertion after its last transaction counts.

### Covered

This is only checked for accounts with `document` directives that say what period they cover, in
either way:

```beancount
2024-04-01 document Assets:Bank:Checking "documents/2024-Q1.statement.pdf"

2024-04-18 document Liabilities:CreditCard "documents/statement.pdf"
  period: "2024-03-18 - 2024-04-17"
```

- **`period` metadata** takes any fixed period in the syntax of Fava's time filter: `"2024-Q1"`,
  `"2024-03"`, `"2024"`, or a range that includes both its dates. It must be quoted, since Beancount
  reads `2024-03` as a subtraction. The report lists any it can't read.
- **The file name,** without that metadata, if it starts with a quarter, a month, or a range of
  dates, e.g. `2024-03.statement.pdf`. A single date is the document's date, not a period, and a
  year alone needs metadata, since `2024.1099.pdf` isn't a year's statement.

From the first day that an account's documents cover, days that none of them cover are a gap.
Earlier days are left to the balance, so you can start recording documents at any time. A document on a
parent covers its subaccounts too.

The document's own date doesn't matter. The day after the period, as above, is the date of the
balance it confirms.

### Unofficial periods

Each document and balance assertion is either from a **statement** or from a **feed**:

- With `source` metadata, it's from a statement if that's `"statement"`, and from a feed if it's
  anything else, e.g. `"plaid"`.
- Without it, a directive with metadata starting with `plaid_` is from a feed, as the importers of
  [beancount-yapp](https://github.com/gorlins/beancount-yapp) add. Any other is from a statement.

A period is unofficial if its documents cover days that its statements don't. If it has no documents
with a period, it's unofficial if only feeds' assertions balance it.

### Reviewed

A period needs review if any of the account's transactions in it:

- is flagged `!`, or its posting to the account is
- has a posting to an account with an `Uncategorized` component, e.g. `Expenses:Uncategorized`

To use other accounts for uncategorized postings instead, list them; their subaccounts count too:

```beancount
2020-01-01 custom "fava-extension" "beancount_sg.ext.period_status" "{
  'uncategorized_accounts': ['Expenses:Unknown'],
}"
```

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

Periods count from the row's first `open` date, so an account opened long before its first
transaction is missing balances for the periods between. Closed accounts are listed too.

## The report

There's a row per account and a column per period, newest first. Hover over a cell for the reasons
for its status, or click it for the account's transactions in that period.

Only periods that have ended are shown. Statuses come from the whole ledger, whatever Fava's
filters, but the time filter picks which periods are shown.
