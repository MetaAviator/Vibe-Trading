# Offline trade-date statement check

This synthetic exercise adds a third record to the [daily Flex pair](IBKR_FLEX.md). The separate JSON fixture is hand-entered. It is a project format, with no claim of native broker compatibility. No credentials, network access or customer data are needed.

Run from the repository root with Python 3.12 and new output directories.

```sh
python -BS -m maintenance.journal.examples.statement_trial trial
python -BS -m maintenance.journal.statement_review trial/matched/trades.xml trial/matched/fees.xml trial/matched/statement.json review
python -BS -m maintenance.journal.statement_review trial/matched/trades.xml trial/matched/fees.xml trial/matched/statement.json review --verify
```

Open review/index.html locally. The entire folder is private, including the HTML. Keep the inputs separately. Verification compares all output bytes to a fresh replay and never writes to the supplied review. It cannot authenticate the inputs. Retain trusted input hashes separately.

## What is compared

* Use two XML sections for the same account and day. The original Flex checks run first. A blocked parent review cannot release a CSV through this command.
* The statement uses schema trade-date-v1, one USD account and the same local date. Use decimal strings. Opening and closing snapshots require explicit zero holdings for every traded ticker. This profile excludes non-trade cash movements and tied execution seconds.
* List entries in execution order. Quantity is signed, positive on buys. Gross is signed cash before commission. Fee is positive for a cost and negative for a rebate. Net equals gross minus fee. Cash is the running account balance. Position is the running quantity for that symbol. Every field is compared exactly, including intermediate values.
* In trace.json follow each entry's ref into flex.rows to get one-based XML element ordinals and the upstream CSV line. The statement pointer uses a zero-based array offset. Deltas are observed minus recomputed. A missing row has no numeric delta. The embedded Flex verdict covers only the first two inputs. Only the outer verified field covers all three.

Exit 0 indicates agreement and produces the original normalized trades.csv for the existing FIFO reader. Exit 1 records differences and withholds that file. Exit 2 reports an invalid input, destination conflict or changed review. These are trade-date amounts. The check establishes neither settlement nor completeness if all sources share an omission.

## Reproduce a common omission

Open trial/omitted_pair/review/index.html. Both XML sections lose the same complete BBB round trip. They still agree with each other and end flat. The separate statement retains S002 and S005, exposing both missing trades and a USD -2.95 closing difference. Other examples cover equal and opposite fee errors, incorrect intermediate cash, missing holdings and previously blocked fees.
