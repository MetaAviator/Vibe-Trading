# 下一次决定卡

在新的日线回放揭晓之前记录一条练习规则。事后复核是否触发、是否按计划提交退出申请，以及模拟盈亏的计算。此流程在本机用 Python 3.12 标准库运行。

## 揭晓前记录

1. 在 Web 导入有权使用的 USD 日线快照。在交易回放选「记录判断」，选择预期上涨，设定失效价和至少两个观察交易日，锁定模拟做多判断。下载判断文件，并保存原始快照。失效价和观察长度由该判断固定。
2. 从项目根目录生成一份卡片，把 `source.reference` 改成自己看过的文章链接或本地笔记名称，把 `source.takeaway` 改成想验证的理解。`source.seen_on` 记录实际看到的日期，完整日期未知时填 `null`。

```sh
python3.12 -BS -m maintenance.journal.replay_decision_card template decision.json > card.json
python3.12 -BS -m maintenance.journal.replay_decision_card fingerprint card.json decision.json
```

单独记录输出的 `card_sha256`，随后保留卡片原始字节。此摘要绑定卡片和原判断。交给他人核对时，通过单独渠道提供预记摘要。摘要和日期分别记录文件身份和用户填写的日期。来源实际可见时间须由独立证据支持。同日来源归为 `same_day_unverified`，晚于判断日期的来源被拒绝。

首版规则为 `exit_on_first_close_invalidation`。首个观察日收盘小于或等于判断失效价且仍持仓时，排队在下一日开盘退出。首日未触发时，沿用原止损，保持至观察期末或由原止损退出。复核评估的是提交退出申请的行为，模拟成交依原有规则复算。

## 回放后复核

在观察期末下载复核文件。使用原始快照和事前单独记录的卡片摘要。

```sh
python3.12 -BS -m maintenance.journal.replay_decision_card review card.json review.json \
  --snapshot snapshot.json --expected-card-sha256 '<预记卡片 SHA256>'
```

如已通过独立渠道记录复核文件摘要，可加 `--expected-review-sha256`。Windows 使用 `py -3.12`。Windows PowerShell 5.1 若用重定向保存 UTF-8 卡片，可用 `cmd /c "py -3.12 -BS -m maintenance.journal.replay_decision_card template decision.json > card.json"`。

| 字段 | 阅读方法 |
| --- | --- |
| `process.trigger_observed` | 第一观察日收盘是否触达失效价。 |
| `process.adherence` | `followed` 表示申请日期符合计划，`deviated` 表示不同。第一日收盘已无仓或入场被拒时为 `not_applicable`。统计触发后的遵守率时，分母使用已触发且在首日收盘仍有持仓的复核。 |
| `simulated_pnl` | `realized` 为已实现，`marked` 为观察期末估值，`no_entry` 为未入场。金额为整数美分字符串，成交 ID 可回到复核原件。 |
| `source_note.available_at_decision` | 用 `null` 保留尚无独立可见性证据的状态。 |

## 使用现成的合成证据练习

从 [固定退出对照样例](https://raw.githubusercontent.com/MetaAviator/Vibe-Trading/8c2baca58c29482296425c84e640ca18fdf00328/maintenance/journal/replay-comparison-starter.zip) 解压取得 `maintenance/journal/examples/replay_run_demo_inputs/`。在支持决定卡的源码检出中，让上面的命令指向该目录下的 `decision.json`、`snapshot.json` 和需要核对的复核文件。可填写一条合成笔记，日期未知就保留 `null`。

用同一张卡复核两份原始记录。第一日收盘等于 45.00 USD，且仍有持仓。对 `manual.json`，预期为 `followed` 与已实现 38.25 USD。对 `hold.json`，预期为 `deviated` 与期末估值 72.00 USD。选下一组未揭晓的案例做实际练习，然后核对自己的执行情况。

## 未揭晓案例的独立试用

1. 下载[事前包](decision-card-practice-starter.zip)并解压。开始计时，照包内 README 填写卡片，在本机生成并单独记录 `card_sha256`。主持者可在接到摘要后再给揭晓包。
2. 下载[配套揭晓包](decision-card-practice-reveal.zip)，保持 ZIP 原样。照 README 运行。命令校验卡片摘要和揭晓包摘要。第一日收盘及持仓显示后，选择 `exit` 或 `hold` 才会显示复核结果。
3. 说明首日是否触发条件、你的行为是否符合规则，以及盈亏为已实现或估值。记录完成时间、是否获得协助，以及选择前是否已看过完整行情。试用记录可以只保留这些观察。

事前包只含锁定判断、空白卡片、文档及 Python 3.12 标准库脚本。揭晓包可在事前包之外由主持者保管。自助练习靠参与者按顺序打开文件，选择和摘要的可信时间由外部记录支持。

### 下载校验

- 事前包为 37,527 字节，SHA256 为 `d95bfdb43e8e65c61a862e3708c00da20e40b6329e8e26d4139454753c265fd1`。
- 揭晓包为 4,269 字节，SHA256 为 `dcf2891e028d3ca439dcfcea149a64c06ab759c75cd9e6e491562c587808affc`。

### 第二组迁移练习

完成第一组后，用同一条规则判断第二个未揭晓案例。先给[第二组事前包](decision-card-practice-transfer-starter.zip)，用单独解压目录保存新卡，记录新摘要后再给[第二组揭晓包](decision-card-practice-transfer-reveal.zip)。两组的摘要和文件各自绑定。

主持试用可把[参与者记录表](REPLAY_DECISION_CARD_TRIAL.md)发给对方，主持者留存揭晓包。每组分别记录完成时间、是否获得协助，以及触发、遵守和盈亏口径的解释。选择前先记录当时看到的证据、是否触发及准备采取的动作，输入后再填复核结果。

- 第二组事前包为 37,727 字节，SHA256 为 `e40058ecb6e2f57a19f129cd5c67b71f9bb4558bdf8a0e9504b2f9bdca2ab708`。
- 第二组揭晓包为 4,331 字节，SHA256 为 `859e3bd2a5c6c7495a5ca51cb19d0ac97997abb6dd4a6007ed7f673c7da5b75e`。
