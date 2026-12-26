# 统一策略总览

在仓库根目录用 Python 3.12 标准库生成单文件离线 HTML。每份总览对应同一个账户、组合、模式、时区和截止秒。支持标准九列美元美股多头 CSV 和[分配清单](STRATEGY_ATTRIBUTION.md)，模式为合成、模拟或回测。

## 双策略联合演练

从仓库根目录选择新目录运行。全程使用固定 AAA 合成数据和只读建议，不请求模型或券商。

~~~sh
python3.12 -BS -m maintenance.journal.examples.combined_overview private-journal/combined
~~~

1. 打开 `index.html`。截至 2026-01-08 23:59:59 UTC，共七次独立运行。仅 alpha 的 full 和 beta 的 settled 参与本次绩效。两者共用 A01 的 100 股买入，各分 50 股。点开策略版本，再点清单编号，可定位到同一原行下不同的分配、订单和决定。运行监控展示独立规则回放，导入的实际模拟持仓另见执行偏离。
2. 查看 `gap.html`。A03 的 25 股尚未分配，两条策略涉及的四条成交都暂缓归因。回到总览，从 A03 的 CSV 第 4 行按顺序核对立案、分派、补件、审批和关闭。第 1、2 版归因分别覆盖 0、4 条。两版绩效和操作明细在 `case.json`。点执行对照中的规则检查可定位到相应交易日和事件摘要。
3. beta 按 97 USD 卖出 50 股。近 30 日及累计各有一笔平仓，净亏 150 USD。alpha 分两次卖出 45 股，含费用已实现 −144.45 USD，仍持有 5 股。账户本轮合计已实现 −294.45 USD，尚未清仓。账户和 alpha 均无完整平仓样本。alpha 相对规则的价格及费用影响 −9.45 USD 已体现在成交结果中，不重复扣减。分配案件已关闭，执行偏离保留。
4. `baseline.html` 只用原始 full 回放及其独立案件，买卖均一致。可对照 `governance/index.html` 复查建议和风控。两次演练使用同一版本，分开统计。
5. `summary.json` 列出文件、策略历史和案件摘要。`review.html` 为脱敏复算结果，生成时使用本次导出的摘要。独立核验时按[脱敏复核指南](REDACTED_REVIEW.md)另行核对 `review.zip` 与 `verify.pyz` 的可信摘要。演练目录含角色密钥与本机记录，请勿整体分享。

## 试跑 AAA

选择新目录执行。Windows 可用 py -3.12。

```sh
python3.12 -BS -m maintenance.journal.examples.overview_trial private-journal/overview
```

1. 打开 overview.html。在 2026 年 1 月 31 日 15:00 UTC 的对照表中，近 30 日从 1 月 2 日起算。账户 AAA 一笔持平，策略两笔的胜率为 50%，赔率为 1.0000。加入 BBB 后历史累计四笔，胜率 75%，赔率 0.4283，费用 0.15 USD。
2. 选择 Alpha 下的 v2，打开 F05，查看第 6 行原始卖出 2 股和对应两条分配。Alpha v2 与 Beta v1 各卖 1 股，分别实现 +10 与 −10 USD。页面的复核链接指向这轮成交对应的分配案件。展开操作查看角色、时间、说明和摘要。
3. gap.html 是该案件分派后的历史快照。F05 缺 1 股时，整轮 F03 至 F05 暂缓归因，绩效表保留账户和已覆盖的 BBB。复核后重新导出才能看到新状态。

## 动手补证

另建停在分派阶段的演练，打开新目录的 gap.html。

```sh
python3.12 -BS -m maintenance.journal.examples.overview_trial private-journal/hands-on --pause
```

选择“补交分配”，依据原样例选择 Beta · v1 / B1，填写决定编号 D05-B1，核对订单 O05。下载更正清单，审核后将文件放入本次演练目录。在页面给出的提交命令中，将 DESK 替换成 private-journal/hands-on/desk，KEY 替换成 private-journal/hands-on/desk/keys/ops.key，FILE 替换成 private-journal/hands-on/corrected-allocations.json。保留页面给出的案件编号、请求编号及前序摘要。复核与关闭按[异常处理指南](EXCEPTION_CASES.md)操作。示例角色和密钥限本机演练。

