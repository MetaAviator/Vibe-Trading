# 交易回放判断与离线复核

在 Web 的 **模拟交易 → 交易回放** 使用内置合成案例，或导入有权使用的 USD 日线快照。展开「记录判断」，填写理由、预期方向、观察交易日数和失效价。选择模拟做多或跳过时，页面保存当时的判断和参考收盘价。

1. 在揭晓下一日之前点「下载锁定判断」。用下面的命令记下 `decision_sha256`，供接收方通过独立记录核对。保留原文件字节。
2. 到观察期最后一日点「下载复核证据」。结果文件含原判断的精确 JSON 字节、观察期内逐日收盘、方向结果与首次触发失效价的日期。
3. 在另一台机器上，从可信版本取得 `replay_thesis_evidence.py`。将它与结果文件放在同一目录，仅用 Python 3.12 标准库即可复算。

```sh
python3.12 -S replay_thesis_evidence.py fingerprint replay-thesis-decision.json
python3.12 -S replay_thesis_evidence.py verify replay-thesis-review.json --expected-decision-sha256 '<在揭晓前记录的 SHA256>'
```

若另存过结果文件的 SHA256，可再传入 `--expected-review-sha256`，核对交接前后的结果文件字节。Windows PowerShell 可把两条命令的 `python3.12` 换成 `py -3.12`。

## 核对导入的原始行情

在 HTTPS 或本机环回地址导入日线快照时，浏览器可为原文件生成 SHA256。快照信息显示摘要，判断文件同时记录它。此类证据需要原始文件才能复算。

```sh
python3.12 -S replay_thesis_evidence.py verify replay-thesis-review.json \
  --expected-decision-sha256 '<在揭晓前记录的 SHA256>' --snapshot original-ohlcv.json
```

保留原文件字节，包括编码和换行。复核人核对快照的标的、来源、复权口径及决策截止日，再从原文件按日期选出参考价和最先出现的观察日。成功时输出 `snapshot_checked: true`。内置案例、旧版证据和无法计算摘要的浏览器仍可用相同验证器核对观察结果。

验证器核对参考收盘、金额单位、严格递增的观察日、观察数、到期涨跌和首次失效日期。例如在 DEMO-A 用上涨、两个观察日、45.00 USD 判断失效价，预期参考价 45.80 USD，观察期末 47.30 USD，涨幅 **3.28%**，未触发判断失效。

## 核对观察期的交易日

需要核对快照是否漏掉开市日时，从独立交易日历取得对应市场的会话日期。保存为 UTF‑8 JSON 数组，例如 `["2025-03-12", "2025-03-13", "2025-03-14"]`。日期使用 `YYYY-MM-DD`，严格递增。保留来源和预记 SHA256，日历须包含判断截止日及完整观察期。在仓库根目录运行独立核对命令。

```sh
python3.12 -BS -m maintenance.journal.replay_session_calendar replay-thesis-review.json \
  --expected-decision-sha256 '<在揭晓前记录的 SHA256>' --snapshot original-ohlcv.json \
  --session-calendar sessions.json --expected-calendar-sha256 '<独立记录的日历 SHA256>'
```

通过后返回 `session_calendar_sha256`。观察日期必须与截止后的前 N 个会话逐日一致，N 为锁定判断的观察交易日数。漏日或额外日期会标出首个预期会话与实际观察日。仅复算证据时仍用前面的 `verify` 命令。日期核对采用提供的日历，其来源、价格的盘中可见性与每笔成交的真实性须另行取证。

## 复算模拟成交和盈亏

新版复核证据带有回放成交 ID。可在同一复核文件内按 ID 定位模拟成交，跨文件时用复核文件 SHA256 和成交 ID 一起定位。验证器用锁定的模拟止损价、观察日开盘及最低价、记录的退出申请日，按现有回放规则重算成交流程和盈亏。初始资金 10,000 USD，风险预算 100 USD，费用和滑点为零。导入原行情时，核对这些价格与锁定的原件一致。

仍有持仓时用观察期最后一日的收盘价估值。复核输出的 `simulation.pnl_cents` 是整数美分字符串，`shares_at_horizon` 是观察期末持股数。在观察期后提交或成交的退出不计入本份复核。

在 DEMO-A 选择模拟做多，揭晓一天后下单退出，下一日揭晓后复核。买入 `BUY@2025-03-13` 为 45 股、45.70 USD。卖出 `SELL@2025-03-14` 为 45 股、46.55 USD，模拟盈亏 **38.25 USD**。

