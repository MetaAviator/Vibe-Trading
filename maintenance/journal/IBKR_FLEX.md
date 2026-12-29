# Read-only IBKR daily Flex review

This is a narrow, synthetic-tested import profile. No customer export has been validated. It reads two local files and never connects to a broker. Two report sections from the same broker cannot prove account completeness or settlement.

## Reproduce without an account

Run from the repository root using Python 3.12 and fresh directories.

```sh
python -BS -m maintenance.journal.examples.ibkr_trial trial
python -BS -m maintenance.journal.ibkr_flex review trial/matched/trades.xml trial/matched/commission.xml result
python -BS -m maintenance.journal.ibkr_flex verify result/fees.json EXPECTED_SHA256
```

Replace EXPECTED_SHA256 with the receipt_sha256 from the review, received through a trusted channel. Exit 0 means all rows matched, 1 means a blocked review, and 2 means invalid input or failed verification. A blocked review produces no normalized CSV. Invalid structure, duplicate IDs or mixed scopes stop before export.

The example keeps the five synthetic trades, prices, quantities and fees from synthetic_review_trades.csv. All executions are moved to one day and the fourth is shifted by one second to remove a tie. The detail order is reversed. Try the offset and missing directories for opposing one-cent errors and a missing detail.

## Supported profile

Use authorized local copies only. Two UTF-8 XML Activity Flex exports, each with one FlexStatement for the same account and day (YYYYMMDD). Select only Trades at execution level in one and UnbundledCommissionDetails in the other. Both need the account, USD currency, STK asset class, trade ID, plain uppercase ticker, side, signed quantity and local timestamp (YYYYMMDD;HHMMSS). No mixed instruments, cancellations, corrections, nonzero tax, multipliers other than one or ambiguous same-symbol seconds. Single long-only intraday round trips or multiple fully closed positions only. Assume zero opening holdings. Limit each file to 8 MB and 5,000 rows.

* [IBKR Trades](https://www.ibkrguides.com/reportingreference/reportguide/tradesfq.htm) defines trade identifiers, proceeds, commission and currency. Check signed proceeds against negative quantity times price.
* [IBKR Commission Details](https://www.ibkrguides.com/reportingreference/reportguide/commission%20detailsfq.htm) describes the daily breakdown. Check totalCommission against ibCommission and the sum of broker execution, broker clearing, third-party execution, third-party clearing, third-party regulatory and other charges. Do not add regulatory subcategories again.
* XML names follow the [ibflex type reference](https://github.com/csingley/ibflex/blob/master/ibflex/Types.py). Inspect generated XML for the exact required attributes. This profile assumes signed cash effects on both sides, negative for costs and positive for rebates. Missing charges must never be filled with zero. Confirm the actual sign, date format, transaction type and scope before relying on a new export.

## Review and transfer

Keep both XML files and the entire private directory local. Trace entries record both file digests, one-based XML record ordinals within each section, trade ID, signed fee differences and the normalized CSV line where available. Use the existing review_trades command on private/trades.csv to build a local report and independently verify FIFO. The normalized fee reverses the cash sign once.

Only fees.json is designed for limited disclosure. It retains exact fee amounts, row order, discrepancy state and sequential references. These can be identifying. Check permission before sharing. The recipient checks the digest, allowed fields and fee arithmetic. Identity, missing evidence and non-fee checks remain owner assertions. Resolve R numbers against private/trace.json locally. A digest does not authenticate the broker.
