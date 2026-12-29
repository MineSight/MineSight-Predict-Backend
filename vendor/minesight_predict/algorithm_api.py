"""Backend-facing adapter containing only the two algorithm methods.

The backend owns imports, persistence, HTTP and database tables. This module
accepts normalized points and returns a run summary plus causal trace.
"""

from dataclasses import asdict
from datetime import datetime, timedelta
from itertools import combinations
from statistics import median
from typing import Any, Iterable

try:
    from .minesight import Config, Point, run_region
    from .baseline_adapter import run_baseline
except ImportError:
    from minesight import Config, Point, run_region
    from baseline_adapter import run_baseline

ALGORITHM_VERSION = "algorithm-adapter-0.1.3"

METHODS = {
    "baseline": {
        "method_code": "sliding_window_rate_baseline",
        "method_version": "baseline-0.1.0",
        "method": "sliding_window_rate_threshold",
        "label": "滑窗速率阈值",
        "tag": "方法 A · 基线",
        "description": "使用当前速率窗口与历史速率基线，并要求连续通过。",
        "default_params": {"windowMinutes": 6, "baselineMinutes": 14, "guardMinutes": 3,
                           "minWindowSamples": 4, "minBaselineSamples": 5,
                           "rateRatioThreshold": 1.6, "minAbsRateIncrease": 0.03,
                           "rateFloorMmMin": 0.02, "persistence": 3},
    },
    "dual": {
        "method_code": "velocity_increment_persistence",
        "method_version": "dual-0.1.2",
        "method": "dual_criteria_persistence",
        "label": "速率比 + 位移增量比 + 持续性",
        "tag": "方法 B · 改进",
        "description": "同时检查速率比和等时长位移增量比，再进行持续性确认。",
        "default_params": {
            "shortWindowMinutes": 5, "incrementWindowMinutes": 10,
            "minVelocitySamples": 4, "minIncrementSamples": 6,
            "minCoverage": 0.7, "rateRatioThreshold": 1.4,
            "incrementRatioThreshold": 1.35, "velocityFloorMmMin": 0.02,
            "incrementFloorMm": 0.2, "persistence": 3,
            "confirmDurationMinutes": 2, "maxGapMinutes": 3,
        },
    },
}


def method_metadata() -> dict[str, Any]:
    """Return the GET /methods payload."""
    return {"methods": [
        {**METHODS["baseline"], "method_id": "baseline", "param_schema": [
            {"key": "windowMinutes", "label": "回看窗", "unit": "min", "min": 2, "max": 60, "step": 1, "integer": True},
            {"key": "baselineMinutes", "label": "历史基线窗", "unit": "min", "min": 5, "max": 60, "step": 1, "integer": True},
            {"key": "guardMinutes", "label": "保护间隔", "unit": "min", "min": 0, "max": 20, "step": 1, "integer": True},
            {"key": "minWindowSamples", "label": "当前窗最少样本", "unit": "点", "min": 3, "max": 60, "step": 1, "integer": True},
            {"key": "minBaselineSamples", "label": "基线窗最少样本", "unit": "点", "min": 3, "max": 60, "step": 1, "integer": True},
            {"key": "rateRatioThreshold", "label": "速率比阈值", "unit": "倍", "min": 1.01, "max": 8, "step": 0.01},
            {"key": "minAbsRateIncrease", "label": "最小绝对增量", "unit": "mm/min", "min": 0, "max": 2, "step": 0.01},
            {"key": "rateFloorMmMin", "label": "速率分母下限", "unit": "mm/min", "min": 0.001, "max": 0.5, "step": 0.01, "advanced": True},
            {"key": "persistence", "label": "连续超阈", "unit": "点", "min": 2, "max": 12, "step": 1, "integer": True},
        ]},
        {**METHODS["dual"], "method_id": "dual", "param_schema": [
            {"key": "shortWindowMinutes", "label": "短窗", "unit": "min", "min": 2, "max": 20, "step": 1, "integer": True},
            {"key": "incrementWindowMinutes", "label": "增量窗", "unit": "min", "min": 5, "max": 60, "step": 1, "integer": True},
            {"key": "minVelocitySamples", "label": "最少速率样本", "unit": "点", "min": 3, "max": 30, "step": 1, "integer": True},
            {"key": "minIncrementSamples", "label": "最少增量样本", "unit": "点", "min": 6, "max": 60, "step": 1, "integer": True},
            {"key": "minCoverage", "label": "最小覆盖率", "unit": "比例", "min": 0.1, "max": 1, "step": 0.05},
            {"key": "rateRatioThreshold", "label": "速率比阈值", "unit": "倍", "min": 1.1, "max": 8, "step": 0.1},
            {"key": "incrementRatioThreshold", "label": "增量比阈值", "unit": "倍", "min": 1.1, "max": 8, "step": 0.1},
            {"key": "persistence", "label": "持续确认", "unit": "点", "min": 2, "max": 12, "step": 1, "integer": True},
            {"key": "velocityFloorMmMin", "label": "速率分母下限", "unit": "mm/min", "min": 0.001, "max": 0.5, "step": 0.01, "advanced": True},
            {"key": "incrementFloorMm", "label": "增量分母下限", "unit": "mm", "min": 0.001, "max": 5, "step": 0.01, "advanced": True},
            {"key": "confirmDurationMinutes", "label": "最少确认时长", "unit": "min", "min": 0, "max": 20, "step": 1, "advanced": True},
            {"key": "maxGapMinutes", "label": "断段间隔", "unit": "min", "min": 1, "max": 60, "step": 1, "advanced": True},
        ]},
    ]}


