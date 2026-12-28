# World Monitor 只读试点 · 美国月度失业率

从仓库根目录使用 Python 3.12 标准库运行。输出目录必须尚未创建。

~~~sh
python3.12 -BS -m maintenance.journal.examples.macro_trial macro-demo
python3.12 -BS -m maintenance.journal.world_monitor macro-demo/revision.json \
  --sha256 "$(cat macro-demo/revision.sha256)" --as-of 2026-01-05T15:00:00Z
~~~

打开 `macro-demo/index.html`。所有示例时间、数值和响应均为合成。原件含完整模拟历史，只用于事后复查。独立核对命令返回 0 表示指定月份均有双侧证据，1 表示有缺口，2 表示输入或摘要无效。

| 场景 | 应看到的结果 |
| --- | --- |
| 正常、重复 | 三平台 11 笔成交各关联一次。重复响应保留两次请求，沿用首次核对时间。 |
| 修订 | 1 月 5 日三笔引用 5.1%，6 日取得修订后其余八笔与 30 日简报引用 5.2%。新公告已取得但缺当版观测期间停用该月。 |
| 迟到 | 响应晚于 North 首笔一秒，只关联其余十笔。 |
| 限流 | 429 和等待秒数可查。无历史原件时零关联，不自动重试。 |
| 断网重放 | 只读此前留存的响应，保留原始取得时间。 |
| 时间未知、历史缺月 | 缺发生时间时不采信。两个月仅一个月可核时显示 1/2，缺月不填零。 |

## 证据路径

[交易员简报](TRADER_BRIEF.md)的 export 与[跨市场研究](CROSS_MARKET.md)命令都可以追加以下参数。无参数时沿用原有流程。生产留存应从独立可信记录取得摘要。样例同目录摘要只演示复算。

~~~sh
--macro macro-demo/revision.json --macro-sha256 "$(cat macro-demo/revision.sha256)"
~~~

在简报按报告截止时点查看 `macro.events`。在成交卡点击宏观事件，通过 `context.events` 查 `evidence`，核对发生、公开、双侧取得时间以及原稿和响应的各自时间。市场报告另有截止时点的宏观概览，不能据此倒推早期成交。宏观背景适用于当时身份已知的股票和现货。启用时原 CSV 的事件编号不能使用 `wm-` 前缀。缺口见 `macro.gaps` 和逐笔 `context.macro_gaps`。固定风控、偏好、策略绩效、成交归因、收益、费用和原有完整性判定独立计算。

## 本机留存契约

- 只读本地 UTF-8 JSON，无网络、账户操作、密钥或自动刷新。格式见示例原件。顶层为 `journal.unrate.v1`，mode 区分 synthetic 与 recorded。start、end 为本地核对月份，双端包含，最长 24 个月。query 固定为 `https://api.worldmonitor.app/api/economic/v1/get-fred-series?series_id=UNRATE&limit=24`。上游查询按条数限制，不支持据此断言日期范围全覆盖。
- attempts 按取得时间 at 排序。200 的 body 保留原始响应文本，按[查询定义](https://github.com/koala73/worldmonitor/blob/main/proto/worldmonitor/economic/v1/get_fred_series.proto)及[数据字段](https://github.com/koala73/worldmonitor/blob/main/proto/worldmonitor/economic/v1/economic_data.proto)读取 series、seriesId 或 series_id、Monthly、Percent 和 observations。每条日期为统计月首日，百分数可精确表示到小数一位。最多 24 条。403、offline 只记时间和状态。429 另记 retry_after 整秒，过早重试的记录会被拒绝。这里核对的是请求记录，未验证托管限流策略。
- releases 独立摘录 [BLS 历史公告](https://www.bls.gov/bls/news-release/empsit.htm) 的初值或 Table A 修订，按 [FRED UNRATE](https://fred.stlouisfed.org/series/UNRATE) 对应季调月度 LNS14000000。recorded 要求 BLS 存档网址，公开日与文件日期一致。时间均为 UTC 整秒。occurred_at 为有证据的发布事件发生时间，published_at 为公开时间，obtained_at 为取得原稿凭据的时间。仅有日程或解禁时刻时，不能臆填实际发生时间。未知用 null，缺取得时间的记录不进入报告。
- 先按截止秒筛选，再选当时已知的最新公告。同一版原稿冲突、时点不明或没有公开后取得的匹配观测时，该月停用。如缓存返回旧值，需等到严格更晚且一致的观测。关联时间取原稿与匹配响应取得时间的较晚者，等于截止秒可用。每月只展示一个版本，无法由最新缓存推断未保存的旧版本。
- ref 中的 release.index 指向 releases 数组，凭据摘要按 value 格式化为一位小数字符串后以项目规范 JSON 编码，排除派生的 index 和 sha256。attempt 对应 attempts 数组，响应摘要针对 body 的 UTF-8 字节，point.pointer 定位解码后的观测。下标从零开始。摘要只能核对内容，采集时间与来源真实性仍依赖外部留存证据。
- 外部授权、实际响应格式、托管覆盖、留存与再分发条件需独立确认。不要发布真实留存包或含其内容的报告。

## 与当前组合一起验收

~~~sh
python3.12 -BS -m maintenance.journal.examples.combined_macro macro-check
python3.12 -BS -m maintenance.journal.examples.combined_macro macro-check --verify
~~~

从仓库根目录运行，首次使用新目录。打开 `macro-check/index.html`。在「修订」的逐笔关联中选 North T1，进入宏观事件卡，核对原稿编号、请求编号、观测位置、取得时间及两侧摘要。事件卡下方可反查采用该版本的成交。成交卡也可跳到[原组合](P3_INTEGRATION.md)对应的结单、身份、版本和审计记录。简报与市场报告分别以 1 月 30 日 15:00 和 2 月 1 日 00:00 UTC 为截止时点。

`trace.json` 按场景记录原件摘要、两个报告时点和 11 笔成交的版本、引用或缺口。release 指向模拟采集原件中对应的原稿记录，body 指向留存响应字符串，point 是解码后响应内的观测路径。即使缺证也可从成交编号回查原组合。采集原件包含完整历史，不能据此把后来取得的记录用于先前成交。

当前组合以已复核的 paper-01 快照和两项偏好重建简报，保留单标的 25% 上限及现金 35% 下限。逐项比对宏观以外的简报内容。市场侧复用同一份已授权的模拟账本及原研究输入，核对成交上下文、持仓、费用和收益保持不变。原试点八份采集原件、八份市场报告与八个简报宏观区块按规范 JSON 摘要锁定。只读复算核对原组合 223 个固定文件及新增 50 个文件，拒绝替换或混入其他输出。目录包含所有者证据，仅供本机复核。

托管工作流只重放模拟输入，不请求外部服务。真实采集、修订覆盖、授权与再分发范围仍须另验。
