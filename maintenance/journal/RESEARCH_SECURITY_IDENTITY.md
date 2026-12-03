# 复核研究包的证券身份

已有 [研究包 ZIP](RESEARCH_BUNDLE.md) 如果绑定了本机采集清单，可用同一清单的 `tickers` 原件复核供应商永久标识。Sharadar 在 TICKERS 中用 `permaticker` 标识其数据集中的证券。价格表和基金表分别匹配。 [Sharadar 字段说明](https://sharadar.com/prices)

```sh
python -m maintenance.journal.research_security_identity \
  private-journal/research.zip \
  --manifest private-journal/pull_manifest.json \
  --tickers private-journal/tickers.csv \
  --expected-id "$RECORDED_PACKAGE_ID" \
  > private-journal/security-identity.json
```

先验证 ZIP 和已另记的包 ID，再核对清单 SHA256 与 ZIP 记录一致。随后核对 TICKERS 的 SHA256、大小、字段和行数。只用 `stocks` 中相同代码且价格覆盖与包内观测区间相交的记录。只有一个候选覆盖整个观测区间时，收据才输出供应商 ID。两个区间相交的候选、窗口跨越代码复用、缺失日期或没有候选时，收据保留对应状态。供应商价格覆盖区间用来判断候选，并不记录证券身份每次生效的日期。

收据记录两个快照各自的采集时间原文。缺少时区时标为未知。两份文件属于同一个已存档采集清单，时间字段来自原记录。历史时点可用性、交易所或其他供应商的身份交叉认证仍需独立证据。

校验失败时退出码为 2。成功输出不含价格行或本机绝对路径。授权行情、快照及收据放在本机忽略目录。公开测试使用合成数据。
