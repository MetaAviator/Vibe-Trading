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

### 在标的历史打开逐笔收据

在「模拟交易 → 交易回放 → 判断历史」选择已保存的本地快照标的。先打开含索引代码的时间收据，再打开由 `maintenance.journal.sec_form4_submission` 生成的完整申报逐笔收据（两份 JSON 各最多 1 MiB）。界面核对发行人 CIK、申报编号、申报类型、申报日期与已知申报期，并展示原文表号、交易行号和脚注编号。行号按各表的交易记录计数。相同日期、代码和股数的两行会分别显示。原文链接与 SHA256 可用于重新复算。

两份收据只在当前页面打开。打开逐笔收据后可选择本机完整 TXT（最多 16 MiB），由浏览器比较文件字节的 SHA256。页面通过 HTTPS 或 localhost 使用浏览器的 SHA256 功能，文件留在设备上。要重新提取逐笔记录，用本机命令处理 TXT 并传入另记的 SHA256。收据中的原文取得记录、原始受理钟面值和首次公开时间各有独立含义。

索引或完整 TXT 来自公开镜像或存档时，可为对应的命令加上 `--retrieved-from` 和实际取得文件的 HTTPS 地址。地址需省略凭据、查询参数和片段。收据和页面单列调用者记录的取得地址，并保留 SEC 的标准来源链接。索引快照中的受理时间按原样展示。复核不同副本时，用 SEC 申报详情和原件交叉核对时间字段。

## 在标的历史打开收据

用上述命令输出 JSON。在「交易回放 → 判断历史」选择同代码的本地快照标的，从「SEC Form 4 披露参考」打开收据。收据最大 1 MiB，切换标的或离开页面后需重新打开。浏览器核对索引代码和时间字段，显示索引 CIK、申报编号、文件 SHA256、来源链接及取得记录。

页面需要原始索引中的 `tickers` 由 CLI 写入 `indexed_tickers`。无代码的旧收据仍可在命令行阅读。代码匹配依据是采集到的 SEC 索引，历史证券身份和逐笔日期须另行查证。页面里的截止时间来自收据自己的 `--as-of` 参数。

### 对照两份索引快照

打开时间收据后，展开「对照索引快照」，选择同一 CIK 和申报编号的第二份时间收据。页面并列保留取得地址、快照 SHA256、表单类型、申报日期、报告期和索引受理时间。受理时间用明确的时区偏移比较实际时刻，并报告差值。缺失值显示为无法比较，相同 SHA256 会提示引用了同一快照。

索引有分歧时，可打开完整申报的逐笔收据查看报头记录。对照区保留原值，首次公开时间仍由独立的公开证据决定。

### 从原始索引离线复算差异

接收方可用 Python 3.12 标准库核对两份本机索引及各自另行登记的 SHA256。提供同一个 CIK、申报编号与两次实际取得时间。可分别加上 `--left-retrieved-from`、`--right-retrieved-from` 记录取得地址，并用 `--as-of` 比较两次取得记录与同一截止点。

```sh
python3.12 -S -m maintenance.journal.sec_form4_index_compare index-a.json index-b.json \
  --cik 420 --accession 0000000123-26-000001 \
  --left-sha256 "$INDEX_A_SHA256" --right-sha256 "$INDEX_B_SHA256" \
  --left-retrieved-at 2026-01-07T00:45:00Z \
  --right-retrieved-at 2026-01-07T01:45:00Z
```

JSON 保留两份时间收据和各字段的 `match`、`conflict` 或 `missing` 状态。受理时间按实际时点比较，绝对差值以十进制微秒文本输出，任一侧缺值则为空。相同文件 SHA256 会标记 `same_snapshot`。成功复算的退出码为 0，字段分歧由 JSON 的 `status` 表示。原件校验失败时返回 2，标准输出无报告。

### 移交索引对照证据包

将两份原始快照与上一条命令生成的 `comparison.json` 打包。同一份原始字节和同一对照结果会生成逐字节一致的 ZIP。请随包另记 `bundle_sha256`，接收方用固定版本仓库中的命令核对整包并从原始索引独立复算。

```sh
python3.12 -S -m maintenance.journal.sec_form4_index_bundle build \
  index-a.json index-b.json comparison.json --output form4-evidence.zip
python3.12 -S -m maintenance.journal.sec_form4_index_bundle verify \
  form4-evidence.zip --expected-sha256 "$FORM4_ZIP_SHA256"
```

验证在本机直接读取 ZIP。包内仅含两个原始索引和一份对照报告，索引各最多 16 MiB，报告最多 64 MiB。结果包含整包摘要和复算的对照。原件、受理时间、来源和取得记录按各自含义保留。来源真实性与首次公开时间须用独立证据核对。
