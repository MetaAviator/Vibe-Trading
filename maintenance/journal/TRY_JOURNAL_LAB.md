# 试用 Rix Journal Lab / Try Rix Journal Lab

在自己的机器上复算成交报告，并沿报告追到原始成交与费用。两份样例都使用合成数据，解压后只需要 Python 3.12。可以把下载的 ZIP 移到另一台已有 Python 3.12 的机器验证。

如需在解压前核对完整下载文件，见[下载 SHA256](#sha256)。 Check the [download checksums](#sha256) before extracting.

## 1. 复算 4.00 USD / Recompute 4.00 USD

[下载约 43 KB 的样例 / Download the 43 KB sample](replay-starter.zip?raw=1)。解压，在同时包含 `README.md` 和 `maintenance/` 的目录打开终端。运行下面对应系统的命令。

Extract the ZIP. Open a terminal in the folder containing both `README.md` and `maintenance/`, then run the command for your operating system.

macOS / Linux

```sh
python3.12 -S -m maintenance.journal.examples.synthetic_replay verify maintenance/journal/examples/starter_evidence --expected-id "$(cat maintenance/journal/examples/starter-package-id.txt)"
```

Windows PowerShell

```powershell
py -3.12 -S -m maintenance.journal.examples.synthetic_replay verify maintenance/journal/examples/starter_evidence --expected-id (Get-Content maintenance/journal/examples/starter-package-id.txt)
```

成功时终端会显示 `"net_pnl_usd": "4.00"`。打开 `maintenance/journal/examples/starter_evidence/fills.csv`，找出买入、卖出和两行费用，用它们核对净盈亏。若终端找不到 `maintenance` 模块，先回到同时包含 `README.md` 和 `maintenance/` 的目录。

Look for `"net_pnl_usd": "4.00"` in the output. Open `maintenance/journal/examples/starter_evidence/fills.csv` to trace the result to the buy, the sell, and both fees. If Python cannot find the `maintenance` module, return to the folder containing both `README.md` and `maintenance/`.

## 2. 查看逐笔配对和离线报告 / Inspect FIFO matches offline

[下载 FIFO 核验样例 / Download the FIFO sample](review-starter.zip?raw=1)，解压到另一个目录。在外层解压目录运行以下一行，保留内层 `review.zip` 供核验。

Extract this download into another folder and run the command there. Keep the inner `review.zip` intact for verification.

macOS / Linux

```sh
python3.12 -S -m maintenance.journal.review_bundle verify review.zip --expected-sha256 "$(cat review-sha256.txt)" --verify-fifo --output-html receipt.html
```

Windows PowerShell

```powershell
py -3.12 -S -m maintenance.journal.review_bundle verify review.zip --expected-sha256 (Get-Content review-sha256.txt) --verify-fifo --output-html receipt.html
```

在浏览器离线打开 `receipt.html`，看 ZIP 哈希是否匹配，费用是否为 **0.39 USD**，以及三段 FIFO 净盈亏是否合计 **1.61 USD**。试着用页面上第一段的 `S001` 和 `S003`，在 `review.zip` 内的 `trades.csv` 找到两侧原始成交。想再次生成 HTML 时，指定一个新的 `.html` 文件名。

Open `receipt.html` to see the expected ZIP hash match, USD 0.39 in fees and USD 1.61 in FIFO P&L across three matches. Look up IDs `S001` and `S003` in `trades.csv` inside `review.zip`.

## 3. 用自己的成交 CSV / Generate a report from your CSV

先保留原件，按 [CSV 预检](LOCAL_TRADES.md#csv-预检) 核对列映射、费用及持仓。用[合成溯源样例](LOCAL_TRADES.md#从-fifo-配对追到原始导出)可从配对追到原始导出行。

Keep the original export. [Check its columns, fees and positions](LOCAL_TRADES.md#csv-预检) before generating a report. [Trace a sample match to its original rows](LOCAL_TRADES.md#从-fifo-配对追到原始导出).

[安装 Journal Lab / Install Journal Lab](INSTALL.md) · [支持的成交格式与证据移交 / Trade CSV and evidence transfer](LOCAL_TRADES.md)

首版范围是单账户、单期间的美元计价美股现货历史复盘。输入为费用明确、期初期末空仓的规范化成交 CSV。Rix Journal Lab 基于 [HKUDS/Vibe-Trading](https://github.com/HKUDS/Vibe-Trading)，随附 [MIT 许可证](../../LICENSE)和[上游声明](../../NOTICE)。

## SHA256

本版更新了 FIFO 核验脚本。已下载首版候选的读者请用[原版校验表](https://github.com/MetaAviator/Vibe-Trading/blob/48e15060b9534cc9a7f3ddd72c6df04ec005c363/maintenance/journal/TRY_JOURNAL_LAB.md#sha256)核对旧包。两版使用同一份内层 `review.zip`。

The FIFO reader changed. For the first candidate use its [original checksums](https://github.com/MetaAviator/Vibe-Trading/blob/48e15060b9534cc9a7f3ddd72c6df04ec005c363/maintenance/journal/TRY_JOURNAL_LAB.md#sha256). Both versions contain the same `review.zip`.

在保存 ZIP 的目录运行与你系统对应的命令，并把输出与表里的 SHA256 对照。下载第二份样例时，将命令中的文件名换成 `review-starter.zip`。

From the download folder, run the command for your system and compare its SHA256 with the table. For the second sample, change the filename to `review-starter.zip`.

| 下载文件 / Download | SHA256 |
| --- | --- |
| `replay-starter.zip` | `e092d051689f545951c0a8670d10a49aa601f2278cb8b3c310dc6aeb5ab34728` |
| `review-starter.zip` | `4f89bb9a74f944d2a4fecc1b5cfcb24af4e16c1cf38b6981b1c4afd697cf71ff` |

macOS

```sh
shasum -a 256 replay-starter.zip
```

Linux

```sh
sha256sum replay-starter.zip
```

Windows PowerShell

```powershell
Get-FileHash -Algorithm SHA256 -Path .\replay-starter.zip
```
