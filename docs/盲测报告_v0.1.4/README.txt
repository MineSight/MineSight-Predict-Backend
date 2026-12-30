# 第二轮盲测评估报告（algorithm-adapter-0.1.4）

## 内容

- `第二轮盲测评估报告_v0.1.4.docx`：正式评估报告（含总体指标、失败用例、旧版同数据参考对比、按场景和采样间隔明细）
- `第二轮失败用例.csv`：12 条需关注记录
- `第二轮评估指标.json`：机器可读指标

## 运行信息

- 数据：`tests/第二轮盲测_v0.1.4/`，84 个用例、4746 行
- 数据提交：`d8537ae`
- 算法分支：`algorithm-v014-blind-round2`
- 算法提交：`1d6ac25`
- 冻结配置：`docs/ALGORITHM_FREEZE_v0.1.4.json`
- 运行次数：baseline 84 次 + dual 84 次 = 168 次
- 参数：严格使用冻结清单，未调整

## 正式结果摘要

- baseline：TP 22、FN 2、FP 0、TN 48；加速场景 insufficient 0、非加速场景 insufficient 0；长缺测正确 12/12
- dual：TP 22、FN 2、FP 0、TN 48；加速场景 insufficient 0、非加速场景 insufficient 0；长缺测正确 12/12
- 误报率均为 0
- 候选时间均在 ±5 步内
- 确认延迟：baseline 19/22、dual 17/22 在 0–10 步内

报告正文另含 v0.1.3 在同一套第二轮数据上的旧版参考对比；该对比不是第二轮正式结果。
