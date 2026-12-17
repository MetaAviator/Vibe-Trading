# 统一策略总览

在仓库根目录用 Python 3.12 标准库生成单文件离线 HTML。每份总览对应同一个账户、组合、模式、时区和截止秒。支持标准九列美元美股多头 CSV 和[分配清单](STRATEGY_ATTRIBUTION.md)，模式为合成、模拟或回测。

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
