# 后端 API 契约

基础地址：`http://127.0.0.1:8000`  
接口前缀：`/api/v1`  
机器可读契约：`docs/openapi.json` 和运行时 `/openapi.json`

服务同时提供两套兼容入口：

1. 前端负责人清单 v1：`/meta`、`/imports/*`、单测区 `/runs`、`/runs/{id}/trace`、POST `/comparisons`、统一 `/export`；
2. 数据集规范入口：`/datasets/*`、全测区或指定测区 `/runs`、区域 trace、GET 对照。

两套入口读写同一套数据库并调用同一算法。逐项结论见 `前端接口清单核对结果_v1.md`。

本地默认 CORS 允许：

```text
http://127.0.0.1:5173
http://localhost:5173
http://127.0.0.1:8080
http://localhost:8080
null
```

`null` 用于本地通过 `file://` 打开的页面。

## 1. 通用规则

- 时间使用带时区 ISO 8601；数据库按 UTC 保存，结果 payload 保留原始偏移。
- 位移单位 `mm`，下沉为正，速度 `mm/min`。
- 状态值只允许 `no_change`、`accelerating`、`insufficient`。
- `candidate_at`、`confirmed_at` 无依据时为 `null`。
- `failure_at`、`interval` 当前始终为 `null`。
- 错误使用统一结构：

```json
{
  "error": {
    "code": "CSV_MISSING_COLUMN",
    "message": "CSV 缺少必需列",
    "details": {},
    "request_id": "req_..."
  }
}
```

为兼容前端 v1，错误同时提供顶层 `code/message/details` 和嵌套 `error` 对象。

## 1.1 前端 v1 必需接口

```text
GET  /api/v1/meta
GET  /api/v1/methods
POST /api/v1/imports
POST /api/v1/imports/sample
GET  /api/v1/imports/{import_id}
GET  /api/v1/imports/{import_id}/regions
GET  /api/v1/imports/{import_id}/qc
GET  /api/v1/imports/{import_id}/rows
GET  /api/v1/runs
POST /api/v1/runs
GET  /api/v1/runs/{run_id}
GET  /api/v1/runs/{run_id}/trace
POST /api/v1/comparisons
GET  /api/v1/export
```

可选扩展已实现：

```text
GET  /api/v1/modules
POST /api/v1/methods/{method_id}/validate
```

## 2. 健康与方法

### `GET /healthz`

确认后端和数据库连接正常。

### `GET /api/v1/methods`

当前两个方法均已启用：

```text
sliding_window_rate_baseline baseline-0.1.0
velocity_increment_persistence dual-0.1.2
```

旧版 `dual_ratio_persistence` 等历史方法定义在启动时标记为禁用，只用于历史运行追溯。

## 3. 数据集接口

### `POST /api/v1/imports`

`multipart/form-data`：

| 字段 | 必填 | 默认 | 说明 |
|---|---|---|---|
| `file` | 是 | - | UTF-8 CSV |
| `name` | 否 | 文件名 | 数据集名称 |
| `version_label` | 否 | `v1` | 版本标签 |
| `freeze` | 否 | `true` | 质检成功后是否冻结 |

返回 `import_id`、`dataset_id`、`status`、文件 SHA-256 和质检摘要。

### `GET /api/v1/datasets`

返回数据集列表，按创建时间倒序。

### `GET /api/v1/datasets/{dataset_id}`

返回数据集详情和完整 `quality_summary`。

### `GET /api/v1/datasets/{dataset_id}/regions`

返回测区行数、有效数、无效数、首末时间。

### `GET /api/v1/datasets/{dataset_id}/regions/{region_id}/observations`

查询参数：

```text
from=2026-01-01T00:00:00+08:00
to=2026-01-01T01:00:00+08:00
include_invalid=true|false
```

无效点和原始质量保留，不将空位移转为 0。

## 4. 运行接口

### `POST /api/v1/runs`

```json
{
  "dataset_id": "ds_...",
  "method_code": "velocity_increment_persistence",
  "method_version": "dual-0.1.2",
  "parameters": {},
  "as_of": "2026-01-01T00:36:00+08:00"
}
```

`as_of` 可省略，省略时使用数据集最后一个观测点的原始时间。请求在首轮同步完成，返回 `run_id` 和五测区摘要。

### `GET /api/v1/runs`

支持查询参数：

```text
dataset_id
method_code
```

### `GET /api/v1/runs/{run_id}`

返回完整运行信息、参数和测区摘要。

`POST /runs`、`GET /runs`、`GET /runs/{run_id}` 均包含 `params`、`method_code`、`method_version`、`candidate_at`、`confirmed_at`、`failure_at`、`interval` 和 `parameters.first_pass_at`。baseline 的 `parameters.first_pass_at` 为 null。

### `GET /api/v1/runs/{run_id}/regions/{region_id}`

返回 `predict.v1` 测区最终结果。

### `GET /api/v1/runs/{run_id}/regions/{region_id}/trace`

查询参数：

```text
from_index
to_index
until
```

返回的每一帧包含位移、质量、状态、候选/确认时间、比值、分母、窗口、连续命中、断段和失败检查。

## 5. 对照与导出

### `GET /api/v1/comparisons`

查询参数：

```text
left_run_id
right_run_id
```

返回是否同数据集、同方法、同参数及各测区对照组。

### `GET /api/v1/runs/{run_id}/regions/{region_id}/export?format=json|csv`

返回文件下载。响应头：

```text
X-Artifact-ID
X-Content-SHA256
```

### `GET /api/v1/artifacts/{artifact_id}/download`

按导出记录再次下载文件。

## 6. 主要错误码

| HTTP | 错误码 |
|---:|---|
| 400 | `CSV_INVALID_ENCODING` |
| 400 | `CSV_MISSING_COLUMN` |
| 400 | `CSV_INVALID_TIMESTAMP` |
| 400 | `CSV_DUPLICATE_TIMESTAMP` |
| 400 | `CSV_MIXED_SOURCE` |
| 404 | `DATASET_NOT_FOUND` |
| 404 | `RUN_NOT_FOUND` |
| 404 | `REGION_NOT_FOUND` |
| 409 | `IMPORT_ALREADY_EXISTS` |
| 409 | `DATASET_NOT_FROZEN` |
| 422 | `METHOD_NOT_AVAILABLE` |
| 422 | `PARAMETER_INVALID` |
| 422 | `AS_OF_INVALID` |
| 500 | `ALGORITHM_FAILED` |

算法结果写入使用服务层事务：算法全部成功后才保存测区结果和 trace；算法失败时运行标记为 `failed`，不保留半份结果。