def _validate(method_id: str, params: dict[str, Any]) -> dict[str, Any]:
    if method_id not in METHODS:
        raise ValueError(f"unknown method_id: {method_id}")
    unknown = sorted(set(params).difference(METHODS[method_id]["default_params"]))
    if unknown:
        raise ValueError(f"unknown parameters: {', '.join(unknown)}")
    values = {**METHODS[method_id]["default_params"], **params}
    integer_keys = {"minSamples", "minWindowSamples", "minBaselineSamples", "persistence", "minVelocitySamples", "minIncrementSamples"}
    for key, value in values.items():
        if key in integer_keys and (type(value) is not int or value <= 0):
            raise ValueError(f"{key} must be a positive integer")
        if key not in integer_keys and (type(value) not in (int, float) or value <= 0):
            raise ValueError(f"{key} must be positive")
    if method_id == "dual" and values["minCoverage"] > 1:
        raise ValueError("minCoverage must be <= 1")
    if method_id == "dual" and values["incrementWindowMinutes"] <= values["shortWindowMinutes"]:
        raise ValueError("incrementWindowMinutes must be greater than shortWindowMinutes")
    return values


def validate_parameters(method_id: str, params: dict[str, Any]) -> dict[str, Any]:
    """Public validation entry required by the backend adapter."""
    return _validate(method_id, params)


def _slope(points: list[Point]) -> float | None:
    pairs = [
        (points[j].displacement_mm - points[i].displacement_mm)
        / ((points[j].timestamp - points[i].timestamp).total_seconds() / 60)
        for i, j in combinations(range(len(points)), 2)
    ]
    return median(pairs) if pairs else None


def _points_in(points: list[Point], start: datetime, end: datetime) -> list[Point]:
    return [p for p in points if start <= p.timestamp <= end and p.quality == "ok" and p.displacement_mm is not None]



