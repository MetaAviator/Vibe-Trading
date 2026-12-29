# Three simulated pilots · offline owner review

From the repository root, use Python 3.12 and a new output directory.

```sh
python -BS -m maintenance.journal.examples.combined_pilots review
python -BS -m maintenance.journal.examples.combined_pilots review --verify
```

Open `review/index.html`. Verification rebuilds the expected records in memory and checks the frozen 460-file parent manifest and both new files. Compare the printed manifest SHA256 with the trusted run for the same commit. Keep the whole directory together. This owner report links to unredacted synthetic evidence.

## Reading trace.json

Resolve links against the matching directory in `roots`. JSON pointers use zero-based array offsets.

* `fills[execution]` joins the P3 market row in `index/market.json`, its statement and grant proof to eight [World Monitor](WORLD_MONITOR.md) scenarios at the same time and version. For each event open the scenario archive in `world`, follow body and release pointers, then the observation point inside that body. Report cutoffs are separate. Gaps remain visible.
* `stress.paths[path]` opens the [Kronos comparison](KRONOS_STRESS.md) record. Each step link starts at the first rule for that case. For step i and rule j, inspect `/estimates/i/CASE/checks/j` and `stress.cases[CASE].rules[j]`. These paths stress the core portfolio only. Public synthetic replay cannot establish model performance.
* Only Orbit T1–T3 have a `btc_template`. Follow that key in `btc[scenario].entries` to the [BTC ledger](BTC_RECONCILIATION.md), node receipts and block headers in raw, and node results in report. A missing result or unverified balance stays null. The mock ledger cannot establish exchange settlement on chain.

The original P3 net remains separate. No live feed, model inference, wallet or network service is required.