## 导出一次运行的摘要

退出对照使用第 2 版运行摘要。在项目根目录或新版对照包解压目录运行以下命令。预先从独立来源取得交易日历与 SHA256，保留 JSON 原始字节。两次运行共用同一份日历。

```sh
python3.12 -BS -m maintenance.journal.replay_session_calendar replay-thesis-review.json --summarize \
  --expected-decision-sha256 '<揭晓前记录的判断 SHA256>' \
  --expected-review-sha256 '<另行记录的复核文件 SHA256>' \
  --session-calendar sessions.json --expected-calendar-sha256 '<独立记录的日历 SHA256>' \
  --snapshot original-ohlcv.json > replay-run-summary.json
```

日历摘要错配、缺少截止日、观察日跳过预期交易日或覆盖不足时返回 2，标准输出为空。成功时摘要包含日历原文、SHA256 及日历核验脚本的 SHA256。Web 限制单份摘要为 1 MiB，重新计算内嵌日历摘要，逐日核对本机复核。内嵌值只能证明文件相互一致，需另行核实日历来源及预记值。

没有日历时仍可单独运行复核脚本生成第 1 版摘要，查看成交和盈亏。该版本无法加入退出对照。

```sh
python3.12 -BS replay_thesis_evidence.py summarize replay-thesis-review.json \
  --expected-decision-sha256 '<揭晓前记录的判断 SHA256>' \
  --expected-review-sha256 '<另行记录的复核文件 SHA256>' \
  --snapshot original-ohlcv.json > replay-run-summary.json
```

摘要先核对判断、复核和绑定原件，再整理来源、截止日期、观察窗、设置及逐笔结果。没有预记复核摘要时可省略 `--expected-review-sha256`，输出会标明该摘要未与独立记录比较。原始来源没有绑定摘要时不传 `--snapshot`。文件读错或核验失败返回 2，对应的摘要输出为空。

`evidence` 保留证据版本和所用复核脚本的 SHA256。原导出未记录前端构建版本和市场，摘要将它们列为未知。绑定快照的 `snapshot_through_cutoff` 只计入截止日及之前的原快照日线。来源在当时是否可用、交易日历是否完整需要额外证据。只有带模拟成交的版本才列出现金预算、费用、滑点、开盘成交、止损和期末估值规则。

比较同题运行时，先核对行情摘要、观察窗、成本口径和其余参数，再追到成交 ID。以相同的 45 股、45.70 USD 买入为例，3 月 13 日申请退出会在 3 月 14 日按 46.55 USD 卖出，已实现 38.25 USD。保持持仓则在同一观察期末按 47.30 USD 估值，账面为 72.00 USD。差额来自期末开盘成交价与收盘估值价，两次模拟均无费用或滑点。

在 HTTPS 或 localhost 打开 Web 回放，展开「判断历史」中已保存复核的记录，再打开「回放运行摘要」并选取对应版本的摘要 JSON。浏览器对两份已保存文件重新计算 SHA256，检查观察期、参数、费用和结果，匹配后显示逐笔成交。即使两份复核引用同一个锁定判断，也需要各自对应的摘要。原始日线和独立复算继续用上面的离线命令核对。

摘要只在当前页面查看，清除或刷新后可重新打开。录入摘要不会更新已保存的判断或复核。

需要比较退出方式时，在两条已保存历史的摘要中分别选择「加入对照」。对照要求同一锁定判断、绑定的快照 SHA256、经核对的日历 SHA256、观察日线和两份核验脚本各自的摘要。两份复核的退出请求应不同，买入成交与费用口径一致。页面按卖出价或期末收盘价复核两笔盈亏，再显示 B 减去 A 的差额与计算式。变更文件、删除判断或移除运行会清除对应的对照项。

## 重开本机判断历史

在揭晓下一日前选择「保存判断到历史」，到期后选择「保存复核到历史」可补全同一条。也可以到期时一次保存。刷新或重开交易回放，在页面的「判断历史」展开一条记录，查看原始判断、行情来源、模拟成交、观察期末盈亏，或重新下载原样的证据文件。

记录由当前浏览器配置按站点保存。原始 OHLCV 文件需要另存。保存时间以本机时间为准，独立核验仍用揭晓前另记的 SHA256。清理站点数据会清除历史，也可以逐条删除。

