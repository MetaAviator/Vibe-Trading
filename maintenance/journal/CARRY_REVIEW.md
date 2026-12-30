# Overnight cash, positions and partial exits

This offline synthetic exercise uses the [same daily statement fields](STATEMENT_REVIEW.md) and [paired Flex rows](IBKR_FLEX.md). The single-day commands still require flat positions at both ends of the day. The window command checks flat positions at the outer edges and carries every quantity and the running cash across intermediate days.

## Replay

Run from the repository root with Python 3.12 and fresh output directories.

```sh
python -BS -m maintenance.journal.examples.carry_trial trial
python -BS -m maintenance.journal.carry_review trial/matched/source review --days 20260105 20260106 20260107
python -BS -m maintenance.journal.carry_review trial/matched/source review --days 20260105 20260106 20260107 --verify
```

Open review/index.html. Follow both ends of a FIFO pairing to the trade and commission ordinals for that day. In trace.json the day and ref together identify the Flex row, the zero-based statement pointer locates the separate entry and window_line gives the one-based CSV line, including the header. Keep the whole output private.

The five synthetic executions retain their amounts and costs. The first day buys two AAA and one BBB. The second day sells one AAA. The third day closes both remaining positions. The AAA purchase fee is divided between the two exits in proportion to their quantities. The trace stores exact rational fees and net results, plus individually rounded cents for display. Only the exact sum is compared to cash.

## Limits and failure states

* Supply an independently selected, increasing list of 2–31 active dates. Each YYYYMMDD folder must contain exactly trades.xml, fees.xml and statement.json. Every date must have activity. The tool cannot discover an omitted date absent from both the list and the evidence. It does not validate a market calendar.
* Use one account, USD equity fills, unique execution IDs across the window, distinct execution seconds within each day, at most 5,000 executions and files up to 8 MB each. List every traded ticker in every opening and closing snapshot, even when unchanged or zero. Non-trade flows and short sales are unsupported.
* An observed balance minus the running reconstruction gives each boundary delta. Recompute both edges independently so matching mistakes on adjacent days cannot cancel. Never use a new statement opening to reset a running balance.
* Exit 0 means agreement. Exit 1 withholds FIFO and CSV and records discrepancies. Exit 2 indicates invalid input, an incomplete window, an output conflict or a replay mismatch. Verification compares a fresh calculation with the existing files without writing to them. It cannot authenticate the supplied evidence.

The fixtures model trade dates only. They establish no actual broker compatibility, settlement, buying power or customer holdings.
