"""无第三方依赖的通用工具函数。"""

from __future__ import annotations

import json
import math
import statistics
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path
from typing import Iterable, Sequence


def parse_iso8601(value: str) -> tuple[datetime | None, str | None]:
    """解析带时区的 ISO-8601 时间；不接受无时区时间。"""

    text = (value or "").strip()
    if not text:
        return None, "missing_timestamp"
    normalized = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None, "invalid_timestamp"
    if dt.tzinfo is None or dt.utcoffset() is None:
        return None, "naive_timestamp"
    return dt, None


def isoformat_seconds(dt: datetime) -> str:
    """输出到秒的 ISO-8601；保留原时区偏移。"""

    if dt.microsecond:
        return dt.isoformat()
    return dt.isoformat(timespec="seconds")


def utc_isoformat(dt: datetime) -> str:
    """UTC 归一化时间，便于跨时区排序。"""

    return isoformat_seconds(dt.astimezone(timezone.utc)).replace("+00:00", "Z")


def utc_sort_key(dt: datetime) -> datetime:
    return dt.astimezone(timezone.utc)


def minutes_between(start: datetime, end: datetime) -> float:
    return (end - start).total_seconds() / 60.0


def seconds_between(start: datetime, end: datetime) -> float:
    return (end - start).total_seconds()


def safe_float(value: str | float | None) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        number = float(text)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def median(values: Sequence[float]) -> float | None:
    numbers = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    if not numbers:
        return None
    return float(statistics.median(numbers))


def mad(values: Sequence[float], center: float | None = None) -> float | None:
    """中位数绝对偏差（未乘 1.4826）。"""

    numbers = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    if not numbers:
        return None
    if center is None:
        center = statistics.median(numbers)
    return float(statistics.median(abs(v - center) for v in numbers))


def theil_sen_slope(points: Sequence[tuple[float, float]]) -> float | None:
    """所有点对斜率的中位数，对单点尖峰稳健。"""

    slopes: list[float] = []
    for (t1, y1), (t2, y2) in combinations(points, 2):
        dt = t2 - t1
        if dt > 0:
            slopes.append((y2 - y1) / dt)
    return median(slopes)


def adjacent_median_slope(points: Sequence[tuple[float, float]]) -> float | None:
    """相邻位移增量斜率的中位数，作为“位移增量比”比较方法。"""

    slopes: list[float] = []
    for (t1, y1), (t2, y2) in zip(points, points[1:]):
        dt = t2 - t1
        if dt > 0:
            slopes.append((y2 - y1) / dt)
    return median(slopes)


def robust_spike_flags(
    points: Sequence[tuple[float, float]],
    mad_k: float = 8.0,
    min_abs_mm: float = 0.2,
) -> list[bool]:
    """标记孤立单点尖峰候选。

    仅用于质检提示，不删除、不修改位移值。以内点线性插值残差为指标，
    阈值 = max(mad_k * 1.4826 * MAD, min_abs_mm)，至少需要 3 个点。
    """

    n = len(points)
    flags = [False] * n
    if n < 3:
        return flags
    residuals: list[float] = []
    for i in range(1, n - 1):
        t0, y0 = points[i - 1]
        t1, y1 = points[i]
        t2, y2 = points[i + 1]
        if t2 == t0:
            residual = y1 - (y0 + y2) / 2.0
        else:
            predicted = y0 + (y2 - y0) * ((t1 - t0) / (t2 - t0))
            residual = y1 - predicted
        residuals.append(residual)
    center = statistics.median(residuals)
    scale = statistics.median(abs(r - center) for r in residuals)
    threshold = max(mad_k * 1.4826 * scale, min_abs_mm)
    for offset, residual in enumerate(residuals, start=1):
        if abs(residual - center) > threshold:
            flags[offset] = True
    # 一个尖峰会让左右邻点的插值残差也变大。把连续的“疑似”归并为一次，
    # 仅保留残差绝对值最大的中心点，避免同一尖峰重复计数。
    refined = [False] * n
    i = 1
    while i < n - 1:
        if not flags[i]:
            i += 1
            continue
        j = i
        while j + 1 < n - 1 and flags[j + 1]:
            j += 1
        best = max(range(i, j + 1), key=lambda idx: abs(residuals[idx - 1] - center))
        refined[best] = True
        i = j + 1
    return refined


def solve_linear_system(a: list[list[float]], b: list[float]) -> list[float] | None:
    """小规模高斯消元（带主元），用于 3 参数线性最小二乘。"""

    n = len(b)
    matrix = [list(map(float, row)) + [float(b[i])] for i, row in enumerate(a)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(matrix[r][col]))
        if abs(matrix[pivot][col]) < 1e-14:
            return None
        if pivot != col:
            matrix[col], matrix[pivot] = matrix[pivot], matrix[col]
        pivot_value = matrix[col][col]
        for j in range(col, n + 1):
            matrix[col][j] /= pivot_value
        for row in range(n):
            if row == col:
                continue
            factor = matrix[row][col]
            if abs(factor) < 1e-18:
                continue
            for j in range(col, n + 1):
                matrix[row][j] -= factor * matrix[col][j]
    return [matrix[i][n] for i in range(n)]


def ols_sse(features: Sequence[Sequence[float]], y: Sequence[float]) -> float | None:
    """用正规方程拟合 3 参数线性模型并返回残差平方和。"""

    p = len(features[0]) if features else 0
    if p == 0 or len(features) != len(y) or len(features) < p:
        return None
    xtx = [[0.0] * p for _ in range(p)]
    xty = [0.0] * p
    for row, target in zip(features, y):
        for i in range(p):
            xty[i] += row[i] * target
            for j in range(p):
                xtx[i][j] += row[i] * row[j]
    beta = solve_linear_system(xtx, xty)
    if beta is None:
        return None
    sse = 0.0
    for row, target in zip(features, y):
        predicted = sum(coef * value for coef, value in zip(beta, row))
        sse += (target - predicted) ** 2
    return max(sse, 0.0)


def format_number(value: float | None, digits: int = 4) -> str:
    if value is None:
        return ""
    if abs(value) >= 1000:
        return f"{value:.0f}"
    return f"{value:.{digits}f}"


def write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def chunks(values: Sequence[str], size: int) -> Iterable[list[str]]:
    for i in range(0, len(values), size):
        yield list(values[i : i + size])
