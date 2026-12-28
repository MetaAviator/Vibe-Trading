# 按接收方共享单个策略版本

沿用[统一策略总览](STRATEGY_OVERVIEW.md)的 AAA、BBB 模拟成交和分配清单。使用 Python 3.12 标准库，在仓库根目录运行。

~~~sh
python3.12 -BS -m maintenance.journal.examples.sharing_trial share-demo
~~~

打开 share-demo/owner/index.html 检查 17 条审计记录。演练临时创建两位接收方和一个所有者，按固定模拟时钟运行。所有者页面链接到三次成功读取的脱敏副本。**整个演练目录含私有原行，只供所有者核对。** 单个接收方副本只包含自己的 index.html 与 index.json。

| 授权 | 接收方代号 | 版本 | 近 30 日样本 / 净收益 | 历史样本 / 净收益 | 历史费用 |
| --- | --- | --- | --- | --- | --- |
| G1 | research | Alpha v2 | 1 / 10.00 | 1 / 10.00 | 0.00 |
| G2 | review | Beta v1 | 1 / −10.00 | 2 / −8.10 | 0.10 |
| G3 | review | Alpha v1 | 0 / 0.00 | 1 / 0.95 | 0.05 |

金额为 USD。期初空仓，按平仓日统计至 2026-01-31 15:00:00 UTC。近 30 日从 1 月 2 日起，历史仅含导入记录。零样本胜率为空，未同时出现盈亏时赔率为空。只统计完整归因的已平仓样本。固定样例中 Beta v1 的历史胜率为 50.00%，赔率为 0.1900。小样本无法证明长期表现。

## 逐条核对

- 接收方从统计窗口跳至 S 编号的已平仓样本，再核对 E 编号的买卖方向和分摊费用。编号仅在该次授权内有效。保留策略名、版本和统计截止时间，移除账户、组合、接收方、原始成交编号、证券代码、成交时刻、价格、数量、订单及其他版本。金额和小样本仍有再识别风险。
- 例如读取 #6 对应授权 #2。Beta v1 的 S02 / E04 经所有者页面可追到 F05、原始 CSV 第 6 行、分配清单第 8 项以及运行、决定和订单。F05 同时归属 Alpha v2，接收方只能看到本版本的分摊。所有者通过各次授权的源文件和清单 SHA256 核对原件。
- 所有者可将接收方 index.json 原始字节的 SHA256 与读取记录中的 result_sha256 对照。JSON 保存精确费用分数。授权记录还固定脱敏快照和私有证据各自的 SHA256。审计 JSON 中的 previous 指向上条记录的 hash。对移除 hash 后的事件按 UTF-8、键名排序、不转义中文、无多余空格的 JSON 计算 SHA256，即得该条 hash。
- #4 尚未生效。#5 至 #7 在生效秒成功。#8 至 #13 分别拒绝其他接收方、其他版本、其他策略、无效凭据、越权查阅审计及越权撤销。#14 由所有者撤销 G1，#15 原接收方重读被拒绝，#16 在到期秒读取 G2 被拒绝。#17 是所有者查阅审计。

## 本机命令

在受信的所有者进程中运行。以下演练日期需覆盖实际本机 UTC 时间。仅支持随库模拟样例。初始化、授权和读取均无需联网。

~~~sh
python3.12 -BS -m maintenance.journal.strategy_sharing init share-desk --recipients research review
python3.12 -BS -m maintenance.journal.strategy_sharing grant share-desk \
  --key share-desk/keys/owner.key --grant-id G1 --recipient research \
  --strategy Alpha --version 2 --starts 2026-02-01T00:00:00Z --expires 2027-02-01T00:00:00Z
python3.12 -BS -m maintenance.journal.strategy_sharing read share-desk \
  --key share-desk/keys/research.key --grant-id G1 --strategy Alpha --version 2 --output share-copy
python3.12 -BS -m maintenance.journal.strategy_sharing revoke share-desk \
  --key share-desk/keys/owner.key --grant-id G1
python3.12 -BS -m maintenance.journal.strategy_sharing read share-desk \
  --key share-desk/keys/research.key --grant-id G1 --strategy Alpha --version 2 --output share-retry
python3.12 -BS -m maintenance.journal.strategy_sharing audit share-desk \
  --key share-desk/keys/owner.key --output share-audit
~~~

第二次读取应返回 3，且不创建 share-retry。成功返回 0，输入输出或完整性错误返回 2。读取和审计必须输出到私有目录外的新目录。请勿分发 share-desk、密钥和 share-audit。接收方代号区分大小写，使用 1 至 32 位英文字母、数字、下划线或短横线，首字符为字母或数字。owner 和 unknown 保留。

## 授权和审计边界

- 每个授权编号仅能签发一次，绑定单一接收方、策略、版本、有效期及签发时的绩效快照。缺归因时不签发。变更版本或续期需新编号。接收方由独立随机密钥识别，读取命令不接受自报身份或访问时间。起始秒有效，到期秒失效。
- 读取与撤销在同一 SQLite 写事务队列中按序处理。每次读取都复核权限、快照和证据，成功和拒绝均先提交审计，再返回结果。拒绝原因仅在所有者审计里显示。日志记录的是访问决定，无法确认副本是否写入或送达。命令解析、文件预检失败和无法提交事务的请求不会生成成功的访问记录。
- 本机以独立密钥对成员配置及审计链末端计算 HMAC。审计损坏、写入失败或时钟倒退时停止提供数据。假定本机所有者、私有目录和系统时钟可信。无法防止整个目录回滚、有本机文件权限者直接复制或密钥转交。未验证真人身份、线上服务及远程传输。
- 撤销和到期仅阻断之后的读取。已导出的静态副本仍可查看，无远程销毁能力。

## 组合验收

在仓库根目录使用 Python 3.12。生成时指定新目录。

~~~sh
python3.12 -BS -m maintenance.journal.examples.combined_sharing sharing-check
python3.12 -BS -m maintenance.journal.examples.combined_sharing sharing-check --verify
~~~

打开 sharing-check/index.html。此页和旁边的 JSON 仅供所有者使用。每项分配可从读取编号和 E 编号定位脱敏样本、授权、成交原行、分配清单与平仓复盘。例如 #6 的 E04 对应 Beta v1 的分配 #8，不能与同一成交的 Alpha v2 分配 #7 混用。17 条记录逐条链接到审计页。

本例沿用同一批 AAA、BBB 成交，按原件和分配摘要关联交易员简报。简报截止 1 月 30 日，近 30 日从 1 月 1 日开始。共享截止 1 月 31 日，近 30 日从 1 月 2 日开始。本例两个边界均无新增平仓。逐个版本核对两个窗口的样本、原行、分摊费用与净收益。多资产研究沿用独立成交，不计入共享绩效。

复算时重新演练授权、读取、拒绝和撤销，核对 126 个固定文件及三个副本目录的内容。运行密钥和授权库只在临时目录中创建。原组合还包含本地动态模拟材料。整个目录不可作为接收方副本。接收方仅查看对应的 alpha2、beta1 或 alpha1 两文件副本，已保存副本不能被撤回。
