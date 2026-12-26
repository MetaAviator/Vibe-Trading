# 策略卡与历史模拟

在本机将一份规则固定为可复算版本，每次推进一个历史交易日。只接受模拟模式 `paper`，单个策略目录对应一个账户、组合和策略。使用 Python 3.12 标准库，无常驻服务、模型请求、券商连接或真实下单。

## 一条命令试跑

在仓库根目录运行，选择尚不存在的目录。Windows 可将 `python3.12` 换为 `py -3.12`。

```sh
python3.12 -BS -m maintenance.journal.examples.lifecycle_trial private-journal/lifecycle
```

打开 `private-journal/lifecycle/early.html` 与 `full.html`。前者按 100 USD 模拟买入 50 股，暂停后提前终止并归档，仍有 50 股，按最后观察价浮盈 50 USD。后者调整收盘失效价形成新版，暂停后恢复，第三天跳空跌至 97 USD 触发止损，亏损 150 USD。风险预算用于计算入场数量，跳空可能令模拟损失超过预算。两次运行的观察长度不同，不能据此比较版本优劣。

## 草稿与确认

下例使用上一步生成的合成数据。以下命令采用 POSIX shell，示例目录均为本机私有文件。真实使用时应先独立核对日历来源、快照与规则。

```sh
D=private-journal/lifecycle
strategy_cli() { python3.12 -BS -m maintenance.journal.strategy_lifecycle "$@"; }
strategy_cli draft --account demo --portfolio core --strategy alpha \
  --intent 'AAA 在 2026-01-05 收盘后看涨，次日开盘做多，观察 3 个交易日，收盘不高于 99.00 美元失效，止损 98.00 美元' \
  --snapshot "$D/market.json" --calendar "$D/calendar.json" --output "$D/editable.json"
strategy_cli inspect --card "$D/editable.json" --snapshot "$D/market.json" --calendar "$D/calendar.json"
```

- 中文入口只接受上述完整句式，可将“次日开盘做多”换为“仅观察”。保留空格与标点，金额写两位小数。不能识别的输入会提示补充。也可将 `--intent` 及其参数换成 `--decision 决定.json`，导入[绑定快照的 v3 决定](REPLAY_THESIS_EVIDENCE.md)。导入的决定按字段重新序列化，原始文件摘要需另行保留。
- 编辑草稿后再次 inspect，逐项核对动作、方向、观察期、失效价、止损、初始资金、风险预算、费用及资料摘要。策略卡中的 decision 字段决定规则，reason 只解释原因。止损须与原快照一致。未填完整时会列出缺失字段。日历须按日期递增，包含截止日和整个观察期。缺日、重复日、资料被替换会阻止确认。
- version 是策略卡按键排序、无多余空格、UTF-8 JSON 的 SHA256，包含规则、决定及其快照和日历摘要。更换资料也会形成新版本。确认用的卡片原件、快照和日历按原字节写入本机 SQLite。每份输入上限 16 MiB。

核对无误后，将下方 VERSION 换为 inspect 返回的完整 version。HEAD 替换为**前一次成功操作**返回的最新 head，每次写入都更新。CLI 参数也可查阅各子命令的 `--help`。

```sh
strategy_cli init "$D/my-desk"
strategy_cli confirm "$D/my-desk" --actor user --request c1 --note '已核对模拟规则' \
  --card "$D/editable.json" --snapshot "$D/market.json" --calendar "$D/calendar.json" --version VERSION
strategy_cli start "$D/my-desk" --actor user --request s1 --note '开始模拟' --version VERSION --run test1 --head HEAD
strategy_cli step "$D/my-desk" --actor user --request t1 --note '首个观察日' --run test1 --head HEAD
strategy_cli status "$D/my-desk"
strategy_cli show "$D/my-desk" --run test1 --output-html "$D/test1.html" --export "$D/test1-files"
strategy_cli log "$D/my-desk"
```

## 操作与记录

| 操作 | 允许的变化 |
| --- | --- |
| confirm / start | 同一目录可确认多个版本。首次 confirm 无 head，此后需带最新 head。start 从指定的已确认版本创建一个新运行，期初空仓，无自动推进 |
| step | 运行中才可推进下一日，达到约定天数后自动完成。status 给出上次观察、后续交易日、待检查条件、成交和持仓 |
| pause / resume | 暂停冻结模拟时钟，期间禁止推进。恢复后从下个未处理交易日继续 |
| terminate | 运行或暂停时可提前终止，保留当时的持仓，后续不再生成成交 |
| fail | 运行或暂停时，操作者用 --note 说明失败原因。保留最后一次成功检查和持仓，不再推进。命令被拒绝、入场未成交、正常止损均不会自动写入失败 |
| archive / retire | 完成、终止或失败后可按运行归档。该版本所有运行归档后可用 retire 加 --version 停用版本，停用后不可新建运行，旧记录仍可复算 |
| status / log / show | 只读。按原始证据重放，分别查看汇总、完整操作历史和单个运行。可传独立保存的 --head 检查历史是否符合预期 |

