# MineSight-Predict 主算法与因果回放 · v0.1.0

本原型按测区检测持续加速。每个测区输出一份 `predict.v1` JSON 和一份逐点回放记录，以 `run_id` 和 `region_id` 关联。任务包里的模拟位移用来做联调，`failure_at` 和 `interval` 均留空。滑窗速率阈值基线、界面和独立盲测由对应组员接入。

## 本地运行

在此目录运行。需要 Python 3.11 或更新版本，只用标准库。每次指定一个尚未创建的输出目录，便于保留不同参数的结果。

```powershell
python -B run.py samples/series.csv --out results/demo --run-id demo
python -B run.py samples/series.csv --out results/cutoff --as-of 2026-01-01T00:36:00+08:00
python -B -m unittest -v
```

可用 `--config 配置文件.json` 覆盖部分默认参数。例如配置文件内容为 `{"velocity_ratio_min": 1.5, "confirm_points": 4}`。运行结果的 `parameters` 会记录完整配置。

## 公式与参数

对时刻 `t` 和窗长 `W`，参考窗为 `[t-2W, t-W]`，近期窗为 `[t-W, t]`。恰在分界点的观测同时属于两窗。两窗只从当前连续有效段取样，时间差用实际经过的分钟计算。

1. **速率比**。每个短窗的速率 `v` 取窗内所有点对斜率 `(d[j]-d[i])/(t[j]-t[i])` 的中位数，即 Theil–Sen 斜率。计算 `R_v = v_recent / max(v_prior, velocity_floor_mm_min)`。
2. **位移增量比**。每个长窗取最早 3 点和最晚 3 点。以两组位移中位数之差除以两组时间中位数之差，再乘以长窗的标称分钟数，得到等时长净增量 `Δd`。计算 `R_d = Δd_recent / max(Δd_prior, increment_floor_mm)`。位移和速率保留方向，下沉为正。分母用正下限处理近零及负参考值，避免符号翻转或微小参考值放大噪声。
3. **持续性确认**。两比值同时达到各自阈值才算一次命中。第一次命中记为 `candidate_at`。满足连续点数和经过时长两项限制时，当点记为 `confirmed_at`，并在 trace 中将 `confirmed_now` 置为 `true`。

| 参数 | 默认值 | 含义 |
| --- | ---: | --- |
| `velocity_window_min` | 5 min | 每个速率窗的长度 |
| `increment_window_min` | 10 min | 每个位移增量窗的长度 |
| `velocity_min_samples` | 4 | 每个速率窗的最少样本 |
| `increment_min_samples` | 6 | 每个增量窗的最少样本 |
| `min_coverage` | 0.70 | 每窗实际首末样本时间跨度除以标称窗长的最小值 |
| `velocity_ratio_min` | 1.40 | 速率比阈值 |
| `increment_ratio_min` | 1.35 | 位移增量比阈值 |
| `velocity_floor_mm_min` | 0.02 mm/min | 速率分母下限 |
| `increment_floor_mm` | 0.20 mm | 增量分母下限 |
| `confirm_points` | 3 | 连续命中点数 |
| `confirm_duration_min` | 2 min | 从首次到确认的最少经过时间 |
| `max_gap_min` | 3 min | 大于此值的相邻观测间隔断段 |

这些是按 1 分钟模拟数据起步的参数。两个比值都来自同一条位移序列，证据会相关。近期与参考窗一起滚动，缓慢加速、采样过稀或长时间加速后窗间相对增幅变小，都可能使当前判据落在阈值以下。多个相邻尖峰仍可能污染估计。Theil–Sen 每窗需要计算全部点对，适合当前样例规模。

## 回放语义与组内接口

- `replay(points, config)` 按到达顺序逐点产出 frame。传入单测区且时间严格递增的 `Point`，每个时间带时区，单位为 mm。同一时刻重复出现时直接报错。CSV 启动入口另提供最小读入层，按测区排序，并把无效位移作为无效点传递。
- 缺测或非 `ok` 记录直接断段。即使缺测行被上游删除，超过 `max_gap_min` 的相邻时间间隔也会断段。新段必须先累积至少两个长窗的历史，每个窗口还要满足样本数与覆盖率。上游清洗时应保留无效点所处的时间，以保留短缺测边界。
- 证据不足时为 `insufficient`，能够评估但尚未确认时为 `no_change`。候选等待确认也属于 `no_change`，可用 `candidate_at` 和 `reason=awaiting_persistence` 展示。确认前任一点中断达标都会清除候选。
- 初版每段只记录第一次确认。确认后摘要维持 `accelerating` 到下一次断段，表示该段已经检测到过持续加速。当前是否仍达标看 `criteria_met`，触发次数只数 `confirmed_now`。确认后 `consecutive_hits` 和 `hit_duration_min` 保留触发时的数值。
- `run_region(points, region_id=..., source=..., run_id=..., config=..., as_of=...)` 返回 `(result, frames)`。`--as-of` 落在两个观测之间时用此前最后一帧，不用虚拟点补计数。若距最后观测已超过断段阈值，摘要为 `insufficient` 并清空两时间字段，历史确认仍可从 trace 复核。
- trace 的 `windows` 提供窗口边界、实际首末样本、样本数、覆盖率和统计值。`failed_checks` 给出具体未通过条件，`criteria_met=null` 表示当时无法计算双判据。窗口边界以 UTC 输出，候选、确认与原始帧时间保留输入偏移。

## 样例核对

| 测区 | 构造情形 | 末点状态 | 候选 | 确认 |
| --- | --- | --- | --- | --- |
| A | 稳定 | `no_change` | — | — |
| B | 匀速 | `no_change` | — | — |
| C | 持续加速 | `accelerating` | 00:35 | 00:37 |
| D | 单次尖峰 | `no_change` | — | — |
| E | 长缺测 | `insufficient` | — | — |

C 的构造变化点为 00:30。此次运行的候选偏差为 5 分钟，确认相对候选延迟 2 分钟，相对构造变化点晚 7 分钟。E 于 00:41 恢复，至 01:00 只有 19 分钟连续历史。示例结果位于 `example-results`。回归测试逐一检查 305 个观测截点的回放前缀，还检查长缺口清空状态和一条变间隔匀速序列。样例是联调证据，独立盲测及与基线的误报、漏检和延迟对照尚待开展。

## 论文与实现取舍

- Bai 等（2022）用时间窗回归估计位移速度，并用当前速率与参考速率之比描述加速阶段。这里借用“窗口估速、相对参考量”的思路，参考值改用相邻历史窗，阈值按本项目模拟样例设置。[A Hybrid Early Warning Method for the Landslide Acceleration Process Based on Automated Monitoring Data](https://doi.org/10.3390/app12136478)
- Urgilez Vinueza 等（2022）用 InSAR 位移时序的分段拟合和拐点筛选来检测速率变化。它提供了比较前后速率的研究背景。本回放用截至当前的窗口即时评估，以支持候选和确认时间分开记录。[A new method to detect changes in displacement rates of slow-moving landslides using InSAR time series](https://doi.org/10.1007/s10346-022-01913-8)
- Carlà 等（2017）比较多种速度平滑方案，讨论监测噪声和时间滞后。这个取舍也适用于本原型的窗口与确认时长选择。论文研究对象包括边坡和构筑物，本项目此版用于模拟顶板位移的趋势识别。[Guidelines on the use of inverse velocity method as a tool for setting alarm thresholds and forecasting landslides and structure collapses](https://doi.org/10.1007/s10346-016-0731-5)

长窗增量比、双阈值组合和持续性规则是本项目的工程原型设计，参数的现场适用性尚未验证。
