"""滑窗速率动态基线检测、持续确认与逐点回放。"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .candidate import CandidateEstimate, estimate_candidate_onset
from .config import DetectorConfig
from .models import RegionSeries, RowRecord, Segment
from .util import (
    adjacent_median_slope,
    minutes_between,
    theil_sen_slope,
)

PRIMARY_METHOD = "sliding_window_rate_baseline"
COMPARISON_METHOD = "sliding_window_increment_ratio"
SUPPORTED_METHODS = (PRIMARY_METHOD, COMPARISON_METHOD)


@dataclass
class Evidence:
    """一个当前窗口结束点上的完整判据证据。"""

    region_id: str
    segment_id: str
    row_number: int
    timestamp_iso: str
    local_index: int
    window_first_index: int
    window_last_index: int
    window_first_timestamp: str
    window_last_timestamp: str
    baseline_first_timestamp: str
    baseline_last_timestamp: str
    current_rate_mm_per_min: float
    baseline_rate_mm_per_min: float
    rate_ratio: float
    denominator_mm_per_min: float
    threshold_rate_mm_per_min: float
    rate_ratio_pass: bool
    absolute_increase_pass: bool
    window_pass: bool
    failure_reason: str
    consecutive_pass: int
    confirmed_here: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "region_id": self.region_id,
            "segment_id": self.segment_id,
            "row_number": self.row_number,
            "timestamp": self.timestamp_iso,
            "local_index": self.local_index,
            "window_first_timestamp": self.window_first_timestamp,
            "window_last_timestamp": self.window_last_timestamp,
            "baseline_first_timestamp": self.baseline_first_timestamp,
            "baseline_last_timestamp": self.baseline_last_timestamp,
            "current_rate_mm_per_min": round(self.current_rate_mm_per_min, 8),
            "baseline_rate_mm_per_min": round(self.baseline_rate_mm_per_min, 8),
            "rate_ratio": round(self.rate_ratio, 8),
            "denominator_mm_per_min": round(self.denominator_mm_per_min, 8),
            "threshold_rate_mm_per_min": round(self.threshold_rate_mm_per_min, 8),
            "rate_ratio_pass": self.rate_ratio_pass,
            "absolute_increase_pass": self.absolute_increase_pass,
            "window_pass": self.window_pass,
            "failure_reason": self.failure_reason,
            "consecutive_pass": self.consecutive_pass,
            "confirmed_here": self.confirmed_here,
        }


@dataclass
class RegionDetection:
    region: RegionSeries
    method: str
    status: str
    candidate_at: datetime | None
    confirmed_at: datetime | None
    reason: str
    parameters: dict[str, Any]
    evidence: list[Evidence] = field(default_factory=list)
    point_status: dict[int, str] = field(default_factory=dict)
    evidence_by_row: dict[int, Evidence] = field(default_factory=dict)
    candidate_model: str | None = None
    candidate_bic: float | None = None
    max_consecutive_pass: int = 0
    latest_segment_eval_count: int = 0
    confirmation_segment_id: str | None = None

    @property
    def as_of(self) -> datetime | None:
        return self.region.as_of

    @property
    def run_id(self) -> str:
        return getattr(self.region, "_run_id", "")

    def to_result(self, run_id: str) -> dict[str, Any]:
        """导出严格遵循 result.example.json 字段的结果。"""

        return {
            "schema_version": "predict.v1",
            "run_id": run_id,
            "region_id": self.region.region_id,
            "source": self.region.source,
            "as_of": self.region.as_of.isoformat(timespec="seconds") if self.region.as_of else None,
            "status": self.status,
            "candidate_at": self.candidate_at.isoformat(timespec="seconds") if self.candidate_at else None,
            "confirmed_at": self.confirmed_at.isoformat(timespec="seconds") if self.confirmed_at else None,
            "failure_at": None,
            "interval": None,
            "reason": self.reason,
            "method": self.method,
            "parameters": self.parameters,
        }


def _estimator(method: str):
    if method == PRIMARY_METHOD:
        return theil_sen_slope
    if method == COMPARISON_METHOD:
        return adjacent_median_slope
    raise ValueError(f"未知检测方法：{method}")


def build_region_parameters(
    region: RegionSeries,
    config: DetectorConfig,
    method: str,
) -> dict[str, Any]:
    """输出窗口、阈值、持续性、分母处理和候选估计口径。"""

    derived = region.derived_window
    estimator_label = (
        "theil_sen_median_of_all_pairwise_slopes"
        if method == PRIMARY_METHOD
        else "median_of_adjacent_displacement_increment_slopes"
    )
    return {
        "window_minutes": round(config.window_minutes, 6),
        "window_points": derived.window_points,
        "window_span_minutes": round(derived.window_span_minutes, 6),
        "baseline_minutes": round(config.baseline_minutes, 6),
        "baseline_points": derived.baseline_points,
        "baseline_span_minutes": round(derived.baseline_span_minutes, 6),
        "guard_minutes": round(config.guard_minutes, 6),
        "guard_points": derived.guard_points,
        "guard_span_minutes": round(derived.guard_span_minutes, 6),
        "sample_interval_minutes": round(region.nominal_interval_minutes, 6),
        "persistence_windows": config.persistence_windows,
        "rate_ratio_threshold": config.rate_ratio_threshold,
        "rate_floor_mm_per_min": config.rate_floor_mm_per_min,
        "min_abs_rate_increase_mm_per_min": config.min_abs_rate_increase_mm_per_min,
        "min_evidence_points": derived.min_evidence_points,
        "gap_break_minutes": round(derived.gap_break_minutes, 6),
        "rate_estimator": estimator_label,
        "baseline_estimator": estimator_label,
        "denominator_policy": "max(baseline_rate_mm_per_min, rate_floor_mm_per_min)",
        "threshold_formula": (
            "max(rate_ratio_threshold * max(baseline_rate_mm_per_min, rate_floor_mm_per_min), "
            "baseline_rate_mm_per_min + min_abs_rate_increase_mm_per_min)"
        ),
        "pass_rule": (
            "rate_ratio >= rate_ratio_threshold && "
            "current_rate - baseline_rate >= min_abs_rate_increase && "
            "current_rate >= threshold_rate"
        ),
        "persistence_rule": "同一有效段内连续 persistence_windows 个窗口通过",
        "candidate_method": (
            "BIC 比较连续 hinge_linear 与 hinge_quadratic；仅使用确认点及之前数据，"
            "尖峰候选不参与拟合"
        ),
        "candidate_min_side_points": config.candidate_min_side_points,
        "failure_at_policy": "null（无独立失稳记录，不虚构失稳时刻）",
        "interval_policy": "null（未验证失稳区间与提前量）",
    }


def _confidence_for_region(region: RegionSeries, evidence: list[Evidence], latest_segment_eval_count: int, config: DetectorConfig) -> str:
    """生成面向复核人员的 insufficient 原因。"""

    if not region.rows:
        return "无记录；无法判断。"
    last = region.rows[-1]
    if not last.is_valid:
        return (
            f"as_of={last.timestamp_iso} 的记录不是有效观测（{last.exclude_reason or 'invalid'}），"
            "且此前尚未确认持续加速；按规则不跨越缺测、不填补、不推断。"
        )
    if not region.segments:
        return "当前没有连续有效段；证据不足。"
    latest = region.segments[-1]
    gaps = region.stats.get("long_gaps", []) if region.stats else []
    max_gap = max((float(gap["minutes"]) for gap in gaps), default=0.0)
    required = region.derived_window.min_evidence_points
    if latest.point_count < required:
        extra = f"；存在长缺口，最大 {max_gap:.1f} min，两侧未连算速度" if gaps else ""
        return (
            f"最新有效段 {latest.segment_id} 仅 {latest.point_count} 个有效点，低于持续确认所需的 "
            f"{required} 个点（当前窗 {region.derived_window.window_points} + 基线窗 "
            f"{region.derived_window.baseline_points} + 保护间隔 {region.derived_window.guard_points} + "
            f"持续性追加 {max(config.persistence_windows - 1, 0)}）{extra}。证据不足。"
        )
    return (
        f"最新有效段 {latest.segment_id} 已评估 {latest_segment_eval_count} 个窗口，"
        f"尚未达到连续 {config.persistence_windows} 个通过窗口；证据不足。"
    )


def detect_region(
    region: RegionSeries,
    config: DetectorConfig,
    method: str = PRIMARY_METHOD,
) -> RegionDetection:
    """在单个测区上执行逐点回放、持续确认和候选起点估计。"""

    if method not in SUPPORTED_METHODS:
        raise ValueError(f"不支持的方法：{method}")
    estimator = _estimator(method)
    derived = region.derived_window
    window = derived.window_points
    baseline = derived.baseline_points
    guard = derived.guard_points
    persistence = config.persistence_windows
    floor = config.rate_floor_mm_per_min
    ratio_threshold = config.rate_ratio_threshold
    min_abs = config.min_abs_rate_increase_mm_per_min

    evidence: list[Evidence] = []
    confirmation: dict[str, Any] | None = None
    max_consecutive = 0

    for segment in region.segments:
        rows = segment.rows
        origin = segment.start
        times = [minutes_between(origin, row.timestamp) for row in rows]
        values = [float(row.displacement or 0.0) for row in rows]
        consecutive = 0
        for local_index in range(derived.min_first_window_index, len(rows)):
            current_points = list(zip(times[local_index - window + 1 : local_index + 1], values[local_index - window + 1 : local_index + 1]))
            baseline_end = local_index - window - guard
            baseline_start = baseline_end - baseline + 1
            baseline_points = list(zip(times[baseline_start : baseline_end + 1], values[baseline_start : baseline_end + 1]))
            current_rate = estimator(current_points)
            baseline_rate = estimator(baseline_points)
            if current_rate is None or baseline_rate is None:
                continue
            denominator = max(baseline_rate, floor)
            ratio = current_rate / denominator
            threshold = max(ratio_threshold * denominator, baseline_rate + min_abs)
            ratio_ok = ratio >= ratio_threshold
            absolute_ok = (current_rate - baseline_rate) >= min_abs
            passed = ratio_ok and absolute_ok and current_rate >= threshold
            consecutive = consecutive + 1 if passed else 0
            max_consecutive = max(max_consecutive, consecutive)
            failure_parts: list[str] = []
            if not ratio_ok:
                failure_parts.append("rate_ratio_below_threshold")
            if not absolute_ok:
                failure_parts.append("absolute_increase_below_threshold")
            if passed:
                failure_parts = []
            timestamp = rows[local_index].timestamp
            item = Evidence(
                region_id=region.region_id,
                segment_id=segment.segment_id,
                row_number=rows[local_index].row_number,
                timestamp_iso=rows[local_index].timestamp_iso,
                local_index=local_index,
                window_first_index=local_index - window + 1,
                window_last_index=local_index,
                window_first_timestamp=rows[local_index - window + 1].timestamp_iso,
                window_last_timestamp=rows[local_index].timestamp_iso,
                baseline_first_timestamp=rows[baseline_start].timestamp_iso,
                baseline_last_timestamp=rows[baseline_end].timestamp_iso,
                current_rate_mm_per_min=current_rate,
                baseline_rate_mm_per_min=baseline_rate,
                rate_ratio=ratio,
                denominator_mm_per_min=denominator,
                threshold_rate_mm_per_min=threshold,
                rate_ratio_pass=ratio_ok,
                absolute_increase_pass=absolute_ok,
                window_pass=passed,
                failure_reason=";".join(failure_parts) if failure_parts else "",
                consecutive_pass=consecutive,
                confirmed_here=False,
            )
            evidence.append(item)
            if confirmation is None and consecutive >= persistence:
                run_first_local = local_index - (persistence - 1)
                fallback_start_local = run_first_local - window + 1
                if fallback_start_local < 0:
                    fallback_start_local = 0
                fallback_timestamp = rows[fallback_start_local].timestamp
                candidate = estimate_candidate_onset(
                    segment=segment,
                    confirm_local_index=local_index,
                    config=config,
                    fallback_timestamp=fallback_timestamp,
                    fallback_local_index=fallback_start_local,
                )
                item.confirmed_here = True
                confirmation = {
                    "segment": segment,
                    "local_index": local_index,
                    "row": rows[local_index],
                    "timestamp": timestamp,
                    "run_first_local": run_first_local,
                    "candidate": candidate,
                }

    if confirmation is not None:
        confirmed_at = confirmation["timestamp"]
        candidate: CandidateEstimate = confirmation["candidate"]
        candidate_at = candidate.timestamp
        confirmed_row = confirmation["row"]
        confirmation_segment_id = confirmation["segment"].segment_id
        reason = (
            f"同一有效段内连续 {persistence} 个窗口通过：当前速率比 ≥ {ratio_threshold:g} 且 "
            f"绝对增量 ≥ {min_abs:g} mm/min。候选起点（确认后回看估计）为 "
            f"{candidate_at.isoformat(timespec='seconds')}，首次确认于 "
            f"{confirmed_at.isoformat(timespec='seconds')}；failure_at/interval 因缺少独立失稳记录保持 null。"
        )
        if not region.rows[-1].is_valid:
            reason += " as_of 当前记录无效，但已确认的加速状态不撤销。"
        candidate_model = candidate.model
        candidate_bic = candidate.bic
    else:
        confirmed_at = None
        candidate_at = None
        confirmation_segment_id = None
        candidate_model = None
        candidate_bic = None
        confirmed_row = None

    # 逐点回放：确认前只能依据当时及之前的信息；确认后状态不撤销。
    status_by_row: dict[int, str] = {}
    evidence_by_row = {item.row_number: item for item in evidence}
    segment_eval_counts: dict[str, int] = {}
    for row in region.rows:
        if confirmation is not None and confirmed_at is not None and row.timestamp >= confirmed_at:
            status_by_row[row.row_number] = "accelerating"
            continue
        if row.is_valid and row.segment_id:
            evidence_at_row = evidence_by_row.get(row.row_number)
            if evidence_at_row:
                segment_eval_counts[row.segment_id] = segment_eval_counts.get(row.segment_id, 0) + 1
            count = segment_eval_counts.get(row.segment_id, 0)
            status_by_row[row.row_number] = "no_change" if count >= persistence else "insufficient"
        else:
            status_by_row[row.row_number] = "insufficient"

    last = region.rows[-1] if region.rows else None
    latest_segment_eval_count = 0
    if last is not None and last.is_valid and last.segment_id:
        latest_segment_eval_count = sum(
            1 for item in evidence if item.segment_id == last.segment_id
        )

    if confirmation is not None:
        status = "accelerating" if last is not None and last.timestamp >= confirmed_at else status_by_row.get(last.row_number, "insufficient") if last else "insufficient"
    elif last is None:
        status = "insufficient"
    else:
        status = status_by_row.get(last.row_number, "insufficient")

    if status == "insufficient":
        if confirmation is not None:
            # 理论上确认后不会再 insufficient；保底说明。
            reason = reason
        else:
            reason = _confidence_for_region(region, evidence, latest_segment_eval_count, config)
    elif status == "no_change":
        spike_count = sum(1 for row in region.rows if row.spike_suspect)
        extra = "单点尖峰候选已保留但未形成持续确认；" if spike_count else ""
        reason = (
            f"最新有效段 {region.segments[-1].segment_id} 已评估 {latest_segment_eval_count} 个窗口，"
            f"未出现连续 {persistence} 个通过窗口；{extra}未检出持续加速。"
        )

    parameters = build_region_parameters(region, config, method)
    return RegionDetection(
        region=region,
        method=method,
        status=status,
        candidate_at=candidate_at,
        confirmed_at=confirmed_at,
        reason=reason or "",
        parameters=parameters,
        evidence=evidence,
        point_status=status_by_row,
        evidence_by_row=evidence_by_row,
        candidate_model=candidate_model,
        candidate_bic=candidate_bic,
        max_consecutive_pass=max_consecutive,
        latest_segment_eval_count=latest_segment_eval_count,
        confirmation_segment_id=confirmation_segment_id,
    )
