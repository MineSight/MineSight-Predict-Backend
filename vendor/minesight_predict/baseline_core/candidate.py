"""持续确认后的候选起点（拐点）估计。

候选起点只用于事后解释，不参与 confirmed_at 的触发；并且只使用确认时刻
及之前的数据，避免用未来数据回填当时的判断。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

from .config import DetectorConfig
from .models import Segment
from .util import minutes_between, ols_sse


@dataclass(frozen=True)
class CandidateEstimate:
    timestamp: datetime
    local_index: int
    model: str
    sse: float | None
    bic: float | None
    fallback: bool


def _bic(sse: float, count: int, parameters: int = 3) -> float:
    safe_sse = max(sse, 1e-20)
    return count * math.log(safe_sse / count) + parameters * math.log(count)


def estimate_candidate_onset(
    segment: Segment,
    confirm_local_index: int,
    config: DetectorConfig,
    fallback_timestamp: datetime,
    fallback_local_index: int,
) -> CandidateEstimate:
    """在确认点及之前的数据上比较两种连续分段模型。

    - L：基线线性 + 拐点后线性（速率阶跃）
    - Q：基线线性 + 拐点后二次项（平滑加速）

    用 BIC 选择更简约的模型，并返回其拐点。单点尖峰候选不参与拟合，但
    仍保留在清洗数据中。
    """

    rows = segment.rows[: confirm_local_index + 1]
    count = len(rows)
    usable = [i for i, row in enumerate(rows) if not row.spike_suspect]
    min_side = config.candidate_min_side_points
    if count < 2 * min_side or len(usable) < 2 * min_side:
        return CandidateEstimate(
            timestamp=fallback_timestamp,
            local_index=fallback_local_index,
            model="first_passing_window_start_fallback",
            sse=None,
            bic=None,
            fallback=True,
        )

    origin = segment.start
    times = [minutes_between(origin, row.timestamp) for row in rows]
    values = [float(row.displacement or 0.0) for row in rows]
    best: tuple[float, int, str, float, int] | None = None
    # 候选拐点必须给两侧各留 min_side 个可用点；候选时刻不晚于确认时刻。
    for k in range(min_side - 1, count - min_side):
        pre = [i for i in usable if i <= k]
        post = [i for i in usable if i > k]
        if len(pre) < min_side or len(post) < min_side:
            continue
        tk = times[k]
        features_l: list[list[float]] = []
        features_q: list[list[float]] = []
        targets: list[float] = []
        for i in usable:
            x = times[i] - tk
            features_l.append([1.0, x, max(0.0, x)])
            features_q.append([1.0, x, max(0.0, x) ** 2])
            targets.append(values[i])
        for label, features in (("hinge_linear", features_l), ("hinge_quadratic", features_q)):
            sse = ols_sse(features, targets)
            if sse is None:
                continue
            bic = _bic(sse, len(targets), parameters=3)
            candidate = (bic, k, label, sse, k)
            if best is None or candidate[:3] < best[:3]:
                best = candidate
    if best is None:
        return CandidateEstimate(
            timestamp=fallback_timestamp,
            local_index=fallback_local_index,
            model="first_passing_window_start_fallback",
            sse=None,
            bic=None,
            fallback=True,
        )
    bic, local_index, model, sse, _ = best
    return CandidateEstimate(
        timestamp=segment.rows[local_index].timestamp,
        local_index=local_index,
        model=model,
        sse=round(sse, 12),
        bic=round(bic, 6),
        fallback=False,
    )
