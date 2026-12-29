# BC 研究索引 | 仅模拟
网站、Windows SQLite、旧账户保持隔离。所有实验在 research/v2-spot-exit-01；08–16 的结论见 decisions/。pit16.json 从主分支 3fc6404 引入，保留初次运行与缺口说明。旧版代码只作复核。

| 编号 | 证据与用途 |
|---|---|
| 01–04 | spot_exit、exit_review、vol_entry、range04，历史原型 |
| 05–10 | 过滤/退出/分批与等待，保留 07 基准。06 压缩过滤不成立 |
| 11–16 | 多空、切换、组合、历史币池对照，均未获独立验证 |
| 17A | signal17.json，极端资金费率主信号扣费后负，已结束 |
| 07R / 07X | protocol_v3.md、decisions/recheck07.json 和 venue07.json，复算、风险归因和跨所 |
| 07P | shadow07.py 规则与 shadow07.json 前向账本，独立三份单位资金，无真实订单 |
| 17B / C / E / F | protocol_v3.md、protocol17*.md、decisions/signal17*.json，事件统计非账户收益 |
| 17D | decisions/coverage17d.json，单一目录为空，需另找真实历史记录 |
| 17G / H / I | 交易时段、领先滞后、增量价值，按 queue.json 推进，组合需先有合格信号 |

## 复现与交接
Python 3.12，pandas 2.2.3，numpy 2.3.5，curl。在仓库根执行：
- python research/test_v3.py 和 python research/signal17_audit.py 做离线检查。
- python research/queue_v3.py check 核实已完成任务、源码及结果指纹。哈希忽略尾部空白。
- python research/shadow07.py 仅在到达起点并有新4小时收盘时写入观测。先前已记录指令于下一边界按首分钟开盘模拟；不回填遗漏信号，观察间隔内不作强平推断。绝不从历史表现推导真实盈利。
- 对 design 项先登记预案后实现，配置 script、dependencies、output、files，并补结果校验，再设 ready。python research/queue_v3.py tick 一次完成一个可执行实验；运行异常转 blocked 并尝试下一项，同一工作区互斥。中断重启从已校验归档恢复，非逐笔计算恢复。连续两次无可执行产出退出码2。提交 queue.json 和实验证据到同一分支，跨环境写入先比较远端版本；不要只提交心跳。未执行 tick 的调度由外部任务另查提交记录。
- 直接执行 recheck07.py、venue07.py 或对应信号脚本可主动复跑。BC_RESEARCH_CACHE 指向可复用目录，默认 cache/，不同工作区不保证共享。勿提交原始行情、凭据、缓存或 .queue.lock。
- 2022 至 2026-11 为已见历史。07R/07X 两段独立从现金开始，收益不可相加。市场归因按前30天BTC涨跌超过±10%划分并对净值变化求和，非可部署择时。随机平移使用事后交易长度，仅敏感性诊断。跨所同成本、同历史，未还原盘口、延迟、撮合或市场冲击。

## 2026-12-29 决策
17B/C/E/G/H 已跑完，中央参数4小时净收益依次为 -9.13、-18.36、-12.93、-12.55、-17.00 bp/次。五组75项中仅17B的1%收缩、24小时为正，2025转负。没有组合同时具备校正后净收益和相对优势区间下界为正的证据。各组内部做15项校正，不视为75个独立试验。17I暂不组合。17D无档；17F缺口中止，17FX保留缺口隔离后的无对照记录。G/H见 protocol17gh.md 和 decisions/signal17g.json、signal17h.json。

07R 保留冻结观察：1.5倍成本2022–25为+131.4392%，2026前11个月+4.0629%；删除各段最大绝对盈利一笔变为+54.7962%、-1.8172%。同假设OKX两段为+143.3533%、+9.3148%。不借此调参。下项07M诊断：两段分别计算基准和三币持有组合四小时收益波动率，用二分法在0到1之间匹配实现波动率确定被动组合初始分配、其余现金；报告实现波动偏差。这是事后风险近似，不能作为实时交易规则。后续按历史可得盘口改善成交压力。

07M 已完成：风险匹配持有对照两段净收益分别为 +7.2596% 与 -17.495%，证据 decisions/risk07.json。下一项 07L 单独验证成交假设，不修改07P。07P起点 2026-12-30 00:00 UTC。07X数据与07R相关，不是盲测。


## 队列恢复与 07L
- 先执行 python research/queue_v3.py check。next 中 implement 表示缺程序，不能把读取状态或写预案记作实验完成。此时须在研究分支补程序、dependencies、output、校验器和 ready 登记。tick 无新结果退出 3，连续两轮无产出退出 2。错误写入对应任务。已有结果文件必须实际刷新。
- 提交 queue.json 后用 event=push 查 Research queue 工作流。它只读检出，若有 ready/running 自动尝试一项。运行中不要重复提交。同提交的 research-queue 工件含状态和新增报告；核验提交、文件指纹、源代码与队列后以非强推方式归档。只校验的绿色状态不算研发产出。若没有可执行项则根据 next 开发下一项。GitHub 工作流不替代每小时调度，不在主分支运行。
- 本地复跑先用 python research/test_execution.py 和 python research/test_v3.py。07L 按 protocol07l.md 锁定条件，Python 3.12，curl，公开历史行情。额外滑点按单边基点，容量参考三个固定假设订单金额 1千、1万和10万 USDT，分母为前一根完整4小时成交额，绝非真实盘口可成交量。07P账本保持隔离。