页面可将每条缺口一次补给一个已有运行。已部分分配给该运行时增加原记录的股数。需要拆给多个版本、声明新运行、浏览器禁用脚本或输入含截止后成交时，在原清单副本中手动补齐。仅依据原订单与决定证据补交。更正文件由经办人通过本机命令提交，案件系统核对角色、原有分配、前序摘要和修订内容。

## 导出自己的报告

```sh
python3.12 -BS -m maintenance.journal.strategy_overview \
  maintenance/journal/examples/strategy_fills.csv maintenance/journal/examples/strategy_allocations.json \
  --opening-flat --as-of "2026-01-31 15:00:00" --time-zone UTC \
  --desk private-journal/overview/desk --case-id allocation-01 \
  --key private-journal/overview/desk/keys/check.key \
  --output-html private-journal/overview/verified.html
```

- 省略 desk、case-id、key 三项可单独统计。关联时读取一个本地分配案件，从保存的原件重放事件。成交摘要、截止秒、时区和最新分配清单必须匹配。可用 --head 与 --expected-manifest-sha256 指定独立保留的事件摘要和清单摘要。复核记录反映导出时状态，绩效按成交时点统计。
- 胜率按盈利笔数除以平仓样本数，持平计入分母。赔率按平均盈利除以平均亏损绝对值。按策略版本独立记录从空仓到清仓的完整交易，按最终平仓日归窗。策略合计重算全部可用样本。费用为这些样本的已实现费用。未平仓单独列出，历史跨度取决于导入原件。
- 页面保留原始成交行、运行和决定标识、分配及关联复核说明。启用补证编辑时包含原分配清单。请按原始资料的权限保管文件。静态 HTML 供本机查阅，审批有效期以案件系统当前判定为准。

## 接入运行监控

从仓库根目录生成双策略 AAA 演练，使用新目录。

~~~sh
python3.12 -BS -m maintenance.journal.examples.monitor_trial private-journal/watch
~~~

打开 private-journal/watch/monitor.html，默认展示全部六次独立模拟。beta 的 daily 与 hold 各保留 50 股。前者下一交易日为 1 月 8 日，后者暂停在首日，恢复后检查 1 月 7 日。展开 failed 可见失败说明。筛选已停用，可见 alpha 的 early 虽已终止并归档，仍保留 50 股。筛选按状态标签匹配，一行可同时命中多个标签。

演练只导入 alpha 的 full 成交用于绩效。点击 full.2 查看原始卖出记录，再从运行链接回到检查历史。其他独立模拟没有合并进绩效或账户持仓。用以下命令重建，省略成交文件和全部绩效参数时可只查看运行记录。

~~~sh
D=private-journal/watch
python3.12 -BS -m maintenance.journal.strategy_overview \
  "$D/full/fills.csv" "$D/full/allocations.json" \
  --opening-flat --time-zone UTC --as-of "2026-01-08 23:59:59" \
  --lifecycle "$D/desk" --lifecycle "$D/beta" --output-html "$D/combined.html"

python3.12 -BS -m maintenance.journal.strategy_overview \
  --lifecycle "$D/beta" --output-html "$D/status.html"
~~~

- 每个 --lifecycle 指向一个[策略目录](STRATEGY_LIFECYCLE.md)，可以包含多个版本。每个策略只选一份历史，各目录须属于同一账户及组合。可按目录顺序为每个目录各传一次 --lifecycle-head，使用独立保存的摘要检查历史回退。分配案件的 --desk 和 --head 仍单独使用。
- 监控按导出时各目录的最新记录重放，记录各自的历史摘要。最近检查取成功推进交易日的操作时间（UTC）。确认、暂停、恢复和归档不刷新它。尚未启动的版本持仓显示 —，已启动但未持仓显示 0 股。下一条件取自模拟器，暂停时仅展示恢复后的条件。失败由操作者登记。无定时任务、自动刷新或真实交易。推进后导出新文件查看。
- 绩效按原成交的截止秒统计。与监控同页时仅支持 paper 模式及 UTC。绩效截止日早于模拟进度时，两处持仓可能不同。只有截止范围内的原始 CSV 行与运行导出一致，且唯一分配的策略、版本、运行、数量、决定及订单均吻合，才提供双向链接。未关联成交可能是未导入、未成交、超出截止范围或证据不匹配。监控不修改绩效归因。
- 页面包含操作者、操作时间和说明，按原始记录权限保存。涉及真实账户的数据不在本演练范围内。

