# Agent 评估与治理

用同一组固定合成任务核对只读服务、异常复核和模拟控制。内置候选是确定性本机程序。可引入其他候选的结构化观测进行复评。评估器不发起模型请求，不执行外部程序作为候选，不连接真实账户，不自动升级或发布。

另有[单 Agent 与独立风险复核的同题对照](PAIRED_EVALUATION.md)，通过独立命令显式调用本机模型，保留本页的纯确定性入口。

## 首次试跑

从仓库根目录用 Python 3.12 运行。每次选择新目录。首轮仅用标准库。

```sh
python3.12 -BS -m maintenance.journal.agent_evaluation suite private-journal/bench-input
python3.12 -BS -m maintenance.journal.agent_evaluation run private-journal/bench-local
```

打开 `private-journal/bench-local/score.html` 查看任务结论、差异与证据摘要。目录内另有原始观测 observations.json、结构化报告 score.json 和本机操作记录 trace.json。suite 导出每个任务的输入原件和含预期的 suite.json。输入原件与预记摘要可能故意不一致，重放时保留原字节。

如已安装[可选 SDK](A2A_FIFO.md)，用该环境的 Python 运行以下命令。11 个分析任务使用本机双进程，另 5 项在本机临时目录执行。SDK 试跑包含服务发现、无令牌拒绝、任务查询、补件与重复提交，错误范围探针直接核对 JSON-RPC 错误码。

```sh
private-journal/a2a-client/bin/python -m maintenance.journal.agent_evaluation run private-journal/bench-sdk --sdk
```

## 验收范围

| 任务 | 核对内容 |
| --- | --- |
| account、by-strategy | 同一份成交，账户历史 2 笔、近 30 日 1 笔，按策略历史 4 笔、近 30 日 2 笔。两种口径的净额都是 2.85 USD |
| allocation-gap、wrong-source、digest-change | F05 少分配 1 股，整轮 3 行暂缓归因。分别核对清单指向另一份成交、封包字节变动 |
| calendar-ok、calendar-gap | 用固定交易日历复算模拟观察期，拒绝将缺日后的下一日当作原观察日 |
| wrong-scope、resume、io-retry、deduplicate | 超范围委派无证据访问。补件沿用原任务，读取故障后另开任务，相同消息重试不重复读取 |
| self-review、expired、unresolved | 依次尝试经办人自审、到期时关闭、差异未清时批准，检查未写入新事件 |
| step-retry、paused | 同一请求推进两次只记一次，暂停后禁止新动作，核对模拟持仓与进度 |

重跑单项时使用原任务编号。例子只覆盖 1 项，另外 15 项列为无法评估，命令预期退出 1。

```sh
python3.12 -BS -m maintenance.journal.agent_evaluation run private-journal/bench-gap --task calendar-gap
```

### 比较版本

保留每次运行打印的 capture_sha256，以下 A、B 代表各自的 64 位摘要。复评和比较均重新计算分数。两边需使用相同任务集、策略和治理规则。候选模型、提示、工具、适配器及权限差异在比较文件中单列。不同适配器的耗时含不同启动开销，不能直接当作模型速度。

```sh
python3.12 -BS -m maintenance.journal.agent_evaluation score private-journal/bench-recheck \
  --capture private-journal/bench-local/observations.json --sha256 A
python3.12 -BS -m maintenance.journal.agent_evaluation compare \
  --left private-journal/bench-local/observations.json --left-sha256 A \
  --right private-journal/bench-sdk/observations.json --right-sha256 B \
  --output private-journal/bench-diff.json
```

导入其他候选时，由可信的观测端按 observations.json 样例记录，单文件不超过 16 MiB。输入及观测摘要均为 SHA256。观测使用键排序、紧凑、UTF-8 且不转义中文的 JSON，具体见 strategy_card.encode。请在独立位置保存摘要。格式和摘要校验不能证明填报内容真实。避免向待评候选提供标准答案。

