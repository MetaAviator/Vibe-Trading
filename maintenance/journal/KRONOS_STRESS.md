# Kronos 离线压力对照

比较固定冲击、历史重采样和 Kronos Base 生成的开收价路径是否触及更多模拟风控规则或执行偏离类别。仅用于压力测试。核心回放和离线评审不依赖模型，采样器单独运行。不发送行情，不下单，不修改偏好、策略状态或组合。

## 冻结输入

- 历史输入为 51 个已核对、升序且互不重复的共同交易日，三组代理分别映射到 AAA、BBB、CCC。使用同口径 USD 日线，事先核对公司行动、缺日、可用时间和许可。程序核对格式、日期顺序、价格包络和摘要。不会自行查证这些外部事实。日期仅生成随后十个工作日标签，未校验交易所假日。
- history.json 为 UTF-8 数组，每日一个对象，例如 `{"AAA":["100","102","97","99",1234],"BBB":["50","51","49","50",2345],"CCC":["80","81","79","80",3456],"date":"2024-04-01"}`。依次为开、高、低、收字符串与正整数成交量。用 strategy_card.encode 写入，无尾换行。从独立留存的 SHA256 核对文件。
- 单独准备可信本机目录。按[官方源码](https://github.com/shiyu-coder/Kronos/tree/67b630e67f6a18c9e9be918d9b4337c960db1e9a/model)放入 model 下的 __init__.py、kronos.py、module.py。[Kronos-base](https://huggingface.co/NeoQuasar/Kronos-base/tree/2b554741eca47781b64468546e77fef3e85130e6) 和 [Kronos-Tokenizer-base](https://huggingface.co/NeoQuasar/Kronos-Tokenizer-base/tree/0e0117387f39004a9016484a186a908917e22426) 各在同名子目录保留 config.json 与 model.safetensors。stress_paths.PINS 固定七份文件的摘要。资产目录包含可执行 Python 代码，只使用经审阅的版本。
- 采样器使用独立 macOS 或 Linux 环境。参考配置为 Python 3.14.7、torch 2.14.0、numpy 2.5.2、pandas 3.1.2、einops 0.8.2、huggingface-hub 2.8.0、safetensors 0.8.0、tqdm 4.70.2。CPU 单线程、确定性运算、评估模式、上下文上限 512，金额由上游按均价和成交量补入。无需训练。

## 运行

从仓库根目录运行。以下环境变量分别指向独立采样环境中的 Python、资产目录和已核验的输入摘要。两次采样分别启动进程。保留各自打印的最后一行摘要供独立回放，私有目录及任何报告均遵循输入授权。

~~~sh
"$MODEL_PYTHON" -B -m maintenance.journal.kronos_capture "$ASSETS" history.json "$HISTORY_SHA" first.json
"$MODEL_PYTHON" -B -m maintenance.journal.kronos_capture "$ASSETS" history.json "$HISTORY_SHA" repeat.json
python3.12 -BS -m maintenance.journal.stress_review \
  --history history.json --history-sha256 "$HISTORY_SHA" \
  --first first.json --first-sha256 "$FIRST_SHA" \
  --repeat repeat.json --repeat-sha256 "$REPEAT_SHA" --output stress-report
~~~

离线评审只需 Python 3.12 标准库。输入校验失败返回 2，完成返回 0。决策另见 index.html 和 result.json。两个采集文件完全相同会被拒绝，时间、来源与独立运行仍依赖可信采集，摘要只核对内容。公开单测用手工构造的测试记录，禁止将其视作模型结果。

## 等量对照与判据

每组 24 条，每条 10 步。按模拟持仓价格重定基，四舍五入到美分。三组统一使用开盘和收盘。开收非正、单步相对前收偏离超过 50% 的整条路径不计分且阻止升级。模型影线是否包住开收价另记，不修补、补抽或据此推断盘中触发。

| 方法 | 生成规则 |
| --- | --- |
| 固定冲击 | 3 档 5%、15%、30% 乘以 8 个方向。整体涨跌、单标的跳变与相对轮动。 |
| 历史重采样 | 随机种子 17、43、89 各 8 条。每条有放回抽取 5 个连续两日区块，三标的同步。用来源开收相对来源前收的比率逐步接续。 |
| Kronos Base | 同样三个种子，各一批 8 条 × 3 个标的。按路径、AAA、BBB、CCC 排列，单序列独立生成，T=1、top_k=0、top_p=0.9、sample_count=1，不平均多条路径。价格按输入末收缩放，时间标签不表示真实未来成交。 |

每条路径冻结[六案](PORTFOLIO_LIMITS.md)的持仓、现金、分配及截止时间。收盘重估调用原 paper-v1 九项检查，缺失和过期证据继续待核。仅统计相对本案起点通过、后续超限的规则与对象，跨日期、跨案例去重。每个阶段是独立压力快照。

执行偏离单独比较。借用 AAA 98 美元止损线与正常组合 Alpha@2 的 20 股。首次开盘或收盘不高于止损时，计划按开盘价和止损价中较低者卖出，统一假设延迟至下一步开盘全量零费成交。调用 strategy_deviation 的原有偏离比较，按开盘或收盘触发、卖价更高或持平或更低区分六类。最后一步触发列为待核。该假设不模拟真实流动性，不改变风控快照。

以两组基线并集为参照。至少一个新增独立类别在两个或更多种子组出现、双跑原始价格一致、所有路径有效、首次批次合计推理不超过 60 秒且进程峰值不超过 4 GiB，才建议扩大离线验证。其他情况暂不接入。风险与执行偏离同路径共现单独列示，包括不同日期，不能证明因果关系。该口径衡量场景增量，不能推断真实发生概率、预测力或收益。历史预训练重叠与跨资产相关性未控制。

## 复核路径

从覆盖表展开命中数，进入路径页查看报价、原计划、假设成交和新增超限。路径 JSON 的 risk 引用步号（从 1 起）、案例和检查下标（从 0 起），对应 estimates 数组的步号减一。检查保留精确比例、余量、证据键和输入摘要，result.json 的 initial 保留基准快照。origin 含固定冲击参数、历史索引与日期，或模型种子、批内下标及原始路径摘要。模型原件查 groups 中同种子的 paths 下标，每步每标的按开高低收排列。首轮和复跑均保留分组耗时、准备耗时和进程峰值，电耗和货币成本未计量。

## 与当前组合一起验收

~~~sh
python3.12 -BS -m maintenance.journal.examples.combined_stress stress-check
python3.12 -BS -m maintenance.journal.examples.combined_stress stress-check --verify
~~~

首次使用新目录，从 index.html 进入。默认按三组各 24 条、每条 10 步复算 38,880 项检查。baseline 保留宏观试点和此前各层报告。读取其中六份组合输入，核对原件及规范 JSON 摘要，逐项验证起始结果。每步只替换已有的收盘报价，持仓、分配、现金及证据时间保持不变。

**托管测试使用合成输入。** 采用 test_stress 中的递增重采样样例。三标的各 51 行，标签从 2024-01-01 起连续递增，不代表交易所日历。以 synthetic_history() 和项目 encode 生成相同的输入。按上述固定版本在本机独立运行两次 Kronos Base，检查所有生成路径一致后，仅将重定基的开收价美分整数作为[公开测试向量](examples/kronos_cents.json)。外层依种子 17、43、89 各 8 条排列，每步依次为 AAA、BBB、CCC 的开盘和收盘。可用 check_capture 校验原始生成记录，再将返回的每条 steps 按此顺序展开比对。向量与输入摘要固定在 combined_stress 中。

托管测试只复算开收价路径与类别增益。双跑、时间、内存均标为未测，不据此扩大验证。递增样例的重采样路径没有触发止损。新增执行类别用于核对增益判据，不能外推到其他历史窗口。未将模型、历史行情、环境信息或推理记录打包到测试向量。

**复核完整采集记录。** 在上述生成和只读核验命令中都追加 stress_review 示例的六个参数，即三份原件及对应 SHA256。缺少任何一项即拒绝。该模式使用两次采集的完整路径、环境与开销独立判定，输出到另一个新目录。只在获准的本机目录复核，勿上传含私有输入的报告。

逐项覆盖表可定位首次命中。逐步明细展开六案后，每项状态链接到起始组合的对应规则及证据。执行偏离可回查触发与下一步开盘。trace.json 以路径编号记录来源、执行状态、各次新增超限的报价和检查指针、起点规则，以及基线外类别的种子支持。未命中项目仍在各路径 JSON 的 estimates 中。只读复算检查全部 420 个固定文件，发现缺少、替换或混入额外的压力输出时拒绝。