## 核对策略执行偏离

同时导入 paper 模式成交、分配清单和对应的模拟策略目录，总览自动增加执行偏离。沿用 --opening-flat、--time-zone UTC 和 --as-of。监控快照仍按导出时记录展示，偏离按绩效截止秒核对。没有策略目录时保留原绩效页。

### AAA 演练

~~~sh
python3.12 -BS -m maintenance.journal.examples.deviation_trial private-journal/execution
~~~

选择一个新目录，打开其中三份离线报告。使用合成模拟记录，未接入真实账户。

1. monitor.html 以原回放导出作为对照，标明成交与回放原行相同。1 月 6 日按 100 USD 买 50 股。1 月 8 日触发 98 USD 止损，开盘已跌至 97 USD，按两者较低价模拟卖出 50 股。两项一致。
2. gap.html 改用单独编写的 observed.csv。A03 的 25 股缺少分配，整轮待核对。可进入补交分配查看证据缺口。
3. deviation.html 已补齐归因并关闭分配案件。买入一致，止损卖出分两笔，20 股按 97.00、25 股按 96.64，均价 96.80 USD。比预期少卖 5 股，导入记录仍持有 5 股。已卖出部分少收 9.00 USD，再扣费用 0.45 USD，影响为 −9.45 USD。未卖出部分的盈亏未计入该数值。

展开原定规则查看策略卡与决定摘要，点击版本和运行历史查看交易及操作。点击 A02 或 A03 查看 CSV 原行，可返回执行对照。仅与本轮成交有关的案件显示分配复核入口。关闭分配案件不会豁免偏离。可在仓库根目录按以下方式重新导出。

~~~sh
D=private-journal/execution
python3.12 -BS -m maintenance.journal.strategy_overview \
  "$D/observed.csv" "$D/deviation.json" --opening-flat \
  --time-zone UTC --as-of "2026-01-08 23:59:59" \
  --lifecycle "$D/desk" --lifecycle "$D/beta" \
  --desk "$D/review" --case-id allocation-aaa --key "$D/review/keys/check.key" \
  --output-html "$D/checked.html"
~~~

### 规则与证据边界

- 当前仅支持 next-open-stop.v1。每次运行最多一次开盘买入、一次止损卖出。已确认版本与固定日历重放产生规则预期。收盘失效只记录判断。模拟导出时间的秒数仅用于排序。按 UTC 交易日核对，不判定盘中是否准时、延迟秒数或成交原因。
- 对照限于分配清单声明的运行，按账户、组合、策略、版本、运行、决定摘要及标的核验。独立导入可使用不同的成交和订单编号，原始编号留在追溯记录中。监控页直达原始成交的链接仍要求原行及分配完全一致。仅靠模拟输入无法验证外部执行真实性。
- 同一运行按买卖方向分别合并拆单，核对交易日、分配股数、各笔成交价及费用。股数和均价差均为导入减预期。价格及费用影响按导入数量计算，买入使用预期价减成交价，卖出使用成交价减预期价，再减精确分摊的费用。逐笔按有理数计算，非有限小数可显示为分数。影响不含未成交部分的估值，不能与策略盈亏直接相加。
- 证据不足时保留待核对原因。整次运行被阻断计一项，其余按买卖动作计数。规则有动作却未见成交时不推断漏单。规则外成交单列，不估算价差。截止时仅见部分成交，数量差异反映当时的导入覆盖，无法据此确定最终成交量。未完成的回放若有超出最近检查日的成交，须先核对回放进度。缺归因时沿用[补证与独立复核](EXCEPTION_CASES.md)。

## 独立复核

使用[脱敏复核包](REDACTED_REVIEW.md)导出规则、成交、分配、绩效、执行偏离和可选案件。收件人用独立核验器离线复算，生成脱敏核验页。
