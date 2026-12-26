# 安装 Journal Lab / Install Journal Lab

在本机生成可复算的报告，核对成交价、费用、复权口径与净盈亏。这页安装的是离线复盘工具所需的最小 Python 环境。完整交易智能体的安装见[上游快速安装入口](../../README.md#one-line-install-pypi)。

如果已有 Python 3.12，可先下载约 43 KB 的样例直接复算；这个入口无需安装 pip 依赖。[先核对一份报告](SYNTHETIC_REPLAY.md#先核对一份报告)

## 获取源码 / Get the source

确认本机可运行 `python3.12 --version`，或在 Windows PowerShell 中运行 `py -3.12 --version`。[Python 安装说明](https://docs.python.org/3.12/using/index.html)

如果从 GitHub Release 开始，请在所选版本的 **Assets** 中下载 **Source code (zip)** 并解压，或用 `git clone --branch <版本标签> --single-branch https://github.com/MetaAviator/Vibe-Trading.git` 检出同一版本。

开发版可从 GitHub [下载维护分支源码 ZIP](https://github.com/MetaAviator/Vibe-Trading/archive/refs/heads/codex/rix-journal-maintenance.zip) 并解压，或用 Git 检出。

```sh
git clone --branch codex/rix-journal-maintenance --single-branch https://github.com/MetaAviator/Vibe-Trading.git
cd Vibe-Trading
```

如果解压工具无法处理源码 ZIP 中的中文文件名，可用 `python3.12 -m zipfile -e <源码ZIP> <目标目录>` 解压。Windows 对应的命令是 `py -3.12 -m zipfile -e <源码ZIP> <目标目录>`。

以下命令从源码根目录运行。安装阶段从 PyPI 下载按哈希锁定的依赖。生成样例可离线进行，无需模型、券商连接、行情订阅或真实账户数据。

## macOS / Linux

```sh
python3.12 -m venv .venv-journal
.venv-journal/bin/python -m pip install --require-hashes -r maintenance/journal/requirements.lock
PYTHONPATH=agent .venv-journal/bin/python -m maintenance.journal.examples.synthetic_replay \
  build private-journal/synthetic-replay
```

## Windows PowerShell

使用 Python 3.12 安装程序提供的 `py` 启动器。在 PowerShell 中运行以下命令，无需激活虚拟环境。

```powershell
py -3.12 -m venv .venv-journal
& .\.venv-journal\Scripts\python.exe -m pip install --require-hashes -r maintenance/journal/requirements.lock
$env:PYTHONPATH = 'agent'
& .\.venv-journal\Scripts\python.exe -m maintenance.journal.examples.synthetic_replay build private-journal/synthetic-replay
```

## 检查结果 / Check the result

成功时终端会显示 `"net_pnl_usd": "4.00"`，并输出包 ID。用浏览器打开 `private-journal/synthetic-replay/research.html`，可核对两天的未复权价格及源快照。再次生成需要指定一个新的输出目录。

样例通过后，可[用自己的规范化成交 CSV 生成本地报告](LOCAL_TRADES.md)。

复制报告、成交 CSV 和研究 ZIP 后，可用 Python 3.12 的标准库在另一台机器复算。[独立复算步骤](SYNTHETIC_REPLAY.md#导出后独立复算)

## 在同一安装环境复核 CSV 与回放 / Check CSV and replay together

在包含 `tests/test_csv_replay_integration.py` 的组合分支，从源码根目录使用上面创建的环境。测试启用网络阻断，仅使用合成资料。

macOS / Linux

```sh
PYTHONPATH=agent .venv-journal/bin/python -m pytest maintenance/journal/tests/test_csv_replay_integration.py maintenance/journal/tests/test_trade_performance.py maintenance/journal/tests/test_strategy_attribution.py maintenance/journal/tests/test_attribution_integration.py maintenance/journal/tests/test_exception_cases.py maintenance/journal/tests/test_strategy_lifecycle.py maintenance/journal/tests/test_a2a_fifo.py maintenance/journal/tests/test_agent_evaluation.py maintenance/journal/tests/test_agent_governance.py maintenance/journal/tests/test_paired_eval.py maintenance/journal/tests/test_portfolio_limits.py --disable-socket -v
```

Windows PowerShell

```powershell
$env:PYTHONPATH = 'agent'
& .\.venv-journal\Scripts\python.exe -m pytest maintenance/journal/tests/test_csv_replay_integration.py maintenance/journal/tests/test_trade_performance.py maintenance/journal/tests/test_strategy_attribution.py maintenance/journal/tests/test_attribution_integration.py maintenance/journal/tests/test_exception_cases.py maintenance/journal/tests/test_strategy_lifecycle.py maintenance/journal/tests/test_a2a_fifo.py maintenance/journal/tests/test_agent_evaluation.py maintenance/journal/tests/test_agent_governance.py maintenance/journal/tests/test_paired_eval.py maintenance/journal/tests/test_portfolio_limits.py --disable-socket -v
```

组合测试一起核对[原始 CSV 与费用](LOCAL_TRADES.md)、[决定卡](REPLAY_DECISION_CARD.md)、[预记交易日历和退出对照](REPLAY_THESIS_EVIDENCE.md)，以及[近 30 日与累计逐单绩效](LOCAL_TRADES.md#逐单绩效与最近-30-日)。

- 闭仓模拟成交按 FIFO 复算为 38.25 USD。持有路径的 72.00 USD 是期末估值，45 股未平仓，预检拒绝导出为闭仓记录。两条路径相差 33.75 USD。
- 日线模拟成交只提供日期。测试在内存中用 `DEMO` 和 `09:30:00` 补齐 CSV 必填字段，仅用于测试。没有向真实账本写入成交。
- 独立的五笔 CSV 样例费用为 0.39 USD，三段 FIFO 合计 1.61 USD。费用缺失时阻断该 CSV。交易日历覆盖不足时停止评分和退出对照。两组证据各自复核，金额不合并。
- [多策略归因](STRATEGY_ATTRIBUTION.md)核对共享成交的分配与缺口。另以合成的 15 股和 30 股分配复算同一回放，退出净额分别为 12.75 和 25.50 USD，持有时均无完整交易。
- [交易团队异常复核](EXCEPTION_CASES.md)在同一环境检查结单、归因和回放缺日。补证前后重算绩效，覆盖独立复核、审批失效及关闭前的证据校验。
- [策略生命周期和异常复核](STRATEGY_LIFECYCLE.md)从合成规则草稿运行到止损、归因补件、独立复核和关闭，另验提前终止仍保留未平仓。
- [Agent 评估与治理](AGENT_EVALUATION.md)覆盖只读 A2A、固定分析建议、独立规则复核、案件补件、绩效和同题对照的离线反例。组合专项无需安装 SDK 或模型，托管测试只使用合成观测。
