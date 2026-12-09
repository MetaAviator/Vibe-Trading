# 决定卡独立试用记录

你会做两轮合成日线回放。先记下自己的规则，再根据首日收盘和持仓决定是否申请退出。需要 Python 3.12，不用连接券商或输入账户资料。

## 开始

1. 按顺序做 A 和 B。分别下载事前包，在单独的目录解压并打开包内 README。每轮从打开 README 开始计时。
2. 照 README 填卡片，把生成的 `card_sha256` 发给主持者。收到对应揭晓包后，再按 README 运行。
3. 看到首日状态时，**在输入 `exit` 或 `hold` 前**先填下方「选择前」三栏。在主持试用中，可先把这三项发给主持者。提交选择后，再填「复核后」。

[A 组事前包](https://raw.githubusercontent.com/MetaAviator/Vibe-Trading/24259d5fab6acb184180f250ea00ebb2a7b69539/maintenance/journal/decision-card-practice-starter.zip) · [B 组事前包](https://raw.githubusercontent.com/MetaAviator/Vibe-Trading/24259d5fab6acb184180f250ea00ebb2a7b69539/maintenance/journal/decision-card-practice-transfer-starter.zip)

## 每轮各填一份

| 何时填 | 记录项 | 你的记录 |
| --- | --- | --- |
| 开始 | 轮次 A 或 B、设备的操作系统、Python 版本 | |
| 揭晓前 | 用自己的话写一遍这轮规则。什么时点、什么条件、准备做什么 | |
| 揭晓前 | 卡片摘要与从打开 README 至生成摘要的耗时 | |
| 选择前 | 第一日你看到的收盘价和持股数 | |
| 选择前 | 你判断规则是否触发，以及判定依据 | |
| 选择前 | 你准备输入的动作 `exit` 或 `hold` | |
| 复核后 | 系统复核的实际选择、是否遵守，以及你如何核对 | |
| 复核后 | 模拟盈亏金额及口径。用一句话说明为何属于已实现盈亏或期末估值 | |
| 复核后 | 从打开 README 到复核输出的总耗时。另记等待揭晓包的时间 | |
| 复核后 | 是否获得协助、卡在哪一步、选择前是否已看到完整行情 | |

卡住时记下最后完成的步骤，以及从哪一步开始需要帮助。可以只回传表内的练习数据和观察。原卡片、阅读笔记和完整终端输出可以留在自己的设备。