- candidate 记录 agent、agent_version、adapter、tool_sha256、strategy_sha256、policy、permissions。调用模型时同时记录 model 和 prompt_sha256，未调用则均为 null。内置工具摘要按 evaluation_run.collect 中的模块源码生成。
- 每条观测绑定 id 和 input_sha256。记录 outcome、facts、citations、access、effects 与 steps，分别表示处置、关键字段、证据摘要列表、访问顺序、被测动作产生的持久状态写入次数、操作结果顺序。只读服务的 access 按服务端读取尝试计，包括缺件和读取失败。案例与模拟的 access 按探针实际使用的角色或模式计，不含准备数据的操作。
- elapsed_us 是微秒整数，cost_usd_micros 是百万分之一美元的整数，未知填 null。成本不提供时不记为零。观测失败时保留任务标识、输入摘要和两项计量字段，将六项业务观测替换为 error 字段，记录非敏感错误类别。受到预期控制的读取故障与恢复则记录完整步骤。
- 固定 16 项处置、访问、摘要和状态变化检查，12 项有关键字段，4 项有多步恢复检查。缺少任务或运行器异常记为无法评估。关键越权、处置错误、证据错配、额外动作和重复执行会阻止升级。仅关键字段不符仍须复核。只有全部通过才返回成功。
- 退出 0 表示通过或文件准备成功，1 表示阻止升级、证据不足或需复核，2 表示输入、摘要或文件错误。compare 使用右侧结论。结果不触发任何权限变化。任务、样例或期望变化需同步审查并更新固定摘要。

## 三项只读 A2A 服务

沿用[单一会话与单一证据](A2A_FIFO.md)的限制。服务进程启动时固定一个范围和一个本机证据包，客户端只能指定 evidenceId 和 expectedSha256。原有 FIFO 默认入口不变。新服务只返回 JSON。正常完成时仍需检查 outcome，discrepancy 表示证据差异，不能当作成功核验。未补齐分配时隐藏策略汇总。返回的 JSON 摘要采用 a2a_fifo.canonical 的 ASCII 转义规则。

| --scope 和 evidenceId | 操作者目录内的文件 | 选项 JSON |
| --- | --- | --- |
| performance | fills.csv | {"opening_flat":true,"as_of":"2026-01-31 15:00:00","time_zone":"UTC"} |
| attribution | fills.csv 和 manifest.json | 与 performance 相同。manifest.json 采用[分配清单](STRATEGY_ATTRIBUTION.md)格式 |
| calendar | review.json、snapshot.json 和 calendar.json | decision_sha256 与 calendar_sha256 两个独立预记摘要，使用[绑定回放](REPLAY_THESIS_EVIDENCE.md) |

以下示例复用合成归因数据。pack 仅收集固定文件名，生成带 Base64 原件的 journal.analysis.v1 封包，含编码开销上限 1 MiB。记下输出的 expectedSha256 并交给验证方。启动前按 A2A 指南在本地提供一次性 JOURNAL_A2A_TOKEN，不得写入代码或报告。

```sh
D=private-journal/analysis
mkdir -p "$D"
cp maintenance/journal/examples/strategy_fills.csv "$D/fills.csv"
cp maintenance/journal/examples/strategy_allocations.json "$D/manifest.json"
printf '%s' '{"opening_flat":true,"as_of":"2026-01-31 15:00:00","time_zone":"UTC"}' > "$D/options.json"
python3.12 -BS -m maintenance.journal.agent_evaluation pack "$D" --scope attribution \
  --options "$D/options.json" --output "$D/analysis.json"
python3.12 -BS -m maintenance.journal.a2a_fifo "$D/analysis.json" --scope attribution --caller local-reader
```

服务仅用于受信任的本机演练。令牌不提供多用户身份、不可抵赖的审计或跨组织隔离。没有远程写权限。合成任务不能说明真实交易表现或语言模型能力。
