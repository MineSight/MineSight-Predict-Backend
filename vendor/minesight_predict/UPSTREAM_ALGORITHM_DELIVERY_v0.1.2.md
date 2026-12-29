# MineSight-Predict 算法交付说明

版本：`algorithm-adapter-0.1.2`  
适用模块：MineSight-Predict 模块 04 形变时序分析  
交付对象：后端适配器、数据库和 API 开发人员

## 1. 交付边界

算法包只负责两个检测方法、参数校验、逐点因果回放和结果生成。后端负责 HTTP、数据库、CSV 上传、数据质检、`import_id`、`run_id`、权限和导出。

算法入口文件是 `algorithm_api.py`，调用入口如下：

```python
from algorithm_api import method_metadata, run_algorithm

methods_payload = method_metadata()
result, trace = run_algorithm(
    points,
    method_id="dual",
    params=params,
    run_id="PRED-001",
    import_id="IMP-001",
    region_id="C",
    source="simulation",
    as_of=as_of,
)
```

算法不访问数据库，也不发送 HTTP 请求。后端应先完成 CSV 质检和有效段处理，再将一个测区按时间升序传入 `points`。

## 2. 固定方法

| method_id | method_code | method_version | method |
|---|---|---|---|
| `baseline` | `sliding_window_rate_baseline` | `baseline-0.1.0` | `sliding_window_rate_threshold` |
| `dual` | `velocity_increment_persistence` | `dual-0.1.2` | `dual_criteria_persistence` |

`method_id` 是前端提交和历史运行筛选使用的固定值。`method_code` 和 `method_version` 需要写入运行记录，便于复现实验。

## 3. 统一观测输入

算法接收 `Point` 列表：

```python
Point(
    timestamp=datetime_with_timezone,
    displacement_mm=number_or_none,
    quality="ok" or "missing",
)
```

输入约定如下：

- `timestamp` 必须带时区
- `displacement_mm` 单位是 mm
- 下沉方向为正
- `quality=missing` 时 `displacement_mm=None`
- 后端先按时间升序排列
- 重复时间、非法时间、非法数值由后端质检处理
- 缺测时间点应保留，不能填零
- 长缺口两侧不能直接连算速度

## 4. GET /api/v1/methods

后端应返回 `method_metadata()` 的内容，或者使用等价 JSON。默认参数如下。

### 4.1 baseline

```json
{
  "method_id": "baseline",
  "method_code": "sliding_window_rate_baseline",
  "method_version": "baseline-0.1.0",
  "method": "sliding_window_rate_threshold",
  "label": "滑窗速率阈值",
  "default_params": {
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
}
```

基线判据是：当前窗口速率与历史基线速率都可计算，当前速率与基线速率之比不低于 `rateRatioThreshold`，当前速率减去基线速率不低于 `minAbsRateIncrease`，并在同一有效段内连续通过 `persistence` 个窗口。

### 4.2 dual

```json
{
  "method_id": "dual",
  "method_code": "velocity_increment_persistence",
  "method_version": "dual-0.1.2",
  "method": "dual_criteria_persistence",
  "label": "速率比 + 位移增量比 + 持续性",
  "default_params": {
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
}
```

dual 的计算口径如下：

1. 速率窗长度是 `shortWindowMinutes`，使用窗内点对斜率的中位数估计速率。
2. 位移增量窗长度是 `incrementWindowMinutes`，使用窗首 3 点和窗末 3 点的位移中位数差，并按实际时间跨度折算到标称窗长。
3. 速率比为近期速率除以 `max(历史速率, velocityFloorMmMin)`。
4. 位移增量比为近期增量除以 `max(历史增量, incrementFloorMm)`。
5. 两个比值同时达到阈值，且连续通过点数和经过时长都满足要求后确认。
6. 确认后只使用确认时刻及之前的数据，通过线性折点和二次折点模型的 BIC 回看 `candidate_at`。

## 5. 参数校验

后端应拒绝未知参数、非法类型、非有限值和超出范围的数值。建议范围如下：

| 参数 | 类型 | 范围 |
|---|---|---|
| `windowMinutes` | integer | 2 到 60 |
| `baselineMinutes` | integer | 5 到 60 |
| `guardMinutes` | integer | 0 到 20 |
| `minWindowSamples` | integer | 3 到 60 |
| `minBaselineSamples` | integer | 3 到 60 |
| `rateRatioThreshold` | number | 大于 1 |
| `minAbsRateIncrease` | number | 大于等于 0 |
| `rateFloorMmMin` | number | 大于 0 |
| `shortWindowMinutes` | integer | 2 到 20 |
| `incrementWindowMinutes` | integer | 5 到 60，且大于短窗 |
| `minVelocitySamples` | integer | 3 到 30 |
| `minIncrementSamples` | integer | 6 到 60 |
| `minCoverage` | number | 0.1 到 1 |
| `rateRatioThreshold` | number | 大于 1 |
| `incrementRatioThreshold` | number | 大于 1 |
| `velocityFloorMmMin` | number | 大于 0 |
| `incrementFloorMm` | number | 大于 0 |
| `persistence` | integer | 2 到 12 |
| `confirmDurationMinutes` | number | 大于等于 0 |
| `maxGapMinutes` | number | 大于 0 |