def run_algorithm(points: Iterable[Point], *, method_id: str, params: dict[str, Any] | None = None,
                  run_id: str, import_id: str, region_id: str, source: str = "unknown",
                  as_of: datetime | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Backend adapter entry point. It has no database or HTTP dependency."""
    values = _validate(method_id, params or {})
    ordered = sorted(points, key=lambda p: p.timestamp)
    cutoff = as_of or (ordered[-1].timestamp if ordered else None)
    if cutoff is None:
        raise ValueError("empty points require as_of")
    visible = [p for p in ordered if p.timestamp <= cutoff]
    if method_id == "dual":
        config = Config(velocity_window_min=float(values["shortWindowMinutes"]), increment_window_min=float(values["incrementWindowMinutes"]),
                        velocity_min_samples=int(values["minVelocitySamples"]), increment_min_samples=int(values["minIncrementSamples"]),
                        min_coverage=float(values["minCoverage"]),
                        velocity_ratio_min=float(values["rateRatioThreshold"]), increment_ratio_min=float(values["incrementRatioThreshold"]),
                        confirm_points=int(values["persistence"]), confirm_duration_min=float(values["confirmDurationMinutes"]),
                        max_gap_min=float(values["maxGapMinutes"]), velocity_floor_mm_min=float(values["velocityFloorMmMin"]),
                        increment_floor_mm=float(values["incrementFloorMm"]))
        summary, raw_frames = run_region(visible, region_id=region_id, source=source, run_id=run_id, config=config, as_of=cutoff)
        frames = []
        for index, frame in enumerate(raw_frames):
            frames.append({
                "index": index, "timestamp": frame["as_of"],
                "as_of": frame["as_of"],
                "ms": int(datetime.fromisoformat(frame["as_of"]).timestamp() * 1000),
                "quality": frame["quality"], "raw": frame["displacement_mm"],
                "processed": frame["displacement_mm"], "valid": frame["quality"] == "ok",
                "reasons": frame["failed_checks"], "status": frame["status"],
                "phase": "confirmed" if frame["confirmed_now"] else "candidate" if summary.get("candidate_at") == frame["as_of"] else "monitoring",
                "reason": frame["reason"], "candidate": summary.get("candidate_at") == frame["as_of"],
                "firstPass": frame["first_pass_now"],
                "confirmed": frame["confirmed_now"], "confirmed_now": frame["confirmed_now"], "rate": None,
                "evaluated": frame["criteria_met"] is not None,
                "vShort": None, "vRef": None,
                "recentAvgRate": None, "referenceAvgRate": None,
                "rateRatio": frame["velocity_ratio"], "incrementRatio": frame["increment_ratio"],
                "passRate": frame["velocity_ratio"] is not None and frame["velocity_ratio"] >= values["rateRatioThreshold"],
                "passIncrement": frame["increment_ratio"] is not None and frame["increment_ratio"] >= values["incrementRatioThreshold"],
                "persistenceCount": frame["consecutive_hits"], "persistenceRequired": values["persistence"],
                "rateRatioThreshold": values["rateRatioThreshold"],
                "incrementRatioThreshold": values["incrementRatioThreshold"],
                "epsilon": values["velocityFloorMmMin"], "recentSamples": frame["windows"].get("velocity_recent", {}).get("sample_count", 0),
                "referenceSamples": frame["windows"].get("increment_prior", {}).get("sample_count", 0),
                "recentWindow": frame["windows"].get("velocity_recent"),
                "referenceWindow": frame["windows"].get("increment_prior"),
                "windows": frame["windows"],
                "recentComplete": not bool(frame["windows"].get("velocity_recent", {}).get("reason")),
                "referenceComplete": not bool(frame["windows"].get("increment_prior", {}).get("reason")),
                "failureReason": frame["failed_checks"],
            })
    else:
        baseline_config = {
            "window_minutes": float(values["windowMinutes"]),
            "baseline_minutes": float(values["baselineMinutes"]),
            "guard_minutes": float(values["guardMinutes"]),
            "persistence_windows": int(values["persistence"]),
            "rate_ratio_threshold": float(values["rateRatioThreshold"]),
            "rate_floor_mm_per_min": float(values["rateFloorMmMin"]),
            "min_abs_rate_increase_mm_per_min": float(values["minAbsRateIncrease"]),
            "min_window_points": int(values["minWindowSamples"]),
            "min_baseline_points": int(values["minBaselineSamples"]),
        }
        result, frames = run_baseline(visible, region_id=region_id, run_id=run_id, config=baseline_config)
        result["parameters"] = {"software_version": "baseline-adapter-0.1.3", "method_id": method_id,
                                "method_code": METHODS[method_id]["method_code"],
                                "method_version": METHODS[method_id]["method_version"], **result.get("parameters", {}), **values}
        return result, frames
    last = frames[-1] if frames else None
    confirmed = next((f for f in frames if f.get("confirmed")), None)
    candidate = next((f for f in frames if f.get("candidate")), None)
    final_status = last["status"] if last else "insufficient"
    if method_id == "dual":
        result = summary
        if result.get("confirmed_at") is None:
            result["candidate_at"] = None
        result["parameters"] = {"software_version": "dual-method-adapter-0.1.3", "method_id": method_id,
                                **result.get("parameters", {}), **values}
        return result, frames
    result = {"schema_version": "predict.v1", "run_id": run_id, "region_id": region_id, "source": source,
              "as_of": cutoff.isoformat(), "status": final_status,
              "candidate_at": (candidate.get("candidate_at") if candidate else None),
              "confirmed_at": confirmed["timestamp"] if confirmed else None, "failure_at": None, "interval": None,
              "reason": last.get("reason", "") if last else "no_observations", "method": METHODS[method_id]["method"],
              "parameters": {"software_version": "dual-method-adapter-0.1.2", "method_id": method_id,
                             "first_pass_at": next((f["timestamp"] for f in frames if f.get("firstPass")), None),
                             "candidate_at_policy": "first_passing_rate_ratio", **values}}
    return result, frames
