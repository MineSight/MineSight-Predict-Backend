"""算法配置与派生参数。"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class DetectorConfig:
    """滑窗速率动态基线检测配置。

    时间参数使用分钟，点数由各测区名义采样间隔换算；这样改变采样间隔时
    仍保持同一时间尺度。
    """

    schema_version: str = "predict.v1"
    # 时间窗口（分钟）
    window_minutes: float = 6.0
    baseline_minutes: float = 14.0
    guard_minutes: float = 3.0
    # 判据
    persistence_windows: int = 3
    rate_ratio_threshold: float = 1.6
    rate_floor_mm_per_min: float = 0.02
    min_abs_rate_increase_mm_per_min: float = 0.03
    # 分段
    gap_break_factor: float = 3.0
    min_long_gap_minutes: float = 5.0
    # 最少点数
    min_window_points: int = 4
    min_baseline_points: int = 5
    min_guard_points: int = 1
    # 质检（仅提示，不改值）
    spike_mad_k: float = 8.0
    spike_min_abs_mm: float = 0.2
    # 候选起点估计
    candidate_min_side_points: int = 4

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def config_hash(self) -> str:
        canonical = json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:10]


@dataclass(frozen=True)
class DerivedWindow:
    """由名义采样间隔换算得到的点数窗口。"""

    nominal_interval_minutes: float
    window_points: int
    baseline_points: int
    guard_points: int
    window_span_minutes: float
    baseline_span_minutes: float
    guard_span_minutes: float
    gap_break_minutes: float
    min_evidence_points: int
    min_first_window_index: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def derive_window(config: DetectorConfig, nominal_interval_minutes: float) -> DerivedWindow:
    """把分钟窗口换算为离散点数。

    窗口包含首尾两个点，因此 point = round(duration / interval) + 1。
    当采样过稀时，窗口至少保留 min_*_points 个点，并在参数清单中披露。
    """

    interval = max(float(nominal_interval_minutes), 1e-9)
    window_points = max(
        config.min_window_points,
        int(round(config.window_minutes / interval)) + 1,
    )
    baseline_points = max(
        config.min_baseline_points,
        int(round(config.baseline_minutes / interval)) + 1,
        window_points + 1,
    )
    guard_points = max(
        config.min_guard_points,
        int(round(config.guard_minutes / interval)),
    )
    gap_break_minutes = max(
        config.gap_break_factor * interval,
        config.min_long_gap_minutes,
    )
    # 确认第 K 个连续窗口最早需要的点数：
    # 基线窗 + 保护间隔 + 当前窗 + (K-1) 个追加确认点。
    min_evidence_points = (
        baseline_points + guard_points + window_points + max(config.persistence_windows - 1, 0)
    )
    return DerivedWindow(
        nominal_interval_minutes=interval,
        window_points=window_points,
        baseline_points=baseline_points,
        guard_points=guard_points,
        window_span_minutes=(window_points - 1) * interval,
        baseline_span_minutes=(baseline_points - 1) * interval,
        guard_span_minutes=guard_points * interval,
        gap_break_minutes=gap_break_minutes,
        min_evidence_points=min_evidence_points,
        min_first_window_index=baseline_points + guard_points + window_points - 1,
    )