## 6. POST /api/v1/runs

请求示例：

```json
{
  "import_id": "IMP-001",
  "region_id": "C",
  "method_id": "dual",
  "params": {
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
  },
  "as_of": "2026-01-01T00:38:00+08:00"
}
```

后端按以下顺序处理：

1. 根据 `import_id` 和 `region_id` 取观测。
2. 只传入 `timestamp <= as_of` 的记录。
3. 调用 `run_algorithm()`。
4. 保存 `result` 和每个 `trace` frame。
5. 返回运行摘要。

`as_of` 为空时使用该测区最后一个观测时刻。运行过程中不得读取截止时间之后的记录。

## 7. POST /runs 响应

后端响应建议使用以下结构：

```json
{
  "run_id": "PRED-001",
  "import_id": "IMP-001",
  "region_id": "C",
  "method_id": "dual",
  "method": "dual_criteria_persistence",
  "method_code": "velocity_increment_persistence",
  "method_version": "dual-0.1.2",
  "source": "simulation",
  "status": "succeeded",
  "params": {},
  "parameters": {},
  "final_status": "accelerating",
  "candidate_at": "2026-01-01T00:30:00+08:00",
  "confirmed_at": "2026-01-01T00:37:00+08:00",
  "failure_at": null,
  "interval": null,
  "generated_at": "2026-12-27T08:30:00Z"
}
```

算法内部的 `result` 顶层字段必须保持 `predict.v1`：

```text
schema_version, run_id, region_id, source, as_of, status,
candidate_at, confirmed_at, failure_at, interval, reason, method, parameters
```

`failure_at` 和 `interval` 固定为 `null`。`status` 只能是 `no_change`、`accelerating` 或 `insufficient`。

## 8. GET /api/v1/runs/{run_id}/trace

返回：

```json
{
  "run_id": "PRED-001",
  "region_id": "C",
  "trace": []
}
```

每个 frame 至少保留以下字段：

```text
index, timestamp, ms, quality, raw, processed, valid,
reasons, status, phase, reason, candidate, firstPass,
confirmed, evaluated, rate, vShort, vRef,
rateRatio, incrementRatio, passRate, passIncrement,
recentWindow, referenceWindow, recentComplete,
referenceComplete, recentSamples, referenceSamples,
persistenceCount, persistenceRequired,
rateRatioThreshold, incrementRatioThreshold,
failureReason
```

窗口对象至少保留：

```text
window_start, window_end, first_sample_at, last_sample_at,
sample_count, coverage, value, reason
```

如果前端只接受 camelCase，后端适配时将窗口字段映射为：

```text
start, end, samples, spanMinutes, complete
```

`firstPass=true` 表示当前帧是实时首次通过双判据的时刻。`confirmed=true` 表示当前帧首次满足持续确认。`candidate` 表示确认后的候选拐点已经可用。

## 9. 结果时间语义

```text
first_pass_at = 实时第一次满足方法判据的时间
candidate_at  = 确认后回看估计的候选拐点
confirmed_at  = 连续证据首次满足要求的时间
```

双判据样例 C 区：

```text
first_pass_at = 00:35
candidate_at  = 00:30
confirmed_at  = 00:37
```

`first_pass_at` 保存在 `parameters`，实时帧用 `firstPass` 标记。候选拐点回看不能读取确认时刻之后的数据。

## 10. 错误响应

```json
{
  "code": "VALIDATION_ERROR",
  "message": "参数未通过校验：incrementWindowMinutes 必须大于 shortWindowMinutes",
  "details": ["incrementWindowMinutes must be greater than shortWindowMinutes"]
}
```

建议状态码：

```text
400/422  参数或 CSV 校验失败
404      import_id 或 run_id 不存在
413      文件超过大小限制
415      不是 CSV
500      内部运行失败
```

运行失败时返回：

```json
{
  "run_id": "PRED-001",
  "status": "failed",
  "error": {
    "code": "ALGORITHM_ERROR",
    "message": "..."
  }
}
```

## 11. 后端保存建议

建议保存以下内容：

```text
run_record
  run_id, import_id, region_id, method_id, method_code,
  method_version, params, parameters, as_of, status,
  final_status, candidate_at, confirmed_at, generated_at

region_result
  run_id, schema_version, source, reason, failure_at, interval

trace_frame
  run_id, index, timestamp, status, phase, candidate,
  first_pass, confirmed, evaluated, metrics_json, windows_json,
  failure_reason
```

完整的 `params`、`parameters`、算法版本和输入文件哈希需要保留，用于历史对照和复现。

## 12. 当前样例验收值

使用任务包 `samples/series.csv`，两个算法都应得到：

```text
A  no_change
B  no_change
C  accelerating
D  no_change
E  insufficient
```

C 区应得到：

```text
candidate_at  = 2026-01-01T00:30:00+08:00
confirmed_at  = 2026-01-01T00:37:00+08:00
```

主算法额外得到：

```text
first_pass_at = 2026-01-01T00:35:00+08:00
```

该样例是人工构造的联调样例，没有独立失稳标签，不能用于验证失稳时间预测。
