# 调试与验证说明

## 1. 一键验证

```powershell
.\verify.ps1
```

验收输出：

```text
All checks passed!
...... [100%]
VERIFICATION PASSED
```

验证脚本执行：

1. Ruff 静态检查；
2. FastAPI + SQLite 自动测试；
3. Alembic 从空库升级；
4. 降级到 base；
5. 再次升级。

## 2. 自动测试覆盖

`tests/test_api.py` 与 `tests/test_frontend_contract.py` 共 13 项测试，覆盖：

- 健康检查、请求编号、方法注册；
- 样例 305 / 284 / 21 行与五测区；
- E 区 21 个无效点不变成 0；
- 重复文件返回 409；
- 缺列、重复时间、无时区；
- 未知质量和空位移的无效原因；
- 样例 A–E 运行结论；
- C 区候选、确认、窗口与 61 帧 trace；
- `as_of=00:36` 截断只返回 37 帧；
- 相同配置重复运行确定；
- 历史对照；
- JSON、CSV 导出；
- 基线与双判据两种方法 A–E 验收；
- 参数非法、资源不存在；
- OpenAPI；
- 未冻结数据集不能运行。
- 前端 `/meta`、双方法元数据、模块状态与参数校验；
- `/imports/sample` 的 305/284/21、五测区与 E 区缺测带；
- `/imports/{id}/qc`、`/rows` 及分页；
- `PRED-001`、`succeeded`、单测区运行和 0 基 trace；
- camelCase 参数与默认兼容映射；
- POST `/comparisons` 参数差异；
- `/export` 的 run_json、comparison_md；
- dual v0.1.2 的 firstPass/candidate/confirmed 时间语义；
- 未知参数、非法窗口关系的 422 校验。

## 3. v0.1.0 历史规范接口回归

`results/` 中保留本次 Uvicorn 实测：

```text
e2e-import.json
e2e-run.json
e2e-run-cutoff.json
e2e-region-c.json
e2e-region-e.json
e2e-comparison.json
e2e-export-C.json
e2e-export-C.csv
e2e-export-headers.txt
```

实际结果：

- `dataset_id`：`ds_50188ba114bb4865859a51de74bc171a`
- 完整运行：`run_17a4a99df6c448458d71166cf0a16bde`
- 截断运行：`run_e99afe463bfd4febb4b51d94cda2f4d1`
- 原始/有效/无效：305 / 284 / 21
- C：`accelerating`，候选 00:35，确认 00:37
- E：`insufficient`
- trace：61 帧
- 截断对照：完整运行 `accelerating`，截至 00:36 的运行 `no_change`
- JSON 导出 869 字节，CSV 62 行（表头 + 61 帧）

## 3.1 算法 v0.1.2 与前端 v1 真实 HTTP 验证

`results/algorithm-v0.1.2/` 保留：

```text
meta.json
methods.json
import-sample-summary.json
import-sample-full.json
run-dual.json
run-baseline.json
run-dual-cutoff.json
trace-dual.json
trace-baseline.json
```

结果：

- dual C 区 `first_pass_at=00:35`、`candidate_at=00:30`、`confirmed_at=00:37`；
- trace 61 帧，候选索引 30、首次通过索引 35、确认索引 37；
- POST 对照识别 1 项参数变化；
- `/export` 的 run_json 与 comparison_md 均成功；
- baseline C 区最终候选 00:30、确认 00:37；实时首次通过标记为 00:35，A/B/D 为 no_change，E 为 insufficient。
- baseline trace 的 `incrementRatio/passIncrement` 为 null，窗口 start/end 为 ISO 字符串。
- CORS 对 `127.0.0.1:8080`、`localhost:8080` 和 `file://` 的 `null` 来源返回允许头。
- 截至 00:36 的 dual：first_pass_at 仍为 00:35，candidate_at/confirmed_at 均为 null。
- `results/backend-audit-v0.3.2.json` 记录干净演示库 `integrity_check=ok`、无外键违规、仅两条正式方法和三条正式运行。

## 3.2 前端 v0.1.3 最终确认联调

`results/frontend-v0.1.3/` 保留最终真实 HTTP 响应：

```text
meta.json
methods.json
import-sample-summary.json
runs-C.json
run-dual-C.json
run-baseline-C.json
run-dual-cutoff-C.json
trace-dual-C.json
trace-baseline-C.json
comparison.json
export-run-dual.json
cors.json
```

确认结果：

- `/methods` 返回 baseline 与 dual，所有 schema 字段均包含 `integer`；
- baseline/dual C 区最终候选都为 00:30，确认都为 00:37；
- dual 参数 `first_pass_at=00:35`；baseline 为 null，trace `firstPass` 索引为 35；
- baseline `incrementRatio/passIncrement=null`，窗口 start/end 为 ISO 字符串；
- `127.0.0.1:8080`、`localhost:8080`、`null(file://)` CORS 预检均通过；
- POST /runs 同步，as_of 缺省使用该测区全段；
- 对照、导出、导入与 meta 响应格式通过。

## 4. 手工调试顺序

1. `/healthz`
2. `/api/v1/methods`
3. `/api/v1/imports`
4. `/api/v1/datasets/{id}/regions`
5. E 区 observations
6. `/api/v1/runs`
7. C/E 区结果
8. C 区 trace
9. 第二个 `as_of` 运行
10. comparisons
11. export json/csv

每一步都应记录 `request_id`、`dataset_id`、`run_id` 和响应状态。

## 5. 尚未提供而保留的内容

- 真实矿山数据；
- 多人账号与权限；
- PostgreSQL 实机部署；
- 异步任务队列；
- 前端真实页面。

这些缺口不会由后端伪造结果。收到材料后分别在方法注册、环境变量、数据库迁移和接口测试中补充。
