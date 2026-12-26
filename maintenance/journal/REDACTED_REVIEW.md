# 策略脱敏复核包

适用于[统一总览](STRATEGY_OVERVIEW.md)的本机 paper 模拟、UTC 和期初空仓。发送方从本机记录导出数据 ZIP。复核人用另行取得的核验器和 Python 3.12 标准库独立复算，无须原仓库、账户、案件目录、密钥、网络或第三方依赖。

## 复核人

从可信来源取得 verify.pyz，核对程序本身的 SHA256。向发送方通过独立可信渠道取得整包 SHA256，将下面的 PIN 替换为该值。保持 ZIP 原样，无须解压。Windows 可用 py -3.12。

~~~sh
python3.12 -I -S verify.pyz review.zip --expected-sha256 PIN --output-html checked.html
~~~

成功时退出 0，打印整包摘要、成交覆盖、偏离计数及案件状态。checked.html 必须为新文件。打开它查看规则、近 30 日和累计绩效、成交、偏离与复核步骤。缺归因时将包内代号和问题反馈给原记录保管人。不要把代号写回原始分配清单。

- 省略 --expected-sha256 只检查内部一致性。若有人替换全部输入并重算所有结果，仅靠包内摘要无法识别。随包附送的摘要不能独立证明发送方身份。
- 未匹配指定摘要、成员异常、复算不一致或复核顺序错误时退出 2，不发布核验页。不从证据 ZIP 执行代码或解压到文件系统。
- 核验通过表示可以用所给证据重现结果。待补证或有偏离的包也能通过一致性检查。单独核对覆盖和结论。复核角色使用代号，无法证明真人身份、源账本真实性、证据完整性、当前审批时效或真实成交。

## 发送方与 AAA 演练

在已核对的源码目录根部生成独立核验器。可由复核人自行从同一提交构建。程序按清单打包指定源码、静态资源和许可证，证据 ZIP 不包含核验器。

~~~sh
D=private-journal/share
python3.12 -BS -m maintenance.journal.strategy_review verifier --output private-journal/verify.pyz
python3.12 -BS -m maintenance.journal.examples.deviation_trial "$D"
python3.12 -BS -m maintenance.journal.strategy_review export \
  "$D/observed.csv" "$D/deviation.json" --opening-flat --time-zone UTC \
  --as-of "2026-01-08 23:59:59" --lifecycle "$D/desk" --lifecycle "$D/beta" \
  --desk "$D/review" --case-id allocation-aaa --key "$D/review/keys/check.key" \
  --output-zip private-journal/review.zip
~~~

从 export 输出取 bundle_sha256。在本地也可执行下列命令核对。演练目录包含原件、操作说明及角色密钥，请勿一并交给复核人。

~~~sh
python3.12 -BS -m maintenance.journal.strategy_review verify private-journal/review.zip \
  --expected-sha256 PIN --output-html private-journal/checked.html
~~~

1. 查看版本 V1 和止损卖出。跳空日规则价 97 USD，导入两笔共 45 股，均价 96.80 USD，费用 0.45 USD，已成交的价格及费用影响为 −9.45 USD。剩余 5 股，因此这轮未计入平仓样本。
2. 从 F3 打开脱敏成交行与分配复核，可核验缺 25 股、补交、审批及关闭。完整重放五步。分配结案不消除执行偏离。
3. 另用 full/fills.csv 和 full/allocations.json，不带 --desk、--case-id、--key，另存基准包，可验证两项一致和一笔 −150 USD 平仓。用 observed.csv 和 gap.json 省略同三项可重现缺口，案件不随该快照导出。

## 数据范围与隐私

- 每个包仅对应一个账户、组合和截止时点。沿用总览的 --expected-manifest-sha256、--lifecycle-head 和 --head，可固定原清单、各策略历史和案件。须提供对照涉及的全部已确认策略版本。未提供案件时复核记录为空，不能以此推断已复核。提供案件时只接受与成交、时点、时区、最新分配完全对应的分配案件。
- fills.csv 按成交顺序重建，交易时间归零，仅保留 UTC 日期和同日次序。保留价格、股数、费用、方向。allocations.json 含逐笔分配。strategies.json 含包内版本、规则、决定参数及核对所需的已检查交易日、开盘和最低价。按截止时点截取，未导出未引用的策略目录或整份快照。
- review.json 含操作代号、相对时间、分派、审批期限和逐版脱敏清单。review-results.json 给出重放结果。用内存库复查角色分离、版本、补交、审批和关闭时效。performance.json 与 deviation.json 由同一组脱敏输入重新计算。manifest.json 覆盖全部其他成员。核验器按固定顺序重建 ZIP 并逐字节比较，限制 128 MiB，单份 JSON 限 16 MiB。不要重压缩。
- 账户和组合字段统一替换为 hidden。策略、版本、标的、运行、成交、订单、决定、人员和案件只用包内代号。原始文件、标识映射、原摘要、密钥、路径、备注及自由文本均不随包导出。核验页的 CSV 行号、事件和文件摘要仅指脱敏副本。
- 代号化仍保留复算所需的交易与价格特征，存在关联识别风险。ZIP 未加密。只向有权接触这些数据的复核人提供，导出前确认相关行情和交易记录允许传递。受限行情和真实账户不用于本演练。
