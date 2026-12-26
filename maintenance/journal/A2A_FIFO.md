# 本机只读成交核验

这是 [Agent2Agent 1.0 JSON-RPC](https://a2a-protocol.org/latest/specification/) 的实验子集。用仓库自带合成 ZIP 验证一次委派。仅用于受信任的本机演练。服务不访问券商、外部 URL 或账户，也不执行交易。

## 双进程试跑

在仓库根目录为客户端单独创建 Python 3.12 环境。安装可选 SDK 需要网络。普通 Journal 核验、服务与原有离线测试不依赖 SDK。以下命令适用于 macOS 和 Linux。

```sh
python3.12 -m venv private-journal/a2a-client
private-journal/a2a-client/bin/python -m pip install 'a2a-sdk==1.4.1'
private-journal/a2a-client/bin/python -m maintenance.journal.examples.a2a_fifo_trial
```

脚本启动标准库服务，生成一次性令牌，使用临时目录，退出时停止服务。客户端按 Agent Card 选择接口，先提交预记 SHA256，缺件时在原任务补件，查询并重试，独立调用同一版本的严格复核器比对 JSON 与 HTML。预期三段 FIFO，净额 1.61 USD，费用 0.39 USD。原件改动后以新消息创建新任务，预期得到摘要差异。缺少令牌和持错误令牌的请求应被拒绝。标准输出记录客户端结果，标准错误记录服务端访问事件。两者均应留在本机。

## 接口与边界

- 手动演练时先通过环境变量 `JOURNAL_A2A_TOKEN` 提供独立高熵临时令牌，例如由 Python `secrets.token_urlsafe(32)` 生成。运行 `python3.12 -BS -m maintenance.journal.a2a_fifo private-journal/review.zip --caller synthetic-client`，标准输出给出本机回环地址。指定私有目录内唯一的合成内层 ZIP，限 1 MiB。客户端不能提交任意路径或 URL。请勿转发端口或共用令牌。
- 从 `/.well-known/agent-card.json` 获取公开说明。向卡片声明的 `/a2a` 发送 JSON-RPC 2.0 POST，使用 `A2A-Version: 1.0`、`Content-Type: application/json` 和 Bearer 令牌。仅支持同步 `SendMessage`、`GetTask` 和等待补件时的 `CancelTask`。请求上限 16 KiB。
- `SendMessage` 的用户消息提供唯一 `messageId` 和一项 `parts`，其中 `data` 含 `evidenceId` 固定值 `review` 以及 `expectedSha256` 的小写十六进制预记摘要。缺件返回 `TASK_STATE_INPUT_REQUIRED`，在指定位置补齐后使用新消息 ID、原 `taskId`、原 `contextId` 及相同证据参数继续。查询和取消使用任务 `id`。同一消息和相同参数重试返回当前任务，内容变更应另建任务。单进程最多 64 个不同消息，重启清空。
- 完成状态下先看结果的 `outcome`。仅 `verified` 带严格 FIFO 复核回执与内联 HTML。摘要或内容不符产生 `discrepancy`，文件读取故障等返回 `TASK_STATE_FAILED`。输出摘要 `resultSha256` 对 JSON 数据部分按 Python 的键排序、ASCII 转义、无额外空格编码计算。HTML 按原字节计算。调用方应与可信来源的摘要对照。
- 令牌只隔离单次本机会话，`--caller` 为操作者提供的标签。无多租户身份认证、持久化、推送、流式、全协议一致性或生产级网络防护。两进程独立执行，共用同一复核算法。核验只覆盖输入一致性，不能证明账户真实性。

[更多只读服务与评估方法](AGENT_EVALUATION.md)介绍按进程固定的账户绩效、策略归因与回放日历核验。
