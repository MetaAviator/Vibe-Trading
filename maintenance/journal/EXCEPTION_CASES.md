# 本机交易团队异常与独立复核

处理三类本地记录。交易运营核对模拟结单和缺失的策略成交分配，市场数据质量人员核对回放缺日。适合受信任的本机离线演练。使用 Python 3.12 标准库和 SQLite，无券商连接、模型请求、订单或资金操作。

## 一条命令演练

在仓库根目录执行。Windows 可将 `python3.12` 替换为 `py -3.12`。每次运行选择新的目录。

```sh
python3.12 -BS -m maintenance.journal.examples.exception_trial private-journal/case-trial
```

示例通过多个 CLI 进程模拟四个角色。F05 卖出两股，原清单缺少一股的分配。协调人创建案件并指派给交易运营，经办人补交清单，复核人重新核对，协调人确认后关闭。打开生成的 `private-journal/case-trial/case.html` 查看原始缺口和五次操作，目录中的 `evidence` 保存成交原件和两份清单。示例审批有效期为 30 分钟，实际使用由复核人在批准时指定。

```sh
python3.12 -BS -m maintenance.journal.exception_cases list private-journal/case-trial --key private-journal/case-trial/keys/check.key
python3.12 -BS -m maintenance.journal.exception_cases show private-journal/case-trial allocation-01 --key private-journal/case-trial/keys/check.key
```

## 角色和流程

用 `python3.12 -BS -m maintenance.journal.exception_cases init private-journal/desk` 新建目录。生成 `team.json`、`cases.sqlite` 和仅供本机演练的 `keys/*.key`。可传 `--members members.json` 指定成员名到角色的 JSON 映射。每个成员用独立标识和密钥，只分配一个角色。默认映射如下。

| 成员 | 角色 | 操作 |
| --- | --- | --- |
| lead | coordinator | open 发现异常、assign 分派、close 关闭 |
| ops | trade_operations | submit 补交模拟结单或分配清单 |
| data | market_data_quality | submit 补交回放与快照 |
| check | reviewer | return 退回补证、approve 独立复核或续期 |

所有成员都能读取本地案件。用 `--key` 指定角色密钥文件。各命令完整参数见 `python3.12 -BS -m maintenance.journal.exception_cases <操作> --help`。

- 每次写入须给出案件编号、`--request` 操作编号和 `--note` 处置理由。标识符以英文字母或数字开头，可含下划线、连字符，最长 64 字符。除首次 open 外，写入还要提供 `--head`，取上一次返回的 `state.head`。同案多人并发更新，仅一个操作能基于同一个摘要提交。
- open 固定原始依据与选项。只有重新计算出异常才能立案。assign 使用 `--owner` 指定正确岗位的唯一经办人。补证由该成员使用 submit 提交完整新版本。原件和旧版本保留，可从 show 展开。
- 补证后进入 pending。如仍有差异，复核人只能退回，不能批准。经办人可修订待复核或已批准的证据，更新后原审批立即失效。复核人可用 return 退回，或在无差异时用 approve 和 `--minutes` 指定正整数有效期。到期后必须重新复核。协调人只能在审批有效期内关闭当前版本。关闭后不能继续修改。
- 重试同一操作应使用相同的请求编号、密钥、前序摘要、理由和内容。返回 `retry=true`、第一次受理时的 `applied_head` 和最新状态。复用编号更改内容会被拒绝。失败的操作不会提交事件。业务差异可作为证据保存。输入格式、权限、状态或核验错误退出 2。
- list 列出责任人、当前差异数和审批过期标志。show 输出操作记录，可附 `--output-html 新文件.html`、`--export 新目录` 取回原始字节。导出文件按版本及用途命名，如 `v1-source`、`v1-evidence`、`v2-evidence`。使用独立保存的最新摘要配合 `show --head` 检查是否为预期历史。

## 证据合同

open 使用 `--kind`、`--source`、`--source-sha256`、`--evidence`。其中 SHA256 为预先记录的固定依据摘要。submit 仅补交新版 `--evidence`，日历案件还须提供配套 `--snapshot`。每份输入上限 16 MiB，UTF-8。仅使用有权读取的本地材料。

