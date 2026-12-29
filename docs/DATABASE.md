# 数据库与数据集说明

## 1. 数据库选型

首轮使用 SQLite：

```text
data/minesight_dev.db
```

模型和迁移由 SQLAlchemy 2 与 Alembic 管理。多人共享时通过 `DATABASE_URL` 切换到 PostgreSQL。

## 2. 表关系

```text
dataset ─< dataset_batch >─ import_batch
dataset ─< observation
dataset ─< analysis_run ─< region_result
                         ├─< trace_frame
                         └─< artifact
method_definition
audit_event
```

## 3. 表职责

| 表 | 内容 |
|---|---|
| `dataset` | 冻结版本、来源、哈希和行数 |
| `import_batch` | 一次 CSV 上传记录 |
| `dataset_batch` | 数据集与导入批次的多对多关系 |
| `observation` | 每个测区、时间点的值和质量 |
| `method_definition` | 可用方法与待接入占位 |
| `analysis_run` | 一次运行、方法、参数、`as_of` 与状态 |
| `region_result` | 测区最终 `predict.v1` 和结构化摘要 |
| `trace_frame` | 逐点证据，同时保存结构化字段和原始 payload |
| `artifact` | 导出文件、相对路径、大小和 SHA-256 |
| `audit_event` | 导入、开始运行、完成、失败、导出记录 |

## 4. 数据不变量

- `dataset_id`、`run_id` 全局唯一。
- 同一 `dataset_id + region_id + observed_at_utc` 不允许重复。
- `region_result` 主键为 `run_id + region_id`。
- `trace_frame` 主键为 `run_id + region_id + frame_index`。
- 冻结数据集没有更新接口。
- 新参数产生新 `run_id`，不覆盖旧运行。
- `quality=missing` 且位移为空时保存 `displacement_mm=NULL`。
- 无效点仍保存时间、质量、原因和原 CSV 行号。
- 算法调用前按 `as_of` 过滤数据库记录。
- 结果与 trace 在算法全部成功后再统一提交。

## 5. 时间与单位

- `observed_at_utc`：排序和算法查询；
- `timestamp_text`：保留原输入的 `+08:00` 等偏移；
- `tz_offset_min`：保留原偏移分钟数；
- `as_of_text`：保留运行截止时刻的原始表示；
- `RegionResult.payload`：保存算法原始 JSON，避免展示偏移丢失；
- 位移固定为 `mm`，下沉为正。

前端 v1 兼容迁移新增：

```text
observation.raw_payload         原始 CSV 行字段
analysis_run.method_id          baseline / dual
analysis_run.scope_region_id    单测区运行
analysis_run.frontend_params    camelCase 参数
analysis_run.compatibility_note 前后端参数语义差异
```

旧规范运行继续保留；前端 `GET /runs` 默认只显示带 `scope_region_id` 的单测区运行，避免多测区旧记录干扰时间轨道。

算法 v0.1.2 使用既有通用字段，不需要新增表或迁移列。应用启动时写入两条当前方法定义：

```text
sliding_window_rate_baseline / baseline-0.1.0
velocity_increment_persistence / dual-0.1.2
```

旧 `dual_ratio_persistence/0.1.0` 与 `sliding_rate_threshold/pending` 被标记为禁用，仅用于历史运行追溯。默认 `GET /runs` 只返回当前方法代码和版本对应的运行。

v0.3.2 交付数据库已重建为干净演示库，只保留当前两条方法定义、一份样例数据集和三次正式运行：

```text
PRED-001 dual C 区完整运行
PRED-002 baseline C 区完整运行
PRED-003 dual C 区截至 00:36
```

数据库包含 305 条观测、3 个测区结果和 159 条 trace；无旧版兼容运行。

## 6. 迁移

```powershell
$env:PYTHONPATH = (Resolve-Path .\src).Path
python -m alembic -c alembic.ini upgrade head
python -m alembic -c alembic.ini current
```

验证迁移降级与升级：

```powershell
python -m alembic -c alembic.ini downgrade -1
python -m alembic -c alembic.ini upgrade head
```

修改模型后生成新迁移：

```powershell
python -m alembic -c alembic.ini revision --autogenerate -m "describe change"
```

不能直接删除数据库代替迁移。

## 7. 备份与恢复

SQLite 单机备份步骤：

1. 停止后端；
2. 复制整个 `data/minesight_dev.db`；
3. 复制 `data/uploads/` 与 `data/exports/`；
4. 对副本计算 SHA-256；
5. 在另一目录恢复后启动后端；
6. 查询数据集、运行、trace 并重新导出。

PostgreSQL 环境使用 `pg_dump` 与 `pg_restore`，并同样备份文件目录。