「判断历史」支持按标的和预期方向筛选。合成案例和导入快照分组，同名可分别选取。计数反映所选标的已保存的看涨、看跌和已复核判断，展开每条可核对当时的参考价、行情来源和复核结果。

## 在标的历史查看研究参考

先在本机校验[研究包 ZIP](RESEARCH_BUNDLE.md)。在仓库根目录把校验结果保存为摘要，保留原 ZIP。做独立交叉核验时可附上预先记录的 `--expected-id`。

```sh
python -m maintenance.journal.research_bundle verify private-journal/research.zip --include-provenance \
  > private-journal/research-summary.json
```

用同一代码的 OHLCV 快照回放并保存一条判断。在「判断历史」选择对应的本地快照标的，打开摘要 JSON。页面展示包 ID、ZIP 和源快照摘要、价格字段、复权口径与实际观测覆盖。带来源的摘要还展示源清单哈希、登记的快照提取时间、时区和身份核验状态。作出判断时证据是否可用仍标为未验证。原有校验摘要也能打开，来源字段保留为未记录。代码相同只用于查找对应行，永久标的身份需要独立证据。

一次查看一份研究摘要，最大 1 MiB。浏览器只读取用户主动选取的文件，关闭或刷新后需重新打开。研究摘要与原始判断、复核证据和回放行情分别保存。合成案例没有这个入口。

如已有对应研究 ZIP 的证券身份收据，先打开带 `--include-provenance` 的校验摘要，再选「打开证券身份收据」。收据由离线 `maintenance.journal.research_security_identity` 命令生成。页面核对包 ID、ZIP、价格快照、采集清单的 SHA256 和当前代码匹配，展示供应商永久标识或未匹配原因。更换研究摘要时，页面清除旧的身份收据。

身份收据对应研究包中的供应商记录。判断历史通过代码关联到研究包，研究数据在作出判断时是否可用依然单独显示。原始 ZIP、清单与 TICKERS 内容由离线工具核验，浏览器无需读取或上传原件。

证据包含判断原文和行情来源标识，文件只保存在浏览器指定的下载位置。原始行情文件单独保存和移交。预记哈希用于核对判断字节，保存时点来自操作记录。观察日是快照中的日线行。此流程按证据记载的退出申请重放模拟交易。独立可信时间、券商成交和市场数据的权威性分别需要额外证据。

## 下载合成退出对照

[下载约 50 KB 的 ZIP](replay-comparison-starter.zip)，在 GitHub 文件页选择下载原件。ZIP 的 SHA256 为 `5bfc631f5899814c4b58fdab04a193195a37d9f79404bf5d0b92a2db459725b9`。macOS / Linux 可用 `shasum -a 256 replay-comparison-starter.zip`，PowerShell 可用 `Get-FileHash replay-comparison-starter.zip -Algorithm SHA256`。

核对摘要后解压，并进入含 README 的目录。只用 Python 3.12 运行。

```sh
python3.12 -BS -m maintenance.journal.examples.replay_run_demo
```

Windows 可将 `python3.12` 换成 `py -3.12`。输出 `hold_minus_exit_usd` 为 **33.75**，可用 `buy`、`exit` 和 `hold` 三项核对股数、卖出 ID、卖出价和期末估值价。ZIP 包含原始合成行情、锁定判断、两份复核和核验器。

同一个试用包也能直接生成供 Web 核对的两份摘要。

```sh
python3.12 -BS -m maintenance.journal.examples.replay_run_demo --summary manual > manual-summary.json
python3.12 -BS -m maintenance.journal.examples.replay_run_demo --summary hold > hold-summary.json
```

两条命令会核对合成交易日历、原始行情、锁定判断和两份复核，再将选中的摘要以 UTF-8 JSON 输出。Web 操作步骤及 Windows 命令见 ZIP 内的 README。需要支持运行摘要和退出对照的 Web 构建。

## 生成可分享的离线报告

```sh
python3.12 -BS -m maintenance.journal.examples.replay_run_demo --report > replay-comparison.html
```

在浏览器打开中文 HTML。报告列出锁定日期、同一买入、唯一变化、模拟成本、已实现与期末估值盈亏、成交 ID 和五个证据文件的 SHA256。可以与同一版试用 ZIP 一起交给读者独立复算。Windows 命令见 ZIP 的 README。
