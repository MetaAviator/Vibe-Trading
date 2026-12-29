# Bitcoin Core 只读 BTC 模拟对账

从组合中的 Orbit 三笔已结算样例取方向、数量与时间，另建一份合成 BTC 账本和两份模拟节点记录。原始资产仍是 XCO/USD。两者仅共享样例模板，交易所结单不能证明链上转账。BTC 金额与矿工费不计入原组合收益。原 [Kronos 组合](KRONOS_STRESS.md)完整保留在 `baseline/`。

## 离线复算

在仓库根目录用 Python 3.12 和标准库运行。首次生成须使用新目录，第二条命令只读重算并比对全部固定文件，改动、遗漏或多余的证据会导致失败。

```sh
python -BS -m maintenance.journal.examples.combined_btc btc-demo
python -BS -m maintenance.journal.examples.combined_btc btc-demo --verify
python -BS -m unittest -v maintenance.journal.tests.test_btc_integration
```

打开 `btc-demo/index.html`。选择 T1、T2 或 T3，可回查 Orbit 原成交、结单和本例的独立账本记录。展开 A、B 的回执，按交易编号比对输入、收款、找零和手续费，再跳到对应节点的区块头和期初、期末扫描结果。

机器复核从 `trace.json` 选择场景及交易编号。例如 `index.entries.T2.nodes.A` 的 receipt 和 header 指向 `index.input.json`，result 指向 `index.json`。路径按 JSON Pointer 读取。原始证据缺失时先查该场景的 issues，不将缺值作零。460 个固定文件中有 420 个来自原组合。

## 样例预期

仅跟踪一个模拟脚本，每笔一个输入、两个输出。金额用整数聪核对。用前序输出金额减全部输出重算网络费，按输入归属确定承担方。逐笔移除已花费输出、加入属于该脚本的输出，最终按交易编号和输出序号对账。

| 交易 | 入块高度 | 高度 104 的确认数 | 网络费（聪） | 本账户变化（聪） | 余额（聪） |
|---|---:|---:|---:|---:|---:|
| 期初 | 100 | — | — | — | 1,000,000 |
| T1 收款，对方付费 | 101 | 4 | 1,000 | +25,000,000 | 26,000,000 |
| T2 付款 | 102 | 3 | 2,000 | −20,002,000 | 5,998,000 |
| T3 付款 | 103 | 2 | 1,500 | −1,001,500 | 4,996,500 |

本账户承担 3,500 聪。期末两个未花费输出分别为 1,000,000 和 3,996,500 聪。两次确认仅是本例门槛。在高度 103 时 T3 只有一次确认，不能给出已核实余额。

| 场景 | 核对点 |
|---|---|
| index | 两节点与账本一致，给出 verified_sat |
| early、pending、reorg、lag | 深度不足、未入块、移出主链、节点高度不同 |
| absent、identity、late | 回执缺失、编号不符、取证超过截止时间 |
| no_fee、no_prevout、offset | 缺费用、缺前序输出、两笔各差一聪且方向相反 |
| balance、swapped | 余额差一聪、等额替换未花费输出 |

后 12 案的 verified_sat 均为空。测试通过代表正确识别预期差异。

## 范围

只用合成 regtest 数据。字段参考 Bitcoin Core 30 的 [getrawtransaction](https://bitcoincore.org/en/doc/30.0.0/rpc/rawtransactions/getrawtransaction/)、[getblockheader](https://bitcoincore.org/en/doc/30.0.0/rpc/blockchain/getblockheader/) 和 [scantxoutset](https://bitcoincore.org/en/doc/30.0.0/rpc/blockchain/scantxoutset/)，仅保留核对所需字段，以十进制字符串表示 BTC。模拟编号、区块和快照均人工构造。程序不连接节点、不读钱包或密钥、不签名、不广播。未验证真实链、完整钱包余额、混合归属输入或生产接口兼容性。
