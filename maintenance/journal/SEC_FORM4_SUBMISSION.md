# 从原始 Form 4 申报正文复核逐笔记录

从 SEC 申报详情保存「Complete submission text file」。用发行人 CIK、申报编号和实际取得时间复算。可提供另记的 SHA256 固定文件身份。此命令只读取本机 TXT。

```sh
python3.12 -S -m maintenance.journal.sec_form4_submission \
  maintenance/journal/examples/sec_form4_complete_submission.txt \
  --issuer-cik 420 --accession 0000000123-26-000001 \
  --retrieved-at 2026-01-07T00:45:00Z --as-of 2026-01-06T23:00:00Z
```

收据从 Form 4 或 4/A 的报头核对申报编号、申报日期和受理时间，再从所有权 XML 核对发行人 CIK、申报类型和申报期。分别输出表 I 与表 II 的逐笔行号、交易日期、申报代码、证券名称、股数、价格、取得或处置标记及脚注编号。相同日期、代码和数量的多行分别保留。注释价格缺失时显示为空，数量和价格保留原十进制文本。持仓专用行不进入交易列表。 [SEC XML 字段说明](https://www.sec.gov/info/edgar/ownershipxmltechspec-v3.pdf#page=46)

报头受理时间保留原本地钟面值，偏移留空。首次公开时间依然未知。截止点比较用户记录的取得时间。输出是申报记录的核对材料，行号与脚注可回到原文审阅。命令接受现代 UTF‑8 归档，读取上限 16 MiB。完整原文和收据均应保留以便复核。

## Web 回放的截止证据

在判断历史中选中本地快照标的，打开同一申报的时间收据。逐笔查看方式选择「截止证据」，输入本次复盘的研究截止时间，包含 UTC 偏移。例如 `2026-01-07T08:45:00+08:00`。打开 [离线截止视图命令](https://github.com/MetaAviator/Vibe-Trading/blob/d7c7544adae86d4b628174f18147ddd3120af671/maintenance/journal/SEC_FORM4_AS_OF.md) 用 `--kind submission` 生成的 JSON。

浏览器复核截止是同一瞬间、收据对应同一申报，并独立比较记录的取得时间。截止后取得、未记录取得时间或未预记摘要时只显示排除原因。修改截止或切换查看方式会清除当前显示。该操作使用此处输入的时间，不由日线日期推算盘中时刻。可以另行核对本机原文的 SHA256。判断历史及已有导出不会随查看结果改变。

若本机 TXT 来自公开镜像，可用 `--retrieved-from` 记录实际取得地址。使用无凭据、查询参数和片段的 HTTPS 地址。收据同时保留 SEC 的标准申报链接和实测文件 SHA256。
