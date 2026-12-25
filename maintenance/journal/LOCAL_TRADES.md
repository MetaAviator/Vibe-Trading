# 用本地成交 CSV 生成复盘报告

在仓库根目录运行。先用 Python 3.12 标准库做 [CSV 预检](#csv-预检)，生成完整复盘报告需要完成 [Journal Lab 安装](INSTALL.md)。分析和输出留在本机，无需模型、行情订阅或券商连接。

## CSV 预检

在表格软件修改文件之前保留原始导出。用仓库的合成样例先检查命令。

```sh
python3.12 -BS -m maintenance.journal.preflight_trades maintenance/journal/examples/synthetic_review_trades.csv
```

Windows PowerShell 可把 `python3.12` 换成 `py -3.12`。命令接受逗号分隔的 UTF-8 文件，可含 BOM。退出码 0 和 `status: ready` 表示文件符合本地成交格式及持仓检查。此项检查不证明费用完整、证券身份或账户结单正确。退出码 2 表示受阻。预检会按源文件行报告可读取记录的问题。CSV 语法无法继续解析时会给出中止位置。成交行有问题时，持仓标为 `not_evaluated`，避免用残缺的成交算持仓。

源文件使用其他列名时，用 `--map 列映射.json` 明确指定九个字段。键是 [输入合同](CONTRACT.md) 的规范名，值是源文件中的完整列名，每列只能被映射一次。下例为模拟列名，可按自己有权使用的导出文件改。

```json
{
  "execution_id": "Fill ID",
  "datetime": "Trade Time",
  "symbol": "Ticker",
  "side": "Buy/Sell",
  "quantity": "Shares",
  "price": "Price",
  "amount": "Gross USD",
  "fee": "Commission",
  "currency": "Currency"
}
```

映射只选列和重排字段。须先确认毛额、费用和时间口径，`Commission` 只有在涵盖该笔全部费用时才可映射为 `fee`。值仍按下文的规范核对。命令不自动改时间、方向、币种或金额。未选列会列在 `unmapped_columns`。期初按空仓校验，期末剩余股数在 `ending_positions` 中精确显示，分数表示部分股。

如需生成规范化副本，先保留预检 JSON，再用同一源文件和映射执行导出。macOS / Linux 示例将副本写到新的本地路径。

```sh
python3.12 -BS -m maintenance.journal.preflight_trades private-journal/broker-export.csv --map private-journal/column-map.json
(
  set -C
  python3.12 -BS -m maintenance.journal.preflight_trades private-journal/broker-export.csv --map private-journal/column-map.json --emit-normalized > private-journal/normalized-fills.csv
)
```

预检始终只读源文件。第一条命令输出的 `row_map` 将规范化记录号映射回源文件的物理行范围，表头计作记录 1。用 `source_sha256` 核对原始字节，用 `normalized_sha256` 核对供报告使用的副本。示例中的 `set -C` 可防止 shell 覆盖已有文件。若导出受阻，stdout 不含任何 CSV，诊断写入 stderr，重定向路径可能留下空文件。仅在导出成功时把副本作为下面复盘命令的输入。原文件、预检 JSON 和规范化副本一起留在本机，原始行才可追溯。

## 先用合成成交走一遍

macOS / Linux

```sh
PYTHONPATH=agent .venv-journal/bin/python -m maintenance.journal.review_trades \
  maintenance/journal/examples/synthetic_review_trades.csv \
  --output private-journal/synthetic-trade-report.json
```

Windows PowerShell

```powershell
$env:PYTHONPATH = 'agent'
& .\.venv-journal\Scripts\python.exe -m maintenance.journal.review_trades maintenance/journal/examples/synthetic_review_trades.csv --output private-journal/synthetic-trade-report.json
```

报告应列出买入毛额 140.00 USD、卖出毛额 142.00 USD、费用 0.39 USD，以及净成交现金和 FIFO 已实现盈亏各 **1.61 USD**。报告中的 `source_sha256` 锁定这次读取的 CSV 字节。相同文件可交给另一台机器用标准库复算。

## 交给另一台机器复算

将原始成交 CSV 和 JSON 报告交给有权复核的人。在同一版仓库的根目录，只用 Python 3.12 运行，保留原 CSV 的字节，避免用表格软件重新保存后改变哈希。

macOS / Linux

```sh
python3.12 -S -m maintenance.journal.review_trades \
  maintenance/journal/examples/synthetic_review_trades.csv \
  --verify-report private-journal/synthetic-trade-report.json
```

Windows PowerShell

```powershell
py -3.12 -S -m maintenance.journal.review_trades maintenance/journal/examples/synthetic_review_trades.csv --verify-report private-journal/synthetic-trade-report.json
```

复核成功时输出 `"status": "ok"`，以及 CSV 和报告各自的 SHA256、行数、日期区间和复算现金。文件不匹配或数值不符时返回退出码 2。要确认收到的是同一份报告，可将输出的报告 SHA256 与通过独立渠道保存的预期值比较。

默认复核毛额、费用、净成交现金和报告所列 FIFO 差额。输出的 `fifo_check` 为 `difference_arithmetic_only`。

需要核对 FIFO 时，在同一条命令末尾加 `--verify-fifo`。程序按原 CSV 的时间和同秒行顺序重做所有配对，按配对份额分摊买卖费用，核对总盈亏、配对总数和报告中展示的最多五段配对。成功结果带有完整的配对清单、两侧成交 ID、精确数量、分摊费用和每段净盈亏。数量与精确费用以分数表示，例如 `1/6` USD。

每段净盈亏用精确有理数计算，再舍入到美分，半分时取偶数。现有报告引擎使用浮点，半分边界可能相差一美分。严格复核遇到差异时会报告两个值或指出有差异的样本，返回退出码 2。成交 ID 会出现在这次本机输出中。费用来源、其他报告统计和账户总账仍按[真实记录验收](REAL_DATA.md)核对。

## 换成自己的 CSV

先保留原券商导出文件，将有权使用的记录另存成 [输入合同](CONTRACT.md)定义的 UTF-8 CSV。参考[合成模板](examples/synthetic_review_trades.csv)，把命令的第一个路径换成自己的文件，并选择新的输出文件名。无需修改模板本身。

- 一份文件对应同一账户、同一时间口径，只纳入 USD 美股现货买入和卖出。按证券使用一致的代码格式。按时间匹配，同一时间戳按 CSV 行顺序。
- 每行需要唯一 `execution_id`、明确的日期时间、数量、价格、毛额、费用和币种。金额使用十进制小数点，`amount` 必须等于 `quantity × price`。只有确认无费用时才填 `0`，已确认的返佣可用负数。程式从期初空仓开始核对，要求所有持仓在表内闭合。
- `cash_check` 从输入的毛额和费用直接算净成交现金，`profile.total_pnl` 来自现有 FIFO 分析器。`fifo_minus_cash` 保留两者差额；每段 FIFO 配对的分级舍入可能产生差异。账户费项、现金、时区和持仓仍须与独立结单核对。
- CSV 是成交输入。拆股、分红、换汇及其他账户现金流需按[真实记录验收](REAL_DATA.md)另行处理。个人 CSV 和报告存放于仓库外或 `private-journal/`。报告生成要求新文件名。

发生输入错误时查看命令标出的 CSV 行和字段，先与原始记录对照。修正规范化副本后再跑。

## 将 CSV 和报告一起移交

发送方可把**原 CSV 和已生成的报告**封装成一个 ZIP 文件。生成 ZIP 前先复算，文件名必须是新路径。在仓库根目录运行以下命令，Windows PowerShell 可将 `python3.12` 换成 `py -3.12`，并把命令写在一行。

```sh
python3.12 -S -m maintenance.journal.review_bundle build \
  maintenance/journal/examples/synthetic_review_trades.csv \
  private-journal/synthetic-trade-report.json \
  --output private-journal/synthetic-trade-review.zip
```

单独记录输出的 `bundle_sha256`。接收方从可信来源取得同版仓库，在仓库根目录直接核对 ZIP，无需解压文件或安装额外 Python 包。用预先记录的 64 个十六进制字符替换下例中的占位符。

```sh
python3.12 -S -m maintenance.journal.review_bundle verify \
  /path/to/synthetic-trade-review.zip --expected-sha256 '<bundle_sha256>'
```

ZIP 原样保留 `trades.csv` 和 `report.json`。核验器比对 ZIP 哈希、原始 CSV 哈希与报告金额，包括费用、净成交现金和 FIFO 差额的算术一致性。`--expected-sha256` 可省略，省略时核对限于包内文件的一致性及重算结果。包内成交与报告均为明文，含个人数据的 ZIP 应留在本机或通过有权访问的私有渠道移交。

在 `build` 或 `verify` 命令末尾加 `--verify-fifo`，即可按原 CSV 重做所有 FIFO 配对，检查总盈亏、总段数及报告展示的配对样本。旧版 ZIP 可直接严格复核，开启选项也不会改变 ZIP 的内容或哈希。验收使用每段半分时取偶数的美分口径。旧报告浮点舍入若有差异，命令返回退出码 2，严格模式封装不会写出 ZIP。

### 从 FIFO 配对追到原始导出

先试跑[约 51 KB 的合成溯源样例](csv-lineage-starter.zip)。在 GitHub 文件页下载 ZIP 原件。
ZIP 的 SHA256 为 `afe03b684ad571c6a5bfa9668801492baaa656dd3d19611a176f8d7ce97c6ba5`。
macOS / Linux 用 `shasum -a 256 csv-lineage-starter.zip` 核对，Windows 用 `Get-FileHash csv-lineage-starter.zip -Algorithm SHA256`。
解压后进入 `csv-lineage-starter` 文件夹，只用 Python 3.12 运行。

```sh
python3.12 -BS -m maintenance.journal.examples.csv_lineage_demo
```

Windows PowerShell 把 `python3.12` 换成 `py -3.12`。打开生成的 `source-lineage.html`，
核对三段 FIFO 共 **1.61 USD**，并找到买入 `S001` 对应的原始 CSV 第 2–3 行。

#### 复核自己的原始导出

如果 ZIP 使用预检导出的规范化副本，保留原始导出、当时的列映射和 ZIP。发送方在单独记录中保留预检输出的 `source_sha256` 与封装输出的 `bundle_sha256`。接收方可只用 Python 3.12 同时核对这两份文件。

```sh
python3.12 -BS -m maintenance.journal.verify_trade_lineage private-journal/broker-export.csv \
  private-journal/trade-review.zip --map private-journal/column-map.json \
  --expected-source-sha256 '<预记原始 CSV SHA256>' --expected-bundle-sha256 '<预记 ZIP SHA256>'
```

Windows PowerShell 可用 `py -3.12` 并将命令写在一行。原文件已采用规范列名时可省略 `--map`。
命令从原始导出重新执行预检，对照 ZIP 中的规范化文件并严格复算 FIFO。回执的
`original_source_sha256` 与 `normalized_sha256` 分别对应两种文件。每段 `fifo_matches` 下的
`buy_source`、`sell_source` 给出原文件的 `source_line` 到 `source_end_line`；
`normalized_record` 则是规范化 CSV 的逻辑记录号。表头算作第 1 行或记录。
ZIP 错配、原件字节改变、映射未通过或 FIFO 不一致时，命令返回 2，无成功回执。
此流程核对所提供的导出、映射与报告。费用来源和完整账户仍以独立结单核对。

如需离线阅读，在同一条命令末尾加 `--output-html private-journal/source-lineage.html`。
页面在每个成交 ID 下给出原始物理行范围，并分列原始导出、规范化 CSV、报告 JSON 和 ZIP 的 SHA256。
选择尚不存在的 `.html` 路径。核验失败时命令不会创建报告。页面包含成交 ID 和金额，按与原件相同的访问范围保存。

### 在浏览器查看核验结果

核验时可额外生成一份 HTML，直接用浏览器离线打开。页面显示净成交现金、费用、三个文件哈希。开启 `--verify-fifo` 后，页面也会列出所有独立复算的配对与两侧成交 ID。

```sh
python3.12 -S -m maintenance.journal.review_bundle verify \
  /path/to/synthetic-trade-review.zip --expected-sha256 '<bundle_sha256>' \
  --verify-fifo --output-html private-journal/review-receipt.html
```

程序仅在核验成功后写入新的 `.html` 文件，同时照常向终端输出 JSON。页面会注明是否与预先记录的 ZIP 哈希比对。页面中的金额和成交 ID 为明文，使用个人数据生成的 HTML 应留在本机或通过有权访问的私有渠道移交。

## 逐单绩效与最近 30 日

从仓库根目录使用 Python 3.12 标准库。下面是独立的合成样例，示例时间按 UTC 解释。创建新 HTML 并向标准输出写出可复算的 JSON。重复运行时使用新文件名，省略 `--output-html` 可只输出 JSON。

```sh
python3.12 -BS -m maintenance.journal.trade_performance maintenance/journal/examples/synthetic_trade_cycles.csv --opening-flat --as-of "2026-01-31 15:00:00" --time-zone UTC --output-html private-journal/cycles.html
```

- 输入与[预检](#csv-预检)共用九列和可选的 `--map`。仅限同一账户的 USD 美股多头，确认期初空仓、数据连续且每个标的代码一致后才能使用 `--opening-flat`。卖出超过已有数量会报错。命令无法检测所有遗漏或验证声明，历史只涵盖给定记录。源文件和列映射按原字节记录 SHA256。展开每笔可见成交 ID、原 CSV 物理行和费用。JSON 的 `line` 是开始行，跨行记录另含 `end_line`。若需追到券商原件，请直接传原始导出和 `--map`。传入规范化副本时，行号和摘要对应副本。报告含成交信息，请按原件权限保管。
- 报表与源文件使用同一时区，输入本地时间精确至秒。UTC 无需时区数据库，其他 IANA 名如 `America/New_York` 需要本机提供对应数据，时钟回拨重叠和跳时缺失的时间会被拒绝。先校验整份 CSV，再按时间和原行顺序，计算至截止秒（含）。更晚成交不参与持仓和绩效。
- 同一标的从空仓到下次清仓为一单。跨窗口成本保留，每段 FIFO 以精确比例分摊费用并按半偶舍入至美分，逐单加总各段净额。近 30 日从截止日期往前 29 天的零时开始，按最终平仓时刻归属，包含该单窗前部分卖出的结果。未平仓单独列出剩余数量、已发生费用、已实现部分分摊费用与净额。这里不计算按卖出日入账的期间收益或浮盈亏。
- 胜率以盈利笔数除以全部完整交易数，零盈亏也计入分母。赔率以未舍入的平均净盈利除以平均净亏损绝对值。无交易时胜率为空，缺赢或亏时赔率为空，JSON 在 `undefined` 说明缺少哪些样本。旧报告中的按配对计算指标保留原义。

合成样例截至上述时间，近期有一赢一平，净额 5.55 USD，胜率 50%，没有亏损样本。导入历史另含亏损 2.00 USD，合计 3.55 USD，胜率 33.33%，赔率 2.7750。两窗完整交易费用均为 0.55 USD。未平仓的 AAA 部分卖出已实现 0.96 USD，已发生费用 0.11 USD，剩余两股。这些金额均单列，持仓估值不参与完整交易的盈亏、费用或样本数。下一秒清仓不提前纳入。将输入换成 `examples/synthetic_review_trades.csv`（位于本目录）可复核旧 ZIP 的三段 FIFO 合并为两单，净额 1.61 USD，费用 0.39 USD，胜率 50%，赔率 1.5458。

[多策略绩效归因](STRATEGY_ATTRIBUTION.md)对照同一账户和各策略版本的近期与累计结果，追溯共享成交与分摊费用。
