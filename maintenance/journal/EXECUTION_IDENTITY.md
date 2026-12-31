# Verify individual execution identities offline

Start with the [session review](SESSION_REVIEW.md) inputs and a separate JSON manifest. Obtain the schedule and manifest SHA256 values through an independent trusted channel. Use a new output directory.

```sh
python -BS -m maintenance.journal.examples.identity_trial trial
python -BS -m maintenance.journal.execution_identity trial/matched/source trial/matched/manifest.json review --schedule-sha256 28bfb86b66612e14dddfdee35f1bbe1fc62ff7fa5a11768a2758d92622690e67 --manifest-sha256 c0f133ae722be76733f983bb8a13589b269e8db8d560a66a42c54b4e5266150f
```

The manifest binds the account, schedule digest, execution ID, local timestamp, symbol, signed quantity, gross cash and signed fee. Numeric values are compared exactly. Both duplicate observations retain their source pointers, and a moved trade retains the expected and observed dates. After identity checks pass, the session review reconciles the observed statement with both Flex sections and the rolling cash and stock balances. The new command keeps the original entry points available.

Open index.html and trace.json locally. Exit 0 releases the normalized CSV. Exit 1 records identity or inherited reconciliation differences and withholds the CSV and FIFO. Exit 2 means invalid evidence, output conflict or changed replay. Repeat with --verify to compare the files read-only. A pinned manifest can still contain upstream errors. The trial uses hand-authored synthetic evidence.
