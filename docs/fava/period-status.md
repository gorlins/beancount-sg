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

A period is **complete** if it's balanced, covered, and clean:

| | Means | From |
| --- | --- | --- |
| **Balanced** | The last balance assertion before it, any in it, and the next one after it all pass | `balance` directives |
| **Covered** | Its documents cover every day of it | `document` directives |
| **Clean** | Nothing in it is marked as needing a fix: no `!` flags or uncategorized postings | transactions |

Beancount can't tell whether a transaction is missing. A passing balance assertion is the evidence
that none is, since the total would be wrong (unless the missing ones cancel out). Documents are
the second check: an account on this page gets statements, so every period should have them.

Each cell shows the first of these that applies:

- **Grey:** the account wasn't open.
- **Red (✗), failing:** a balance assertion in the period, or the nearest one before or after it, fails,
  so the ledger is wrong.
- **Light red (?), missing:** no balance assertion follows the period, or part of it has no document.
  Nothing is known to be wrong, but there's something to add.
- **Amber (!), needs review:** balanced and covered, but not clean.
- **Green (✓), complete.**

A **dashed** cell of any color is [unofficial](#unofficial-periods): it relies on a feed such as
Plaid rather than statements.

### Balanced

Beancount checks a `balance` at the start of its day, against everything before it. A period is
balanced if:

1. **The next assertion after it passes,** however much later it is. For the first quarter, that's
   the first one dated April 1 or later. With none, the period is missing a balance.
2. **The last assertion before it passes,** if there is one. For the first quarter, that's the last
   one dated January 1 or earlier.
3. **Every assertion that checks a day in it passes.** For the first quarter, those are dated
   January 2 to April 1.

So statements needn't end with the period, and a quarter without an assertion of its own is still
balanced if those around it are. Hovering over it says when its balance was confirmed, if that's
after the next period. A failing assertion marks every period back to the assertion before it and on
to the one after it, since the error could be in any of them.

One assertion can confirm several periods, so it doesn't show that each one's statement was
imported. [Documents](#covered) do.

These are checked for each balance held: each currency in the account and in each subaccount in its
row. An assertion on the parent also works, since it checks its subaccounts' total. An account
holding nothing needs any one assertion, such as of zero, and an account closed with nothing left in
it needs none. If it's closed during the period with something left, any assertion after its last
transaction counts.

### Covered

A period is covered if `document` directives cover every day that the account was open in it. One
with no documents isn't covered, whatever the account has in other periods. A document says what
period it covers in either way:

```beancount
2024-04-01 document Assets:Bank:Checking "documents/2024-Q1.statement.pdf"

2024-04-18 document Liabilities:CreditCard "documents/statement.pdf"
  period: "2024-03-18 - 2024-04-17"
```

- **`period` metadata** takes any fixed period in the syntax of Fava's time filter: `"2024-Q1"`,
  `"2024-03"`, `"2024"`, or a range that includes both its dates. It can also be a half-year,
  `"2024-H1"` or `"2024-H2"`, which Fava's own time filter doesn't have. It must be quoted, since
  Beancount reads `2024-03` as a subtraction. The report lists any it can't read.
- **The file name,** without that metadata, if it starts with a year, a half-year, a quarter, a month,
  or a range between any of those or two dates, e.g. `2024.statement.pdf`, `2024-03.statement.pdf`,
  or `2024-01 - 2024-06.statement.pdf`. A single date is the document's date, not a period. A year
  alone only counts if the document is dated in that year or the next, since a name can start with
  another number, such as `1099.form.pdf`.

One document can cover several periods: a yearly statement covers all four quarters. Any document
named for a year does, even a tax form, so give one that isn't a statement a name that doesn't start
with the year.

A document without a period is ignored. One can be on the account, any subaccount in its row, or a
parent, since a row is what gets a single statement; give a subaccount with its own statements
[its own row](#choosing-accounts).

The document's own date doesn't matter. The day after the period, as above, is the date of the
balance it confirms.

### Unofficial periods

Each document and balance assertion is either from a **statement** or from a **feed**. It's from a
statement unless it has `source` metadata other than `"statement"`, e.g. `source: "plaid"` for data
downloaded from Plaid.

A period is unofficial if feeds' documents cover days that statements don't. If no documents cover
any of it, it's unofficial if only feeds' assertions balance it.

### Clean

Clean means there's nothing obvious left to fix, not that someone has checked every transaction. A
period isn't clean, and needs review, if any of the account's transactions in it:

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
  `Assets:Wise:EUR` and `Assets:Wise:USD`, each opened with only that currency, are one
  `Assets:Wise` row.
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

There's a row per account and a column per period, oldest to newest. A grid too wide to fit opens at
the latest period; scroll left for earlier ones. Hover over a cell for the reasons for its status,
or click it for the account's transactions in that period.

Each period's header has the color of the worst status among the accounts open in it, so it's only
green once all of them are complete, and each year's has that of the worst of its periods shown. From
worst to best, that's failing, missing, needs review, then complete, and dashed (unofficial) is worse
than not. Hover over a header for which accounts have that status.

The dot by an account is Fava's own up-to-date indicator for it, as on its account page. As there, it
doesn't include subaccounts.

Only periods that have ended are shown. Statuses come from the whole ledger, whatever Fava's
filters, but the time filter picks which periods are shown.
