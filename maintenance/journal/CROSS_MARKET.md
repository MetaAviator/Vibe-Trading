# 股票与数字资产的逐笔事件对照

沿用[只读平台演练](VENUE_SCOPE.md)中 identity 的 11 笔成交以及结算和映射证据。新增[模拟研究 CSV](examples/cross_market.csv)。只使用本机模拟数据，不连接真实平台，不执行订单。以下命令从仓库根目录运行，使用 Python 3.12 标准库。

~~~sh
python3.12 -BS -m maintenance.journal.examples.cross_market_trial research-demo
~~~

打开 research-demo/index.html。移动时复制整个目录。各页包含对应的 JSON。成交编号可跳到当时的公告、市场事件和行情，再按标识查看原始行和三个 UTC 时间。期末估值和汇率有单独的引用。演练使用临时授权和固定模拟时钟。

| 场景 | 截至 2026-02-01 00:00:00 UTC 的预期结果 |
| --- | --- |
| 完整对照 | 股票净收益 49.59 USD。数字资产净收益 1.6805 USD、0.77 EUR。按 F1 的 1.1 折算共 52.1175 USD |
| 缺汇率 | 原币净收益 51.2705 USD、0.77 EUR 均保留。折算值为空 |
| 汇率晚到 | 取得比截止晚一秒，研究内容与缺汇率相同，不能读取未来数值 |
| 汇率过期 | 保留过期原行供核对，不能用于折算 |
| 缺期末行情 | XCO/EUR 最新报价尚未取得，早期行情已过期。欧元收益和总折算值均为空，美元收益及各币费用保留 |

## 关联与估值

- 事件源是本地独立 CSV，要求 UTF-8、列名与示例一致、event_id 唯一。时间使用带 Z 的 UTC 整秒。occurred_at 表示事件发生或价格观测，published_at 表示公开，obtained_at 表示取得。取得不得早于公开。三者均不得晚于相应时点，等于边界可用。缺时间的价格无引用资格。格式错误、重复可见 ID 或取得早于公开时拒绝生成报告。
- 成交关联以成交秒为界，资产映射也必须在当时已取得。market 按资产类别，announcement 按类别和基础资产 ID，quote 另要求计价币一致。列出源中符合条件的全部公告和市场事件，detail 为摘要。未关联不证明没有事件，关联也不能证明成交原因。North 首笔成交在 15:00:00，A2 在 15:00:01 取得，故仅在之后的 North 卖出和 Harbor 的 AAA.US 买入中出现。同名 EQ-303 和 TOKEN-18 不引用 A2。
- 价格的 detail 是严格正十进制数。先筛选可见记录，再按观测时间取最新。模拟有效期 24 小时，含边界。最新观测并列、空值、非正值或失效均不采信。估值以报告截止秒为界，独立于成交关联。fx 仅认 EUR/USD 直接报价，不猜测平价或反向换算。不展示不可见研究原行。报告中的截止估值、结算和后续成交不能用于早期成交决策。
- 假设模拟月初空仓、仅买入后出售、无其他现金流。逐平台和资产身份计算。毛收益等于卖出额减买入额加扣费前余量的期末市值。净收益按扣除基础资产费用后的余量计算，再减计价币费用。返佣为负费用。已平仓且无基础资产费用时无需期末价。数值以精确分数运算，输出十进制字符串。结果包含未实现盈亏，不是收益率。费用来自成交原行，扩展四笔未独立对单。
- 样例共计费用 0.417 USD、0.03 EUR、0.00025 XCO。Orbit 的 XCO/USD 余量为 0.25 − 0.20 − 0.01 − 0.00025 = 0.03975 XCO。净收益为 −10 + 9 + 0.50 + 0.03975 × 50 + 0.003 = 1.4905 USD。基础资产费用不重复扣减。
- 原币小计按类别和计价币区分。缺持仓估值时不合计受影响的组和币种。成交不可见、映射冲突或结算待证时暂停全账估值。成交行情缺口单列，不污染有独立证据的期末估值。JSON 的 markets、native 和 positions 用 fills 引用逐笔记录，context、mark 与 fx 引用 evidence。平台 refs 和研究 ref 保留源文件物理行区间和原文。

## 在本机重新授权和读取

~~~sh
python3.12 -BS -m maintenance.journal.venue_scope init research-desk \
  --sample identity --venues north harbor orbit \
  --starts 2026-01-01T00:00:00Z --expires 2027-01-01T00:00:00Z
python3.12 -BS -m maintenance.journal.cross_market research-desk \
  --key research-desk/reader.key --feed maintenance/journal/examples/cross_market.csv \
  --as-of 2026-02-01T00:00:00Z --output research-result
python3.12 -BS -m maintenance.journal.venue_scope revoke research-desk
~~~

示例授权期需覆盖实际访问时刻。研究命令先通过原只读入口检查三平台授权，固定 demo、2026-01，再读取独立研究文件。输出到授权目录外的新目录，包含 index.html、result.json。退出码 0 表示估值及成交行情完整，1 表示有缺口，2 表示输入输出错误，3 表示拒绝访问。请保管好本机授权目录及带原行的报告。此演练信任本地目录、模拟事件时间及来源，不证明供应商真实性或信息覆盖完整性。

## 组合验收

在仓库根目录运行，首次生成使用新目录。

```sh
python3.12 -BS -m maintenance.journal.examples.combined_market market-check
python3.12 -BS -m maintenance.journal.examples.combined_market market-check --verify
```

打开 market-check/index.html。五个场景从已复核的 scope/identity.json 读取成交、结算和映射原行，恢复映射取得时间。点击研究证据可返回引用它的成交、期末持仓或汇率折算结果。点击身份与结算可核对原行。原七笔可经完整核对页进入独立费用结单，身份样例追加的四笔仅有成交行费用。没有策略分配，不写入原组合持仓。

只读复算会核验原组合、五份固定 JSON 和页面引用，输出 116 个固定文件的摘要。整个演练目录供本机所有者核对，包含不同权限和截止时间的模拟结果。请勿将目录作为限权交付包。
