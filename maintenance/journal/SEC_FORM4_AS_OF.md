# 研究截止时可用的 Form 4 证据

做历史决策回放时，用此命令筛选单份归档。提供研究截止时间、采集时独立记录的原文件 SHA256，以及实际取得时间。两种时间都须带明确 UTC 偏移。命令仅用 Python 3.12 标准库，只处理本机文件。

先用合成完整申报演练。此例的研究截止比记录的取得时间早一微秒，输出 `retrieved_after_cutoff` 和 `evidence: null`。

```sh
python3.12 -BS -m maintenance.journal.sec_form4_as_of \
  maintenance/journal/examples/sec_form4_complete_submission.txt \
  --kind submission --cik 420 --accession 0000000123-26-000001 \
  --retrieved-at 2026-01-07T00:45:00Z --as-of 2026-01-07T08:44:59.999999+08:00 \
  --expected-sha256 b8a794f18f8700d5040c3ec41c56256871f38ace9a8e38518ce3f90c2fa0722f
```

把截止改为 `2026-01-07T08:45:00+08:00`，两个时间表示同一瞬间。命令会核对文件摘要、发行人和申报编号，状态变为 `available_from_capture`，`evidence` 包含三条合成交易及原件摘要。处理公司索引时用 `--kind index`，分别提供这份索引自己的取得时间与 SHA256。索引的时间不能用于替代原文的取得记录。

已记录实际下载地址时，可额外传入 `--retrieved-from`，为索引和完整申报分别提供各自的公开 HTTPS 地址。成功纳入时，收据分别保留实际下载地址和 SEC 规范地址。未纳入时 `evidence` 仍为空。

| 状态 | 提供给回放的内容 |
| --- | --- |
| `available_from_capture` | 取得时间早于或等于截止，并已用预记 SHA256 复核原件。返回对应的来源收据。 |
| `retrieved_after_cutoff` | 取得时间晚于截止。 |
| `retrieval_time_unknown` | 缺少取得时间。 |
| `source_digest_unknown` | 已记录截止前取得，缺少预记原件摘要。 |

后三种状态的 `evidence` 均为空，命令不打开原文件。正常排除返回 0。无效时间、摘要或原件核验失败返回 2，stdout 为空。下游只有在状态为 `available_from_capture` 时才消费收据。

取得时间来自调用者的采集记录。摘要确认文件身份，首次公开时间仍为未知。若要事后查阅已有的全部内容，可分别使用 [索引收据](SEC_FORM4_EVIDENCE.md) 和 [原文收据](SEC_FORM4_SUBMISSION.md)。
