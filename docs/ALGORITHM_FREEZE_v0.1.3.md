# MineSight-Predict 第一轮盲测冻结清单

冻结版本：`algorithm-adapter-0.1.3`  
冻结用途：第一轮独立盲测  
冻结状态：联调版本冻结，尚未作为最终验收版本

## 方法版本

| method_id | method_code | method_version |
|---|---|---|
| `baseline` | `sliding_window_rate_baseline` | `baseline-0.1.0` |
| `dual` | `velocity_increment_persistence` | `dual-0.1.2` |

## dual 参数

```json
{
  "shortWindowMinutes": 5,
  "incrementWindowMinutes": 10,
  "minVelocitySamples": 4,
  "minIncrementSamples": 6,
  "minCoverage": 0.7,
  "rateRatioThreshold": 1.4,
  "incrementRatioThreshold": 1.35,
  "velocityFloorMmMin": 0.02,
  "incrementFloorMm": 0.2,
  "persistence": 3,
  "confirmDurationMinutes": 2,
  "maxGapMinutes": 3
}
```

## baseline 参数

```json
{
  "windowMinutes": 6,
  "baselineMinutes": 14,
  "guardMinutes": 3,
  "minWindowSamples": 4,
  "minBaselineSamples": 5,
  "rateRatioThreshold": 1.6,
  "minAbsRateIncrease": 0.03,
  "rateFloorMmMin": 0.02,
  "persistence": 3
}
```

## 冻结的判定口径

- 输入字段使用 `region_id,timestamp,displacement_mm,quality,source`。
- 时间使用带时区 ISO 8601 字符串，位移单位是 mm，下沉为正。
- `quality=missing` 的位移不填零、不插值、不参与窗口计算。
- 长缺口两侧不直接连算速度。
- `as_of` 只允许使用不晚于该时刻的观测。
- `first_pass_at` 表示实时首次通过判据的时间。
- `candidate_at` 表示确认后使用确认时刻及之前数据回看的候选拐点。
- `confirmed_at` 表示持续性条件首次满足的时间。
- `failure_at` 和 `interval` 保持 `null`。

## 盲测规则

盲测期间不修改代码、参数、字段和评分规则。每次实验保留：

- 原始 CSV
- 场景标签和真实变化点
- 随机种子
- 采样间隔
- 噪声强度
- 完整 params 和 parameters
- `run_id`
- baseline 和 dual 的结果、trace

至少统计稳定、匀速、持续加速、单次尖峰、多次尖峰、长缺测、不同采样间隔、不同噪声强度和加速后重新稳定场景的误报、漏检、证据不足、候选时间偏差和确认延迟。

盲测结束后如需调整算法，创建新的 method_version 和冻结清单，不覆盖本版本结果。
