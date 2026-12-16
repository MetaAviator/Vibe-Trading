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