运行操作均带 `--run`。所有写入带 `--actor`、`--request` 和 `--note`。操作者、请求及运行标识为 1 至 64 位字母数字、下划线或连字符，首位为字母或数字。操作时间取本机 UTC。重试须保留原请求编号、原 head、原件和其他参数。返回 retry、原操作 applied_head 与当前 head。相同请求内容变更、使用过期 head 或状态不允许时退出 2。不同运行共享同一个目录的 head。

## 模拟与归因口径

- 复用已有日线回放规则。初始 10,000 USD，风险预算 100 USD，零费用，不模拟滑点和成交量。做多仅在首日开盘尝试入场，按开盘价与止损价差和现金可用量取整数股。价差非正或不足一股则拒绝入场。最低价触发止损时取开盘价与止损价的较低值。收盘失效仅记录判断，不自动平仓。
- 历史模拟盈亏包含按最后收盘计价的未平仓头寸。完整观察期结束后由原回放与固定日历验证器独立复算，导出 review.json 及原快照。中途终止或失败保留部分结果，不生成完整回放证明。只要有模拟成交，就另生成 fills.csv、allocations.json 与 [attribution.json](STRATEGY_ATTRIBUTION.md)，含逐单、近 30 日与输入历史统计。CSV 的 UTC 时间仅用于模拟日内排序。没有成交时不虚构空交易。
- 单次导出仅涵盖该次运行，使用新目录。run.json 提供操作、规则与文件摘要。策略版本为 card.json 摘要，决定 ID 为 decision.json 摘要。成交及分配可用于[缺归因复核](EXCEPTION_CASES.md)。不自动并入账户实绩。
- 本机操作者为自填标识。能控制目录或系统时钟的人可改变记录。另存最新 head 以发现历史回退。本地快照可能包含完整期间行情，程序按顺序推进，无法证明参与者事前未看过后续数据。盘中可见性未知。仅使用有权处理的材料，不公开本机证据或数据库。

例如在运行无法继续时记录失败。将 HEAD、RUN 和 DESK 换成已核对的值，并填写实际原因。

```sh
python3.12 -BS -m maintenance.journal.strategy_lifecycle fail DESK --run RUN --head HEAD --actor ops --request fail-01 --note '输入核验失败，停止本次模拟'
```

[统一总览](STRATEGY_OVERVIEW.md)可并列查看多份模拟记录。写入 fail 后需使用支持该事件的版本读取这份目录。旧目录可直接读取。

## 将模拟成交缺口送交独立复核

在仓库根目录用新目录运行完整演练。只使用合成 AAA 数据。演练创建本机角色密钥，保管好该目录，分享时只选取允许移交的报告和证据。

```sh
python3.12 -BS -m maintenance.journal.examples.lifecycle_review private-journal/review-trial
```

1. 打开 `early.html`、`full.html` 核对两版策略、暂停和恢复记录。演练另外生成缺少止损卖出分配的 `gap.json`，原有清单不变。
2. 在 `review.html` 查看案件。点击 `full.2` 定位 2026-01-08 的模拟止损步骤。原 CSV 第 3 行卖出 50 股，成交价 97 USD。缺口使整轮暂缓，账户仍保留 −150 USD。
3. 经办人补回原始清单，复核人核对后批准，协调人关闭。两窗策略各一笔完整交易，净额 −150 USD，费用为零。没有盈利样本，赔率未定义。提前终止的运行仍持有 50 股，浮盈不计入这笔绩效。
4. `evidence/v1-run` 保存立案时的策略历史摘要、所选运行和确认记录。`v1-source` 为运行导出的成交原件。对照两版 evidence 与 performance.json 可追溯缺口、补件、决定 ID、模拟订单、运行、策略版本和逐单绩效。

已有策略运行和已初始化的[案件目录](EXCEPTION_CASES.md)可单独立案。以下 POSIX 示例假定已设置策略目录、独立保存的历史摘要、运行 ID、案件目录、协调人密钥和待查清单路径。

```sh
python3.12 -BS -m maintenance.journal.strategy_lifecycle open-case "$STRATEGY" \
  --head "$HISTORY_HEAD" --run "$RUN" --desk "$CASES" --key "$LEAD_KEY" \
  --case-id missing-stop --request open-stop --note "核对止损分配" --evidence "$GAP"
```

只接收已有成交且已完成或提前终止的运行，包括归档记录。立案时按指定摘要重放策略，固定成交、截止时刻、规则和运行事件。后续使用案件自己的 head，按 assign、submit、approve、close 分工。补件必须恢复运行原始分配清单的字节，重新排版也会改变清单摘要。再复算的绩效必须匹配该运行的原始输出。后续归档、版本停用或新建运行不改变已经固定的案件。此流程不向策略目录回写案件，未接入真实账户或外部身份服务。
