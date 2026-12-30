# 第一轮独立盲测输入（ALGORITHM_FREEZE_v0.1.3）

本目录只包含**无答案输入**，用于第一轮独立盲测。

- 84 个独立合成测区，共 4746 行；
- 每条序列 60 分钟，覆盖不同采样间隔；
- 输入字段：`region_id,timestamp,displacement_mm,quality,source`；
- `inputs/series.csv`：全部测区合并输入；
- `inputs/cases/B1-XXX.csv`：单用例输入；
- `manifest_public.json`：公开清单（仅 case_id、行数、采样间隔、SHA-256）。

场景标签、真实变化点、随机种子、噪声强度、trace 和评估结果由独立测试负责人
另行封存，**不在此目录**。请不要向本目录添加标签或答案文件。

冻结参数与算法版本见仓库中的：

```text
docs/ALGORITHM_FREEZE_v0.1.3.md
docs/ALGORITHM_FREEZE_v0.1.3.json
```

运行口径：严格使用冻结文件中的 `baseline` / `dual` 参数，盲测期间不调整参数。
