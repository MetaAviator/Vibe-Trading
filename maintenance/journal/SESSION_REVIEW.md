# Synthetic session coverage for overnight review

This offline exercise checks the [overnight review](CARRY_REVIEW.md) against a separately pinned activity schedule. The calendar, hours and counts are artificial. They do not describe an exchange or certify an actual account.

## Reproduce

From the repository root, run Python 3.12 with fresh output folders.

```sh
python -BS -m maintenance.journal.examples.session_trial trial
python -BS -m maintenance.journal.session_review trial/matched/source review --expected-sha256 28bfb86b66612e14dddfdee35f1bbe1fc62ff7fa5a11768a2758d92622690e67
python -BS -m maintenance.journal.session_review trial/matched/source review --expected-sha256 28bfb86b66612e14dddfdee35f1bbe1fc62ff7fa5a11768a2758d92622690e67 --verify
```

Open review/index.html. Each calendar line identifies a date and its expected status. Follow an active date to its balances, then the FIFO links to the buy and sell rows. In trace.json each calendar pointer is relative to schedule.json. Active-day evidence follows the original overnight trace. Each quiet date includes its own statement digest and both boundary differences.

## Evidence contract

* Use an independently trusted digest of schedule.json. The example pin above applies only to this fixture. The file binds one account, inclusive start and end dates, every calendar day in sequence, one local open and close per session, and an integer count for each open day. At most 31 calendar days and at least two active days are supported. Times are local HHMMSS. The open is included and the close is excluded.
* A positive count requires active/YYYYMMDD with the original three files. An explicit zero requires quiet/YYYYMMDD.json with the same account, date, USD, an empty entries array, zero other_cash and complete opening and closing positions and cash. Both edges must equal the independently carried balances. Closed dates have null hours, no count and no submitted activity.
* The sample spreads the five existing synthetic executions over January 5, 7 and 9. January 6 and 8 carry both tickers without executions. January 7 closes early at 13:00 in this fixture. January 10 and 11 are closed.
* The count case adds a balanced extra pair. The original cash and holdings still reconcile. The pinned count detects two unexpected executions. Counts alone cannot detect a substitution that preserves the count and every compared field. A wrong or incomplete trusted schedule can also hide a gap.

Exit 0 releases the normalized CSV and FIFO results. Exit 1 records differences without either output. Exit 2 rejects an invalid input, digest, destination or modified replay. Keep all output private. Verification rereads inputs and compares every output byte without rewriting files. This check neither authenticates a source nor establishes settlement.
