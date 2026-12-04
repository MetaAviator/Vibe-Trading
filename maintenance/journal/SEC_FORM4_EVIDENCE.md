# SEC Form 4 披露时间收据

从本机保存的 SEC 公司申报索引选择一条 Form 4 或 4/A。先从[官方 submissions API](https://www.sec.gov/search-filings/edgar-application-programming-interfaces)保存原始 JSON、实际取得时间与 SHA256。复算时输入 CIK、申报编号和采集记录。命令仅访问本机文件。

[从原始申报正文复核逐笔记录](SEC_FORM4_SUBMISSION.md)可查看表 I 与表 II 的交易字段。

在仓库根目录用 Python 3.12 运行下面的合成例子：

```sh
python3.12 -S -m maintenance.journal.sec_form4_evidence \
  maintenance/journal/examples/sec_form4_submissions.json \
  --cik 420 --accession 0000000123-26-000001 \
  --retrieved-at 2026-01-07T00:45:00Z --as-of 2026-01-06T23:00:00Z
```

| 收据字段 | 含义 |
| --- | --- |
| `period_of_report` | 索引记录的申报期，逐笔交易日期须查申报正文 |
| `filing_date` | SEC 给出的申报日期 |
| `edgar_accepted_at` | SEC 索引里的受理时间，保留原偏移 |
| `first_public_at` | 首次公开时间，现有索引无此字段 |
| `retrieved_at` | 调用者记录的取得时间，须带明确 UTC 偏移 |

示例的截止时间早于记录的取得时间，因此 `retrieved_by_cutoff` 为 `false`。这个字段只比较记录的取得时间与查询截止点。SEC 受理与网页公开存在未确定的延迟。 [SEC 时间说明](https://www.sec.gov/about/webmaster-frequently-asked-questions)

命令只处理 `filings.recent`。每次复核一个 accession number，修订申报保留自己的编号。CIK 指索引归属主体，发行人与申报人仍以原申报正文为准。若有采集时单独登记的 SHA256，传入 `--expected-sha256` 检查原件。校验失败返回退出码 2。原始文件和私有研究收据保留本机。公开样例全部为合成数据。
