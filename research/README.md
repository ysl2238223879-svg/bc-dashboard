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
