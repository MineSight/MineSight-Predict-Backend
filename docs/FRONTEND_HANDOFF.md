# 前端联调说明

当前前端负责人清单 v1 已接入。推荐按 `前端接口清单核对结果_v1.md` 对接；`/api/v1/meta`、`/imports/sample`、单测区 `PRED-xxx` 和 `/runs/{id}/trace` 是最新兼容流程。下文规范接口继续用于后端与数据库调试。

## 1. 启动后端

运行 `启动后端.cmd`，访问：

```text
http://127.0.0.1:8000/docs
```

前端在开发配置中只保存一个变量：

```text
API_BASE_URL=http://127.0.0.1:8000/api/v1
```

不要把数据库路径、算法路径或接口字段分散写死在页面里。

## 2. 页面必须保存的编号

```text
dataset_id
run_id
region_id
frame_index 或 observed_at
left_run_id / right_run_id
```

刷新或复制链接后，应能根据这些编号恢复页面。

## 3. 第一步接入流程

### 上传与质检

```text
POST /api/v1/imports
```

成功后保存 `import_id` 和 `dataset_id`，显示 `stats/regions/warnings`。`all_rows` 与 `/imports/{id}/rows` 均已支持。

### 获取测区

```text
GET /api/v1/datasets/{dataset_id}/regions
```

### 获取可用方法

```text
GET /api/v1/methods
```

前端方法下拉框必须由该接口生成。当前只启用双判据方法；基线方法未返回，前端不应写死第二项可计算。

### 重新计算

```text
POST /api/v1/runs
```

成功后保存 `run_id`，不要只保存“当前结果”。

### 三线同屏

分别使用：

```text
GET /api/v1/datasets/{dataset_id}/regions/{region_id}/observations
GET /api/v1/runs/{run_id}/regions/{region_id}/trace
```

位移来自训练数据集或 trace，短窗/参考窗统计来自 trace 的 `windows`。

### 点击解释

直接显示当前 trace 帧的：

```text
windows
velocity_ratio
increment_ratio
consecutive_hits
failed_checks
segment_reset
```

前端不要重新实现阈值判断。

### 逐点回放

- 已保存运行：按 `frame_index` 显示该运行已经保存的前缀；
- 改变截止时刻：重新调用 `POST /api/v1/runs` 产生新 `run_id`；
- 不能先加载完整运行再假装当时已经作出判断。

### 历史对照

```text
GET /api/v1/comparisons?left_run_id=...&right_run_id=...
```

展示方法和参数是否相同，再展示每个测区的状态与关键时间。

### 导出

```text
GET /api/v1/runs/{run_id}/regions/{region_id}/export?format=json
GET /api/v1/runs/{run_id}/regions/{region_id}/export?format=csv
```

## 4. 错误与状态处理

- 网络失败：显示“无法连接本地后端”；
- 400：读取 CSV 质检错误并定位文件问题；
- 409：重复导入、数据集未冻结；
- 422：方法未启用或参数不合法；
- 500：显示 `request_id`，便于查看后端日志；
- `candidate_at/confirmed_at = null` 不显示为 0；
- `status=insufficient` 必须显示证据不足，不能显示未检出加速为“安全”。

## 5. CORS

`.env` 中只配置实际前端地址，例如：

```dotenv
CORS_ORIGINS=http://127.0.0.1:5173,http://localhost:5173
```

修改后重启后端。不要直接用 `file://` 打开页面后假设生产环境行为一致。

## 6. 联调固定场景

1. 上传 `samples/series.csv`；
2. 校验 305 原始、284 有效、21 无效；
3. 切换 C/E 测区；
4. 用默认参数创建运行；
5. C 区显示 `accelerating`，候选 00:35，确认 00:37；
6. E 区显示 `insufficient`；
7. 点击 C 区确认帧查看窗口；
8. 用 `as_of=00:36` 新建运行，C 区为 `no_change`、候选存在、确认仍为空；
9. 对照两个 `run_id`；
10. 导出 C 区 JSON 与 CSV。
