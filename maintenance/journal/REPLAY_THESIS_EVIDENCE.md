# 交易回放判断与离线复核

在 Web 的 **模拟交易 → 交易回放** 使用内置合成案例，或导入有权使用的 USD 日线快照。展开「记录判断」，填写理由、预期方向、观察交易日数和失效价。选择模拟做多或跳过时，页面保存当时的判断和参考收盘价。

1. 在揭晓下一日之前点「下载锁定判断」。用下面的命令记下 `decision_sha256`，供接收方通过独立记录核对。保留原文件字节。
2. 到观察期最后一日点「下载复核证据」。结果文件含原判断的精确 JSON 字节、观察期内逐日收盘、方向结果与首次触发失效价的日期。
3. 在另一台机器上，从可信版本取得 `replay_thesis_evidence.py`。将它与结果文件放在同一目录，仅用 Python 3.12 标准库即可复算。

```sh
python3.12 -S replay_thesis_evidence.py fingerprint replay-thesis-decision.json
python3.12 -S replay_thesis_evidence.py verify replay-thesis-review.json --expected-decision-sha256 '<在揭晓前记录的 SHA256>'
```

若另存过结果文件的 SHA256，可再传入 `--expected-review-sha256`，核对交接前后的结果文件字节。Windows PowerShell 可把两条命令的 `python3.12` 换成 `py -3.12`。

## 核对导入的原始行情

在 HTTPS 或本机环回地址导入日线快照时，浏览器可为原文件生成 SHA256。快照信息显示摘要，判断文件同时记录它。此类证据需要原始文件才能复算。

```sh
python3.12 -S replay_thesis_evidence.py verify replay-thesis-review.json \
  --expected-decision-sha256 '<在揭晓前记录的 SHA256>' --snapshot original-ohlcv.json
```

保留原文件字节，包括编码和换行。复核人核对快照的标的、来源、复权口径及决策截止日，再从原文件按日期选出参考价和最先出现的观察日。成功时输出 `snapshot_checked: true`。内置案例、旧版证据和无法计算摘要的浏览器仍可用相同验证器核对观察结果。

验证器核对参考收盘、金额单位、严格递增的观察日、观察数、到期涨跌和首次失效日期。例如在 DEMO-A 用上涨、两个观察日、45.00 USD 失效价，预期参考价 45.80 USD，观察期末 47.30 USD，涨幅 **3.28%**，未触发失效。

证据包含判断原文和行情来源标识，文件只保存在浏览器指定的下载位置。原始行情文件单独保存和移交。预记哈希用于核对判断字节，保存时点来自操作记录。观察日是快照中的日线行。行情供应方数据的真实性、交易日历完整性和模拟成交盈亏需各自的证据核验。
