# 多策略绩效归因

同一账户内，两个策略可能先后买入同一标的，再共用一笔卖出成交。此工具保留[账户逐单绩效](LOCAL_TRADES.md#逐单绩效与最近-30-日)，另按提供者记录的策略和版本计算。仅用于单账户、单组合、期初空仓的 USD 美股多头合成、模拟或回测记录。所有步骤在本机完成，不连接交易账户。

## 试跑

从仓库根目录执行，使用 Python 3.12 标准库。在 Windows 上可把 `python3.12` 替换成 `py -3.12`。

```sh
python3.12 -BS -m maintenance.journal.strategy_attribution maintenance/journal/examples/strategy_fills.csv maintenance/journal/examples/strategy_allocations.json --opening-flat --as-of "2026-01-31 15:00:00" --time-zone UTC --expected-manifest-sha256 501917c6deb0c20bdbeb488f1065c02f596e75231241c18d71f7f7b9f848de6d --output-html private-journal/attribution.html
```

JSON 打印到标准输出。HTML 仅写入新文件，可省略 `--output-html`。展开账户原始成交和策略明细，对照成交编号、CSV 原行、分配记录序号、运行、决定和订单。

| 截至示例时刻 | 近 30 日 | 已导入历史 |
| --- | --- | --- |
| 账户 | AAA 一笔持平，净额 0 USD | 两笔，净额 2.85 USD |
| 已归因合计 | 两笔，胜率 50%，赔率 1.0000 | 四笔，胜率 75%，赔率 0.4283 |
| Alpha | 版本 2 净额 +10 USD | 版本 1 另有 +0.95 USD |
| Beta | 版本 1 净额 −10 USD | 包含早期 +1.90 USD，合计 −8.10 USD |

F05 卖出两股，Alpha 和 Beta 各分得一股。早期另一标的 BBB 的两笔成交按 1 股与 2 股拆分，共有 0.15 USD 费用。例中总成交现金与两种口径的累计净额均为 2.85 USD。

## 原件与归属

沿用[成交 CSV 预检的字段和列映射](LOCAL_TRADES.md#csv-预检)。`--opening-flat` 声明账户和各策略在输入开始时为空仓。整份文件按时间、CSV 原行顺序处理。未来行仍校验输入和归属格式，持仓与统计仅使用截至指定秒的行。示例使用 UTC，其他时区与账户绩效要求相同。

使用独立的[分配清单](examples/strategy_allocations.json)。必须有事先记录的成交归属依据。勿根据实现盈亏反推分配。

- `schema` 为 `journal.allocations.v1`。声明 `account_id`、`portfolio_id` 和 `mode`，后者限 `synthetic`、`paper` 或 `backtest`。每份输入仅一种模式。
- `source_sha256` 绑定原始 CSV 字节。`map_sha256` 在无列映射时为 null，使用 `--map` 时为映射原件的 SHA256。换行符或编码变化都需要重新核对。
- `runs` 中一个 `run_id` 唯一对应一个 `strategy_id` 与 `version`。相同策略版本内的不同运行可接续持仓。版本之间不自动结转。每个运行、策略、版本、账户、组合、订单和决定的标识为 1 至 80 位 ASCII 字母、数字、点、下划线或连字符，首位使用字母或数字。
- `allocations` 用 `execution_id` 对应原成交，另给出 `run_id`、`decision_id`、`order_id` 和正十进制字符串 `quantity`。一笔成交只能属于一个订单，同一订单内标的与方向须一致。一笔成交可分给多个策略版本，每个版本最多一条。费用含返佣，按分得的成交数量等比例精确拆分。分配序号从 1 开始。
- 可用 `--expected-manifest-sha256` 核对独立预先记录的清单摘要。省略时报告会标出未核对。摘要匹配仅能确认给定字节一致。账户身份、版本内容、时点、模式和分配真实性仍需独立证据。

## 如何理解结果

- `account` 是同一输入下原账户报告。`strategies` 列出每个策略和版本的完整交易、未平仓、原始行与 FIFO 配对。`attributed` 将各版本的完整交易合并重算，未平均各组胜率。每项策略在版本内按标的独立 FIFO 配对。最后平仓日期决定该单纳入的时间窗口。胜率分母含持平单，缺少盈利或亏损样本时赔率为空。
- `coverage.status` 的 `complete` 只表示截止时导入的成交都已分配，不能证明账户历史完整。`empty` 表示截止时无成交。未分配或少分时返回 `partial`。为防止缺少成本时错误归因，受影响标的从开仓到清仓的整轮成交（含尚未清仓的轮次）列入 `withheld`。其他完整轮次保留。调用方须检查覆盖状态后再比较策略。
- `reconciliation` 将已归因和待补证部分的现金、已发生费用与持仓数量精确加总，与原件核对。分数表示精确值。报告的净盈亏按 FIFO 每段半偶舍入至美分，策略与账户清仓日期也可能不同。两边的完整交易净额可能有差额，完整覆盖时单列该差额。没有连续净值或估值，不能由此计算组合收益率和最大回撤。
- 未知成交或运行、同笔重复归属、分配超量、摘要不符、跨版本无持仓卖出等会报错并返回退出码 2。缺分配可以生成供补证的报告。使用同一原件及更正后的清单重新运行，保留两版清单和摘要。

[交易团队异常与独立复核](EXCEPTION_CASES.md)从缺分配、模拟结单差异或回放缺日建立案件，保留补件版本和审批记录。

[策略卡与历史模拟](STRATEGY_LIFECYCLE.md)将版本标识绑定到已确认的规则和资料，按运行导出模拟成交与分配清单。