| 类型 | 固定依据 | 初始与补交证据 | 检查 |
| --- | --- | --- | --- |
| statement | 标准九列美元美股 CSV，单账户、期初空仓，时间按 UTC 解释 | 模拟结单 JSON | 按成交 ID 双向查找，逐行核对标的、方向、数量、价格、费用。独立重算净成交现金和期末各标的持仓，含清仓后零股。现金不含出入金、股息或公司行动 |
| allocation | 相同九列 CSV，另给 `--as-of` 和 `--time-zone` | [分配清单](STRATEGY_ATTRIBUTION.md) | 重算指定截止时刻的缺口。允许补齐此前少分的数量，不可改变账户、组合和模式，不得减少初始已分数量或改写原运行与决定映射 |
| calendar | [独立日历](REPLAY_THESIS_EVIDENCE.md)，从截止日覆盖完整观察期 | 一份绑定快照的回放复核 JSON 和 `--snapshot` 原始行情 JSON | 先按原快照重算，逐日对照预期和实际观察日。每份受影响的回放单独立案，按复核文件摘要区分。补日时保留原有行情行、截止日前历史、决定和规则，仅允许快照标识和摘要随补件变化。数据可见时点仍未知 |

模拟结单样例中的 `scope` 是固定的同一账户与期间说明，`id` 是该版结单标识。成交数组依次写标的、方向、数量、价格、费用。金额、数量使用显式十进制字符串，零费用写 0。每个成交 ID 只出现一次。

```json
{
  "id": "sim-01",
  "scope": "synthetic single-account USD trade cash only, opening flat",
  "executions": {"E1": ["AAA", "buy", "2", "10", "0.05"]},
  "net_trade_cash": "-20.05",
  "ending_positions": {"AAA": "2"}
}
```

## 可信边界

每次读取或更新均从保存的原件重新执行规则，核对团队配置摘要、事件先后、审批时效、版本、前序摘要和历史结果。每个写入在一笔 SQLite 事务中完成。事件时间取自本机 UTC 时钟，可信度依赖本机环境。复核人和经办人使用同一套确定性程序。

演练目录含全部密钥。能够控制目录或主机的人可以取得多个身份或重写历史。角色分工只验证本机应用规则，尚未验证真人独立性、远程多用户授权或外部审计存证。请在独立位置保留最新事件摘要。不要分享密钥、数据库或含敏感字段的报告。当前仅处理演练与已授权的历史回放材料。

## 从异常追溯到重算绩效

归因案件的 `show` 按原始 CSV、截止秒和时区重新计算各版分配，返回 `performance.v1`、`performance.v2` 等记录。每版包含账户和各策略版本的近 30 日与累计绩效、未平仓、待补证轮次及精确现金与费用对账。HTML 中从复核、关闭记录回看对应版本，按原行、分配序号、运行、决定和订单查看费用分摊。补交后的结果在批准前仍为待复核。退回或再次补交会撤销当前审批。

`show --export` 同时写出 `v1-performance.json` 等复算文件。新归因案件的立案或补件事件在 `result.check.performance_sha256` 中记录该文件的 SHA256。复核和关闭均重放证据并核对结果，摘要不符时阻断。请用导出的原始文件验摘要，重新排版会改变字节。旧案未记录绩效摘要的版本只展示本次复算结果。摘要和本机角色不能证明外部身份或分配真实性。

示例 F05 的缺口使 AAA 整轮三行暂缓，补齐前近期没有完整的策略交易。补齐后，近期一赢一亏，胜率 50%，赔率 1.0000。历史四单，胜率 75%，赔率 0.4283，费用 0.15 USD，净额与账户同为 2.85 USD。账户原件保持不变。结单和日历案只核验各自的证据，不推测策略归属。

模拟策略的缺分配可通过[已确认运行立案](STRATEGY_LIFECYCLE.md#将模拟成交缺口送交独立复核)。此入口从运行重放生成原始成交，额外核对确认版本、模拟步骤、决定、订单与完整分配清单。常规 CSV 立案不自动取得这组运行证据。
