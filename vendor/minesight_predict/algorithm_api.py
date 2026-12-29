"""Algorithm adapter v0.1.2 reconstructed from the backend handoff specification.

The official algorithm_api.py was not included with the handoff markdown.
This module keeps the same public interface so the official file can replace it
without changing HTTP, database, or frontend code.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from itertools import combinations
import math
from statistics import median
from typing import Any, Iterable

from .minesight import Config, Point as DualPoint, run_region as run_dual_region


ALGORITHM_VERSION = "algorithm-adapter-0.1.2"

_BASELINE_DEFAULTS: dict[str, Any] = {
    "windowMinutes": 6,
    "baselineMinutes": 14,
    "guardMinutes": 3,
    "minWindowSamples": 4,
    "minBaselineSamples": 5,
    "rateRatioThreshold": 1.6,
    "minAbsRateIncrease": 0.03,
    "rateFloorMmMin": 0.02,
    "persistence": 3,
}

_DUAL_DEFAULTS: dict[str, Any] = {
    "shortWindowMinutes": 5,
    "incrementWindowMinutes": 10,
    "minVelocitySamples": 4,
    "minIncrementSamples": 6,
    "minCoverage": 0.7,
    "rateRatioThreshold": 1.4,
    "incrementRatioThreshold": 1.35,
    "velocityFloorMmMin": 0.02,
    "incrementFloorMm": 0.2,
    "persistence": 3,
    "confirmDurationMinutes": 2,
    "maxGapMinutes": 3,
}


@dataclass(frozen=True)
class Point:
    timestamp: datetime
    displacement_mm: float | None
    quality: str = "ok"


def _number(value: Any, name: str, *, integer: bool = False) -> float | int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number")
    if not math.isfinite(float(value)):
        raise ValueError(f"{name} must be finite")
    if integer:
        if isinstance(value, float) and not value.is_integer():
            raise ValueError(f"{name} must be an integer")
        return int(value)
    return float(value)


def _validate_params(method_id: str, params: dict[str, Any]) -> dict[str, Any]:
    defaults = _BASELINE_DEFAULTS if method_id == "baseline" else _DUAL_DEFAULTS
    if not isinstance(params, dict):
        raise ValueError("params must be an object")
    unknown = sorted(set(params).difference(defaults))
    if unknown:
        raise ValueError(f"unknown parameters: {', '.join(unknown)}")
    merged = {**defaults, **params}

    if method_id == "baseline":
        integer_ranges = {
            "windowMinutes": (2, 60),
            "baselineMinutes": (5, 60),
            "guardMinutes": (0, 20),
            "minWindowSamples": (3, 60),
            "minBaselineSamples": (3, 60),
            "persistence": (2, 12),
        }
        for name, (minimum, maximum) in integer_ranges.items():
            merged[name] = _number(merged[name], name, integer=True)
            if not minimum <= merged[name] <= maximum:
                raise ValueError(f"{name} must be in [{minimum}, {maximum}]")
        for name in (
            "rateRatioThreshold",
            "minAbsRateIncrease",
            "rateFloorMmMin",
        ):
            merged[name] = _number(merged[name], name)
        if merged["rateRatioThreshold"] <= 1:
            raise ValueError("rateRatioThreshold must be greater than 1")
        if merged["minAbsRateIncrease"] < 0:
            raise ValueError("minAbsRateIncrease must be >= 0")
        if merged["rateFloorMmMin"] <= 0:
            raise ValueError("rateFloorMmMin must be greater than 0")
        return merged

    integer_ranges = {
        "shortWindowMinutes": (2, 20),
        "incrementWindowMinutes": (5, 60),
        "minVelocitySamples": (3, 30),
        "minIncrementSamples": (6, 60),
        "persistence": (2, 12),
    }
    for name, (minimum, maximum) in integer_ranges.items():
        merged[name] = _number(merged[name], name, integer=True)
        if not minimum <= merged[name] <= maximum:
            raise ValueError(f"{name} must be in [{minimum}, {maximum}]")
    for name in (
        "minCoverage",
        "rateRatioThreshold",
        "incrementRatioThreshold",
        "velocityFloorMmMin",
        "incrementFloorMm",
        "confirmDurationMinutes",
        "maxGapMinutes",
    ):
        merged[name] = _number(merged[name], name)
    if merged["incrementWindowMinutes"] <= merged["shortWindowMinutes"]:
        raise ValueError("incrementWindowMinutes must be greater than shortWindowMinutes")
    if not 0.1 <= merged["minCoverage"] <= 1:
        raise ValueError("minCoverage must be in [0.1, 1]")
    if min(merged["rateRatioThreshold"], merged["incrementRatioThreshold"]) <= 1:
        raise ValueError("ratio thresholds must be greater than 1")
    if merged["velocityFloorMmMin"] <= 0 or merged["incrementFloorMm"] <= 0:
        raise ValueError("denominator floors must be greater than 0")
    if merged["confirmDurationMinutes"] < 0 or merged["maxGapMinutes"] <= 0:
        raise ValueError("invalid confirmation or gap duration")
    return merged


def method_metadata() -> dict[str, Any]:
    return {
        "algorithm_version": ALGORITHM_VERSION,
        "methods": [
            {
                "method_id": "baseline",
                "method_code": "sliding_window_rate_baseline",
                "method_version": "baseline-0.1.0",
                "method": "sliding_window_rate_threshold",
                "label": "滑窗速率阈值",
                "tag": "方法 A · 基线",
                "description": "当前窗口速率与历史基线速率之比及绝对增量同时达到阈值。",
                "default_params": dict(_BASELINE_DEFAULTS),
                "is_enabled": True,
            },
            {
                "method_id": "dual",
                "method_code": "velocity_increment_persistence",
                "method_version": "dual-0.1.2",
                "method": "dual_criteria_persistence",
                "label": "速率比 + 位移增量比 + 持续性",
                "tag": "方法 B · 原型",
                "description": "速率比、位移增量比与持续性确认，确认后回看候选拐点。",
                "default_params": dict(_DUAL_DEFAULTS),
                "is_enabled": True,
            },
        ],
    }


def validate_parameters(method_id: str, params: dict[str, Any]) -> dict[str, Any]:
    if method_id not in {"baseline", "dual"}:
        raise ValueError(f"unsupported method_id: {method_id}")
    return _validate_params(method_id, params)


def _minutes(later: datetime, earlier: datetime) -> float:
    return (
        later.astimezone(timezone.utc) - earlier.astimezone(timezone.utc)
    ).total_seconds() / 60


def _epoch_ms(value: datetime) -> int:
    return int(value.astimezone(timezone.utc).timestamp() * 1000)


def _pairwise_rate(items: list[Point]) -> float | None:
    if len(items) < 2:
        return None
    rates = [
        (right.displacement_mm - left.displacement_mm)
        / (_minutes(right.timestamp, left.timestamp) or 1e-12)
        for left, right in combinations(items, 2)
    ]
    return median(rates)


def _window_info(
    history: list[Point],
    end: datetime,
    width: float,
) -> dict[str, Any]:
    start = end - timedelta(minutes=width)
    items = [
        point
        for point in history
        if start <= point.timestamp.astimezone(timezone.utc) <= end.astimezone(timezone.utc)
    ]
    span = (
        _minutes(items[-1].timestamp, items[0].timestamp) if len(items) >= 2 else 0.0
    )
    return {
        "window_start": start.astimezone(timezone.utc).isoformat(),
        "window_end": end.astimezone(timezone.utc).isoformat(),
        "first_sample_at": items[0].timestamp.isoformat() if items else None,
        "last_sample_at": items[-1].timestamp.isoformat() if items else None,
        "sample_count": len(items),
        "coverage": span / width if width else 0.0,
        "value": _pairwise_rate(items),
        "reason": None if len(items) >= 2 else "too_few_samples",
        "_points": items,
    }


def _public_window(window: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in window.items() if not key.startswith("_")}


def _frontend_window(window: dict[str, Any], span_minutes: float) -> dict[str, Any]:
    start = window.get("window_start")
    end = window.get("window_end")
    complete = window.get("reason") is None
    return {
        "startMs": _epoch_ms(datetime.fromisoformat(start)) if start else None,
        "endMs": _epoch_ms(datetime.fromisoformat(end)) if end else None,
        "start": start,
        "end": end,
        "start_ms": _epoch_ms(datetime.fromisoformat(start)) if start else None,
        "end_ms": _epoch_ms(datetime.fromisoformat(end)) if end else None,
        "samples": int(window.get("sample_count", 0)),
        "sample_count": int(window.get("sample_count", 0)),
        "spanMinutes": span_minutes,
        "complete": complete,
        "coverage": window.get("coverage"),
        "value": window.get("value"),
        "reason": window.get("reason"),
    }


def _run_baseline(
    points: list[Point],
    params: dict[str, Any],
    *,
    run_id: str,
    import_id: str,
    region_id: str,
    source: str,
    as_of: datetime,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    history: list[Point] = []
    previous: datetime | None = None
    segment_start: datetime | None = None
    candidate: datetime | None = None
    confirmed: datetime | None = None
    persistence_count = 0
    frames: list[dict[str, Any]] = []
    first_pass_at: datetime | None = None

    for point in points:
        now = point.timestamp.astimezone(timezone.utc)
        gap = _minutes(now, previous) if previous is not None else None
        previous = now
        invalid = point.quality != "ok" or point.displacement_mm is None
        gap_reset = gap is not None and gap > params["maxGapMinutes"] if "maxGapMinutes" in params else False
        if invalid or gap_reset:
            history.clear()
            segment_start = candidate = confirmed = None
            persistence_count = 0
        current_window: dict[str, Any] = {}
        baseline_window: dict[str, Any] = {}
        rate = baseline_rate = ratio = delta = None
        pass_rate = False
        failures: list[str] = []
        frame_reason = "awaiting_window"
        status = "insufficient"

        if invalid:
            failures.append("invalid_sample")
            frame_reason = "invalid_sample"
        else:
            if segment_start is None:
                segment_start = now
            history.append(point)
            retained_until = now - timedelta(
                minutes=params["windowMinutes"]
                + params["baselineMinutes"]
                + params["guardMinutes"]
            )
            while history and history[0].timestamp.astimezone(timezone.utc) < retained_until:
                history.pop(0)
            current_window = _window_info(history, now, params["windowMinutes"])
            baseline_end = now - timedelta(
                minutes=params["windowMinutes"] + params["guardMinutes"]
            )
            baseline_window = _window_info(history, baseline_end, params["baselineMinutes"])
            required_history_minutes = (
                params["windowMinutes"]
                + params["baselineMinutes"]
                + params["guardMinutes"]
            )
            if _minutes(now, segment_start) < required_history_minutes:
                failures.append("segment_baseline_warmup")
            if current_window["sample_count"] < params["minWindowSamples"]:
                failures.append("current_window_too_few_samples")
            if baseline_window["sample_count"] < params["minBaselineSamples"]:
                failures.append("baseline_window_too_few_samples")
            rate = current_window["value"]
            baseline_rate = baseline_window["value"]
            if not failures and rate is not None and baseline_rate is not None:
                ratio = rate / max(baseline_rate, params["rateFloorMmMin"])
                delta = rate - baseline_rate
                if ratio < params["rateRatioThreshold"]:
                    failures.append("rate_ratio_below_threshold")
                if delta < params["minAbsRateIncrease"]:
                    failures.append("absolute_rate_increase_below_threshold")
                pass_rate = not failures
            window_evidence_failed = any(
                failure.endswith("too_few_samples")
                or failure == "segment_baseline_warmup"
                for failure in failures
            )
            if window_evidence_failed:
                if confirmed is None:
                    candidate = None
                    persistence_count = 0
                status = "insufficient"
                frame_reason = "insufficient_window_evidence"
            else:
                status = "no_change"
                if confirmed is None:
                    if failures:
                        candidate = None
                        persistence_count = 0
                        frame_reason = "criteria_not_met"
                    else:
                        if candidate is None:
                            candidate = point.timestamp
                            first_pass_at = point.timestamp
                        persistence_count += 1
                        if persistence_count >= params["persistence"]:
                            confirmed = point.timestamp
                            status = "accelerating"
                            frame_reason = "confirmed_now"
                        else:
                            frame_reason = "awaiting_persistence"
                else:
                    status = "accelerating"
                    frame_reason = "confirmed_in_segment"
            if confirmed is not None:
                status = "accelerating"

        frames.append(
            {
                "as_of": point.timestamp.isoformat(),
                "displacement_mm": (
                    point.displacement_mm if point.quality == "ok" else None
                ),
                "gap_min": gap,
                "segment_reset": (
                    "invalid_sample" if invalid else "long_gap" if gap_reset else None
                ),
                "confirmed_now": bool(confirmed == point.timestamp),
                "criteria_met": pass_rate if current_window and baseline_window else None,
                "failed_checks": failures,
                "index": len(frames),
                "timestamp": point.timestamp.isoformat(),
                "ms": _epoch_ms(point.timestamp),
                "quality": point.quality,
                "raw": point.displacement_mm,
                "processed": point.displacement_mm if point.quality == "ok" else None,
                "valid": not invalid,
                "reasons": failures,
                "status": status,
                "phase": (
                    "confirmed"
                    if confirmed == point.timestamp
                    else "candidate"
                    if candidate == point.timestamp and confirmed is not None
                    else "insufficient"
                    if status == "insufficient"
                    else "observe"
                ),
                "reason": frame_reason,
                "candidate": bool(candidate == point.timestamp and confirmed is not None),
                "firstPass": bool(first_pass_at == point.timestamp),
                "confirmed": bool(confirmed == point.timestamp),
                "evaluated": bool(current_window and baseline_window and not failures[:2]),
                "rate": rate,
                "vShort": rate,
                "vRef": baseline_rate,
                "rateRatio": ratio,
                "incrementRatio": None,
                "passRate": pass_rate,
                "passIncrement": None,
                "consecutive_hits": persistence_count,
                "hit_duration_min": (
                    _minutes(point.timestamp, candidate) if candidate else None
                ),
                "velocity_ratio": ratio,
                "increment_ratio": None,
                "velocity_denominator_mm_min": (
                    max(baseline_rate, params["rateFloorMmMin"])
                    if baseline_rate is not None
                    else None
                ),
                "increment_denominator_mm": None,
                "windows": {
                    "current": _public_window(current_window) if current_window else {},
                    "baseline": _public_window(baseline_window) if baseline_window else {},
                },
                "recentWindow": _frontend_window(current_window, params["windowMinutes"])
                if current_window
                else None,
                "referenceWindow": _frontend_window(baseline_window, params["baselineMinutes"])
                if baseline_window
                else None,
                "recentComplete": current_window.get("reason") is None if current_window else False,
                "referenceComplete": baseline_window.get("reason") is None
                if baseline_window
                else False,
                "recentSamples": current_window.get("sample_count", 0) if current_window else 0,
                "referenceSamples": baseline_window.get("sample_count", 0)
                if baseline_window
                else 0,
                "persistenceCount": persistence_count,
                "persistenceRequired": params["persistence"],
                "rateRatioThreshold": params["rateRatioThreshold"],
                "incrementRatioThreshold": None,
                "failureReason": ";".join(failures) if failures else None,
                "window": _public_window(current_window) if current_window else {},
                "baselineWindow": _public_window(baseline_window) if baseline_window else {},
                "delta": delta,
                "windowSamples": current_window.get("sample_count", 0) if current_window else 0,
                "aboveThreshold": pass_rate,
                "rateThreshold": params["rateRatioThreshold"],
                "candidate_at": candidate.isoformat() if candidate else None,
                "confirmed_at": confirmed.isoformat() if confirmed else None,
                "first_pass_at": first_pass_at.isoformat() if first_pass_at else None,
            }
        )

    # Baseline uses the same retrospective kink estimate after confirmation.
    # The real-time first-pass marker remains available as trace.firstPass.
    if confirmed is not None:
        confirmed_index = next(
            (
                index
                for index, frame in enumerate(frames)
                if frame.get("confirmed_now")
            ),
            None,
        )
        if confirmed_index is not None:
            segment_start_index = 0
            for index in range(confirmed_index, -1, -1):
                if frames[index].get("segment_reset"):
                    segment_start_index = index
                    break
            estimated = _estimate_candidate(
                points,
                segment_start_index,
                confirmed_index,
            )
            if estimated is not None:
                candidate = estimated
                for frame in frames:
                    frame["candidate"] = (
                        datetime.fromisoformat(frame["timestamp"]).astimezone(timezone.utc)
                        == estimated.astimezone(timezone.utc)
                    )
                    frame["candidate_at"] = estimated.isoformat()

    last = frames[-1] if frames else None
    if last is None:
        final_status, reason = "insufficient", "no_observations"
        candidate = confirmed = None
    else:
        last_time = datetime.fromisoformat(last["timestamp"])
        if _minutes(as_of, last_time) > 5:
            final_status, reason = "insufficient", "stale_observation"
            candidate = confirmed = None
        else:
            final_status = last["status"]
            reason = last["reason"]
    result = _result_payload(
        run_id=run_id,
        import_id=import_id,
        region_id=region_id,
        source=source,
        as_of=as_of,
        status=final_status,
        candidate_at=candidate,
        confirmed_at=confirmed,
        reason=reason,
        method="sliding_window_rate_threshold",
        parameters={**params, "first_pass_at": None},
    )
    return result, frames


def _solve_linear(matrix: list[list[float]], vector: list[float]) -> list[float] | None:
    size = len(vector)
    augmented = [row[:] + [vector[index]] for index, row in enumerate(matrix)]
    for column in range(size):
        pivot = max(range(column, size), key=lambda row: abs(augmented[row][column]))
        if abs(augmented[pivot][column]) < 1e-12:
            return None
        augmented[column], augmented[pivot] = augmented[pivot], augmented[column]
        divisor = augmented[column][column]
        augmented[column] = [value / divisor for value in augmented[column]]
        for row in range(size):
            if row == column:
                continue
            factor = augmented[row][column]
            if factor:
                augmented[row] = [
                    augmented[row][index] - factor * augmented[column][index]
                    for index in range(size + 1)
                ]
    return [augmented[index][-1] for index in range(size)]


def _least_squares(rows: list[list[float]], values: list[float]) -> tuple[float, list[float]] | None:
    size = len(rows[0])
    gram = [[0.0] * size for _ in range(size)]
    rhs = [0.0] * size
    for row, value in zip(rows, values, strict=True):
        for left in range(size):
            rhs[left] += row[left] * value
            for right in range(size):
                gram[left][right] += row[left] * row[right]
    coefficients = _solve_linear(gram, rhs)
    if coefficients is None:
        return None
    sse = 0.0
    for row, value in zip(rows, values, strict=True):
        prediction = sum(coefficient * item for coefficient, item in zip(coefficients, row, strict=True))
        sse += (value - prediction) ** 2
    return sse, coefficients


def _bic(sse: float, sample_count: int, parameter_count: int) -> float:
    return sample_count * math.log(max(sse / sample_count, 1e-15)) + parameter_count * math.log(
        sample_count
    )


def _estimate_candidate(
    points: list[Point],
    segment_start: int,
    confirmation_index: int,
) -> datetime | None:
    usable = [
        point
        for point in points[segment_start : confirmation_index + 1]
        if point.quality == "ok" and point.displacement_mm is not None
    ]
    if len(usable) < 8:
        return None
    origin = usable[0].timestamp
    times = [_minutes(point.timestamp, origin) for point in usable]
    values = [float(point.displacement_mm) for point in usable]
    count = len(usable)

    linear = _least_squares([[1.0, value] for value in times], values)
    quadratic = _least_squares(
        [[1.0, value, value * value] for value in times],
        values,
    )
    candidates: list[tuple[float, int]] = []
    if linear:
        candidates.append((_bic(linear[0], count, 3), -1))
    if quadratic:
        candidates.append((_bic(quadratic[0], count, 4), -2))
    if linear:
        candidates.append((_bic(linear[0], count, 3) + 2.0, -3))
    for split in range(3, count - 2):
        split_time = times[split]
        kink_rows = [
            [1.0, value, max(0.0, value - split_time)]
            for value in times
        ]
        quadratic_kink_rows = [
            [1.0, value, max(0.0, value - split_time) ** 2]
            for value in times
        ]
        for rows, parameter_count in ((kink_rows, 4), (quadratic_kink_rows, 4)):
            fit = _least_squares(rows, values)
            if fit is not None:
                candidates.append((_bic(fit[0], count, parameter_count), split))
    if not candidates:
        return None
    score, split = min(candidates)
    if split < 0:
        return usable[-1].timestamp
    return usable[split].timestamp


def _run_dual(
    points: list[Point],
    params: dict[str, Any],
    *,
    run_id: str,
    import_id: str,
    region_id: str,
    source: str,
    as_of: datetime,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    config = Config(
        velocity_window_min=params["shortWindowMinutes"],
        increment_window_min=params["incrementWindowMinutes"],
        velocity_min_samples=params["minVelocitySamples"],
        increment_min_samples=params["minIncrementSamples"],
        min_coverage=params["minCoverage"],
        velocity_ratio_min=params["rateRatioThreshold"],
        increment_ratio_min=params["incrementRatioThreshold"],
        velocity_floor_mm_min=params["velocityFloorMmMin"],
        increment_floor_mm=params["incrementFloorMm"],
        confirm_points=params["persistence"],
        confirm_duration_min=params["confirmDurationMinutes"],
        max_gap_min=params["maxGapMinutes"],
    )
    dual_points = [
        DualPoint(
            timestamp=point.timestamp,
            displacement_mm=point.displacement_mm if point.quality == "ok" else None,
            quality=point.quality,
        )
        for point in points
    ]
    result, old_frames = run_dual_region(
        dual_points,
        region_id=region_id,
        source=source,
        run_id=run_id,
        config=config,
        as_of=as_of,
    )
    first_pass_index = next(
        (index for index, frame in enumerate(old_frames) if frame.get("criteria_met") is True),
        None,
    )
    confirmed_index = next(
        (index for index, frame in enumerate(old_frames) if frame.get("confirmed_now") is True),
        None,
    )
    segment_start = 0
    if confirmed_index is not None:
        for index in range(confirmed_index, -1, -1):
            if old_frames[index].get("segment_reset"):
                segment_start = index
                break
    candidate_at = None
    candidate_index = None
    if confirmed_index is not None:
        candidate_at = _estimate_candidate(points, segment_start, confirmed_index)
        if candidate_at is not None:
            candidate_index = next(
                (
                    index
                    for index, point in enumerate(points)
                    if point.timestamp.astimezone(timezone.utc)
                    == candidate_at.astimezone(timezone.utc)
                ),
                None,
            )
    first_pass_at = (
        points[first_pass_index].timestamp
        if first_pass_index is not None and first_pass_index < len(points)
        else None
    )
    frames: list[dict[str, Any]] = []
    for index, old in enumerate(old_frames):
        windows = old.get("windows") or {}
        recent = windows.get("velocity_recent") or {}
        reference = windows.get("velocity_prior") or {}
        failure_reason = old.get("reason")
        if old.get("failed_checks"):
            failure_reason = ";".join(old["failed_checks"])
        phase = (
            "confirmed"
            if index == confirmed_index
            else "first_pass"
            if index == first_pass_index
            else "insufficient"
            if old["status"] == "insufficient"
            else "observe"
        )
        frames.append(
            {
                **old,
                "index": index,
                "timestamp": old["as_of"],
                "ms": _epoch_ms(datetime.fromisoformat(old["as_of"])),
                "raw": old.get("displacement_mm"),
                "processed": old.get("displacement_mm"),
                "valid": old.get("displacement_mm") is not None,
                "reasons": old.get("failed_checks") or [],
                "phase": phase,
                "candidate": bool(
                    candidate_index is not None
                    and index == candidate_index
                    and confirmed_index is not None
                ),
                "firstPass": index == first_pass_index,
                "confirmed": index == confirmed_index,
                "evaluated": old.get("criteria_met") is not None,
                "rate": recent.get("value"),
                "vShort": recent.get("value"),
                "vRef": reference.get("value"),
                "recentAvgRate": (windows.get("increment_recent") or {}).get("value"),
                "referenceAvgRate": (windows.get("increment_prior") or {}).get("value"),
                "rateRatio": old.get("velocity_ratio"),
                "incrementRatio": old.get("increment_ratio"),
                "passRate": (
                    old.get("velocity_ratio") is not None
                    and old["velocity_ratio"] >= params["rateRatioThreshold"]
                ),
                "passIncrement": (
                    old.get("increment_ratio") is not None
                    and old["increment_ratio"] >= params["incrementRatioThreshold"]
                ),
                "recentWindow": _frontend_window(recent, params["shortWindowMinutes"]),
                "referenceWindow": _frontend_window(reference, params["shortWindowMinutes"]),
                "recentComplete": recent.get("reason") is None if recent else False,
                "referenceComplete": reference.get("reason") is None if reference else False,
                "recentSamples": recent.get("sample_count", 0),
                "referenceSamples": reference.get("sample_count", 0),
                "minShortSamples": params["minVelocitySamples"],
                "minReferenceSamples": params["minIncrementSamples"],
                "persistenceCount": old.get("consecutive_hits", 0),
                "persistenceRequired": params["persistence"],
                "rateRatioThreshold": params["rateRatioThreshold"],
                "incrementRatioThreshold": params["incrementRatioThreshold"],
                "epsilon": params["velocityFloorMmMin"],
                "failureReason": failure_reason,
                "candidate_at": (
                    candidate_at.isoformat()
                    if candidate_at and confirmed_index is not None and index >= confirmed_index
                    else None
                ),
                "first_pass_at": first_pass_at.isoformat() if first_pass_at else None,
            }
        )
    if candidate_at is not None:
        result["candidate_at"] = candidate_at.isoformat()
    else:
        result["candidate_at"] = None
    result["parameters"] = {
        **params,
        "algorithm_version": ALGORITHM_VERSION,
        "first_pass_at": first_pass_at.isoformat() if first_pass_at else None,
    }
    result["method"] = "dual_criteria_persistence"
    return result, frames


def _result_payload(
    *,
    run_id: str,
    import_id: str,
    region_id: str,
    source: str,
    as_of: datetime,
    status: str,
    candidate_at: datetime | None,
    confirmed_at: datetime | None,
    reason: str,
    method: str,
    parameters: dict[str, Any],
) -> dict[str, Any]:
    return {
        "schema_version": "predict.v1",
        "run_id": run_id,
        "region_id": region_id,
        "source": source,
        "as_of": as_of.isoformat(),
        "status": status,
        "candidate_at": candidate_at.isoformat() if candidate_at else None,
        "confirmed_at": confirmed_at.isoformat() if confirmed_at else None,
        "failure_at": None,
        "interval": None,
        "reason": reason,
        "method": method,
        "parameters": parameters,
    }


def run_algorithm(
    points: Iterable[Point],
    *,
    method_id: str,
    params: dict[str, Any],
    run_id: str,
    import_id: str,
    region_id: str,
    source: str,
    as_of: datetime | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if method_id not in {"baseline", "dual"}:
        raise ValueError(f"unsupported method_id: {method_id}")
    validated = _validate_params(method_id, params)
    ordered = sorted(list(points), key=lambda point: point.timestamp.astimezone(timezone.utc))
    for point in ordered:
        if point.timestamp.utcoffset() is None:
            raise ValueError("point timestamp must include a time zone")
    cutoff = as_of or (ordered[-1].timestamp if ordered else None)
    if cutoff is None:
        raise ValueError("an empty series requires an explicit as_of")
    if cutoff.utcoffset() is None:
        raise ValueError("as_of must include a time zone")
    filtered = [
        point
        for point in ordered
        if _minutes(cutoff, point.timestamp) >= 0
    ]
    if method_id == "baseline":
        return _run_baseline(
            filtered,
            validated,
            run_id=run_id,
            import_id=import_id,
            region_id=region_id,
            source=source,
            as_of=cutoff,
        )
    return _run_dual(
        filtered,
        validated,
        run_id=run_id,
        import_id=import_id,
        region_id=region_id,
        source=source,
        as_of=cutoff,
    )
