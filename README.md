# MineSight-Predict 后端与数据集数据库

版本：`v0.3.2-frontend-v0.1.3`  
运行方式：本地独立实验后端，不访问主平台或正式数据库。

GitHub 组织私有仓库：

```text
https://github.com/MineSight/MineSight-Predict-Backend
```

组织 `MineSight` 的默认成员仓库权限为 `write`。新成员接受组织邀请后可读取、克隆、推送和维护该仓库。

## 算法对接

已按《后端算法交付说明 v0.1.2》接入统一入口：

```python
method_metadata()
run_algorithm(
    points,
    method_id="baseline" | "dual",
    params=params,
    run_id=run_id,
    import_id=import_id,
    region_id=region_id,
    source=source,
    as_of=as_of,
)
```

固定方法：

| method_id | method_code | method_version | 状态 |
|---|---|---|---|
| `baseline` | `sliding_window_rate_baseline` | `baseline-0.1.0` | 可运行 |
| `dual` | `velocity_increment_persistence` | `dual-0.1.2` | 可运行 |

交付说明指定的正式 `algorithm_api.py` 没有随文档提供。当前 `vendor/minesight_predict/algorithm_api.py` 是依据说明中的公式、接口和验收值重建的规格兼容实现，入口签名与文档一致；后续收到正式文件后可直接替换并复跑测试。

## 已实现功能

- CSV 上传与质检：必填列、UTF-8、时区、重复时间、混合来源、无效位移；
- 数据集冻结：保留原始文件 SHA-256、305 条观测、无效原因和原始行；
- 无效点不按 0 处理，长缺测边界不删除；
- baseline 与 dual 两种算法均可运行；
- dual 保存实时首次通过 `first_pass_at`，并在确认后只使用截至确认时刻的数据回看 `candidate_at`；
- 新建运行保存方法代码、方法版本、算法版本、完整参数、`as_of` 和状态；
- 测区结果保存 `predict.v1`、候选时间、确认时间；
- 逐点 trace 保存窗口、比值、持续性、首次通过、候选、确认和失败原因；
- 调用算法前按 `as_of` 过滤数据库记录；
- 支持前端 v1 的导入、QC、原始行、单测区运行、trace、对照和导出；
- 保留 `dataset_id`、全测区、snake_case 规范接口；
- SQLite + Alembic 数据库迁移、审计事件、请求编号和统一错误响应。

## 快速启动

Windows 双击：

```text
验证.cmd
启动后端.cmd
```

或运行：

```powershell
.\verify.ps1
.\start.ps1
```

首次启动会创建 `.venv` 并安装 `requirements.lock.txt`。默认地址：

```text
API:       http://127.0.0.1:8000/api/v1
Swagger:   http://127.0.0.1:8000/docs
OpenAPI:   http://127.0.0.1:8000/openapi.json
健康检查:  http://127.0.0.1:8000/healthz
```

## 样例验收

两个方法使用任务包样例均应得到：

```text
A no_change
B no_change
C accelerating
D no_change
E insufficient
```

C 区 dual v0.1.2：

```text
first_pass_at = 2026-01-01T00:35:00+08:00
candidate_at  = 2026-01-01T00:30:00+08:00
confirmed_at  = 2026-01-01T00:37:00+08:00
```

C 区 baseline：

```text
candidate_at = 2026-01-01T00:30:00+08:00
confirmed_at = 2026-01-01T00:37:00+08:00
```

baseline 的实时首次通过仍可由 trace `firstPass` 识别为 00:35，但最终 `candidate_at` 为确认后回看的 00:30。

## 前端配置

```text
mode=remote
baseUrl=http://127.0.0.1:8000/api/v1
```

前端必须从 `GET /api/v1/methods` 读取方法、默认参数和 schema。旧前端清单中的 `lagMinutes` 等本地引擎字段已被算法负责人 v0.1.2 的新参数定义替代。

## 文档

- `docs/算法v0.1.2对接结果.md`
- `docs/联调问题确认回复_v0.1.3.md`
- `docs/前端接口清单核对结果_v1.md`
- `docs/API_CONTRACT.md`
- `docs/DATABASE.md`
- `docs/TESTING.md`
- `docs/FRONTEND_HANDOFF.md`
- `docs/openapi.json`

## 数据表

```text
import_batch
dataset ─< dataset_batch >─ import_batch
dataset ─< observation
dataset ─< analysis_run ─< region_result
                         ├─< trace_frame
                         └─< artifact
method_definition
audit_event
```

## 当前边界

- 当前是同步计算；大数据的后台任务属于后续扩展。
- SQLite 用于单机首轮；共享时切换 PostgreSQL 并复跑迁移。
- 算法重建文件需要用正式 `algorithm_api.py` 做最终一致性复核。
- 仅用于模拟实训，不输出失稳日期、预测区间或设备控制。
- 不连接主平台账号或正式数据库。
