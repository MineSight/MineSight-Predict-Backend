"""Causal acceleration detection for a single cleaned MineSight series."""

from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from itertools import combinations, takewhile
from math import isfinite, log
from statistics import median
from typing import Iterable, Iterator


METHOD = "velocity_ratio_displacement_increment_ratio_persistence_v0.1.0"


@dataclass(frozen=True)
class Config:
    velocity_window_min: float = 5.0
    increment_window_min: float = 10.0
    velocity_min_samples: int = 4
    increment_min_samples: int = 6
    min_coverage: float = 0.7
    velocity_ratio_min: float = 1.4
    increment_ratio_min: float = 1.35
    velocity_floor_mm_min: float = 0.02
    increment_floor_mm: float = 0.20
    confirm_points: int = 3
    confirm_duration_min: float = 2.0
    max_gap_min: float = 3.0

    def __post_init__(self):
        for name, value in asdict(self).items():
            if type(value) not in (float, int) or not isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be a finite positive number")
        for name, minimum in (
            ("velocity_min_samples", 3),
            ("increment_min_samples", 6),
            ("confirm_points", 2),
        ):
            value = getattr(self, name)
            if type(value) is not int or value < minimum:
                raise ValueError(f"{name} must be an integer >= {minimum}")
        if self.velocity_window_min >= self.increment_window_min:
            raise ValueError("velocity_window_min must be smaller than increment_window_min")
        if self.min_coverage > 1:
            raise ValueError("min_coverage must be <= 1")
        if min(self.velocity_ratio_min, self.increment_ratio_min) <= 1:
            raise ValueError("both ratio thresholds must be > 1")


@dataclass(frozen=True)
class Point:
    timestamp: datetime
    displacement_mm: float | None
    quality: str = "ok"

    def __post_init__(self):
        if self.timestamp.utcoffset() is None:
            raise ValueError("timestamp must include a time zone")
        if self.displacement_mm is not None and not isfinite(self.displacement_mm):
            raise ValueError("displacement_mm must be finite or None")


def minutes(later: datetime, earlier: datetime) -> float:
    return (later.astimezone(timezone.utc) - earlier.astimezone(timezone.utc)).total_seconds() / 60


def _adaptive_min_samples(points, width, configured):
    """Lower sample-count gates only for regular sparse sampling.

    A five-minute window with five-minute sampling can contain two valid
    endpoints, and a ten-minute window can contain three. Requiring the
    dense-sampling defaults in those windows makes the algorithm report
    insufficient even when the full time span is covered. Keep the configured
    gate for dense data and use the smallest defensible endpoint count for
    sparse, regular data.
    """
    if len(points) < 2:
        return configured
    intervals = [
        (points[index].timestamp - points[index - 1].timestamp).total_seconds() / 60
        for index in range(1, len(points))
    ]
    typical_interval = median(intervals)
    if typical_interval >= width / 2:
        return min(configured, 2)
    if typical_interval >= width / 4:
        return min(configured, 3)
    return configured


def _window(history, end, width, min_samples, min_coverage, statistic):
    start = end - timedelta(minutes=width)
    points = [p for utc, p in history if start <= utc <= end]
    times = [minutes(p.timestamp, start) for p in points]
    span = times[-1] - times[0] if times else 0.0
    info = {
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "first_sample_at": points[0].timestamp.isoformat() if points else None,
        "last_sample_at": points[-1].timestamp.isoformat() if points else None,
        "sample_count": len(points),
        "coverage": span / width,
        "value": None,
    }
    effective_min_samples = _adaptive_min_samples(points, width, min_samples)
    if statistic != "velocity":
        effective_min_samples = max(effective_min_samples, 3)
    info["configured_min_samples"] = min_samples
    info["effective_min_samples"] = effective_min_samples
    if len(points) < effective_min_samples:
        info["reason"] = "too_few_samples"
    elif span < width * min_coverage:
        info["reason"] = "low_time_coverage"
    else:
        values = [p.displacement_mm for p in points]
        if statistic == "velocity":
            estimate = median(
                (values[j] - values[i]) / (times[j] - times[i])
                for i, j in combinations(range(len(points)), 2)
            )
        else:
            if len(points) < 4:
                elapsed = times[-1] - times[0]
                estimate = (values[-1] - values[0]) * width / elapsed
            else:
                elapsed = median(times[-3:]) - median(times[:3])
                estimate = (median(values[-3:]) - median(values[:3])) * width / elapsed
        info["value"] = estimate
        info["reason"] = None
    return info


def _ols_sse(features, targets):
    """Small fixed-size least-squares solver for candidate onset fitting."""
    size = len(features[0])
    matrix = [[sum(row[i] * row[j] for row in features) for j in range(size)] for i in range(size)]
    vector = [sum(row[i] * value for row, value in zip(features, targets)) for i in range(size)]
    for pivot in range(size):
        best = max(range(pivot, size), key=lambda row: abs(matrix[row][pivot]))
        if abs(matrix[best][pivot]) < 1e-12:
            return None
        matrix[pivot], matrix[best] = matrix[best], matrix[pivot]
        vector[pivot], vector[best] = vector[best], vector[pivot]
        scale = matrix[pivot][pivot]
        matrix[pivot] = [value / scale for value in matrix[pivot]]
        vector[pivot] /= scale
        for row in range(size):
            if row == pivot:
                continue
            scale = matrix[row][pivot]
            matrix[row] = [a - scale * b for a, b in zip(matrix[row], matrix[pivot])]
            vector[row] -= scale * vector[pivot]
    residuals = []
    for row, target in zip(features, targets):
        residuals.append(target - sum(a * b for a, b in zip(row, vector)))
    return sum(value * value for value in residuals)


def _estimate_candidate(points, confirmed_at, fallback):
    """Estimate a change point using only the segment through confirmed_at."""
    usable = [p for p in points if p.timestamp <= confirmed_at and p.quality == "ok" and p.displacement_mm is not None]
    minimum_side = 4
    if len(usable) < minimum_side * 2:
        return fallback, "fallback_too_few_points"
    origin = usable[0].timestamp
    times = [minutes(p.timestamp, origin) for p in usable]
    values = [p.displacement_mm for p in usable]
    best = None
    for k in range(minimum_side - 1, len(usable) - minimum_side):
        pivot = times[k]
        for model, features in (
            ("hinge_linear_bic", [[1.0, time - pivot, max(0.0, time - pivot)] for time in times]),
            ("hinge_quadratic_bic", [[1.0, time - pivot, max(0.0, time - pivot) ** 2] for time in times]),
        ):
            sse = _ols_sse(features, values)
            if sse is None:
                continue
            bic = len(values) * log(max(sse, 1e-20) / len(values)) + 3 * log(len(values))
            if best is None or (bic, k, model) < (best[0], best[2], best[3]):
                best = (bic, usable[k].timestamp, k, model)
    if best is None:
        return fallback, "fallback_fit_failed"
    return best[1], best[3]


def replay(points: Iterable[Point], config: Config = Config()) -> Iterator[dict]:
    """Yield a snapshot for each point in a strictly time-ordered single region."""
    history = deque()
    previous = segment_start = candidate = confirmed = first_pass = None
    segment_points = []
    segment_gaps = []
    candidate_model = None
    streak = 0
    for point in points:
        now = point.timestamp.astimezone(timezone.utc)
        gap = minutes(now, previous) if previous is not None else None
        if gap is not None and gap <= 0:
            raise ValueError(f"timestamps must be strictly increasing: {point.timestamp.isoformat()}")
        previous = now
        invalid = point.quality != "ok" or point.displacement_mm is None
        typical_gap = median(segment_gaps[-5:]) if segment_gaps else None
        gap_reset = False
        if gap is not None and gap > config.max_gap_min:
            if typical_gap is None:
                gap_reset = gap > config.increment_window_min
            else:
                gap_reset = gap > max(config.max_gap_min, typical_gap * 1.5)
        if invalid or gap_reset:
            history.clear()
            segment_start = candidate = confirmed = first_pass = None
            segment_points = []
            segment_gaps = []
            candidate_model = None
            streak = 0

        frame = {
            "as_of": point.timestamp.isoformat(),
            "displacement_mm": point.displacement_mm,
            "quality": point.quality,
            "gap_min": gap,
            "segment_reset": "invalid_sample" if invalid else "long_gap" if gap_reset else None,
            "status": "insufficient",
            "candidate_at": None,
            "first_pass_at": None,
            "first_pass_now": False,
            "candidate_model": None,
            "confirmed_at": None,
            "confirmed_now": False,
            "criteria_met": None,
            "consecutive_hits": 0,
            "hit_duration_min": None,
            "velocity_ratio": None,
            "increment_ratio": None,
            "velocity_denominator_mm_min": None,
            "increment_denominator_mm": None,
            "windows": {},
            "failed_checks": [],
        }
        if invalid:
            frame["reason"] = "invalid_sample"
            yield frame
            continue

        if segment_start is None:
            segment_start = now
        if gap is not None:
            segment_gaps.append(gap)
        history.append((now, point))
        segment_points.append(point)
        cutoff = now - timedelta(minutes=2 * config.increment_window_min)
        while history[0][0] < cutoff:
            history.popleft()

        windows = frame["windows"]
        for name, width, count in (
            ("velocity", config.velocity_window_min, config.velocity_min_samples),
            ("increment", config.increment_window_min, config.increment_min_samples),
        ):
            windows[f"{name}_recent"] = _window(
                history, now, width, count, config.min_coverage, name
            )
            windows[f"{name}_prior"] = _window(
                history, now - timedelta(minutes=width), width, count, config.min_coverage, name
            )

        failures = frame["failed_checks"]
        if segment_start > cutoff:
            failures.append("segment_warmup")
        failures.extend(
            f"{name}:{item['reason']}" for name, item in windows.items() if item["reason"]
        )
        if failures:
            frame["reason"] = "insufficient_window_evidence"
            if confirmed is None:
                candidate = None
                streak = 0
            # A prior confirmation remains visible for this segment.
        else:
            recent_velocity = windows["velocity_recent"]["value"]
            prior_velocity = windows["velocity_prior"]["value"]
            recent_increment = windows["increment_recent"]["value"]
            prior_increment = windows["increment_prior"]["value"]
            velocity_denominator = max(prior_velocity, config.velocity_floor_mm_min)
            increment_denominator = max(prior_increment, config.increment_floor_mm)
            velocity_ratio = recent_velocity / velocity_denominator
            increment_ratio = recent_increment / increment_denominator
            frame["velocity_ratio"] = velocity_ratio
            frame["increment_ratio"] = increment_ratio
            frame["velocity_denominator_mm_min"] = velocity_denominator
            frame["increment_denominator_mm"] = increment_denominator
            if velocity_ratio < config.velocity_ratio_min:
                failures.append("velocity_ratio_below_threshold")
            if increment_ratio < config.increment_ratio_min:
                failures.append("increment_ratio_below_threshold")
            frame["criteria_met"] = not failures

            if confirmed is None and not failures:
                if candidate is None:
                    candidate = point.timestamp
                    if first_pass is None:
                        first_pass = point.timestamp
                        frame["first_pass_now"] = True
                streak += 1
                duration = minutes(now, candidate)
                required_points = config.confirm_points
                if typical_gap is not None and typical_gap >= config.velocity_window_min:
                    required_points = max(2, config.confirm_points - 1)
                if streak >= required_points and duration >= config.confirm_duration_min:
                    confirmed = point.timestamp
                    candidate, candidate_model = _estimate_candidate(segment_points, confirmed, candidate)
                    frame["confirmed_now"] = True
            elif confirmed is None:
                candidate = None
                streak = 0

            frame["status"] = "no_change"
            frame["reason"] = "criteria_not_met" if failures else "awaiting_persistence"

        if confirmed is not None:
            frame["status"] = "accelerating"
            frame["reason"] = "confirmed_now" if frame["confirmed_now"] else "confirmed_in_segment"
        frame["consecutive_hits"] = streak
        if candidate is not None:
            frame["candidate_at"] = candidate.isoformat()
            frame["hit_duration_min"] = minutes(confirmed or now, candidate)
            frame["candidate_model"] = candidate_model
        if first_pass is not None:
            frame["first_pass_at"] = first_pass.isoformat()
        if confirmed is not None:
            frame["confirmed_at"] = confirmed.isoformat()
        yield frame


def run_region(
    points: Iterable[Point],
    *,
    region_id: str,
    source: str,
    run_id: str,
    config: Config = Config(),
    as_of: datetime | None = None,
) -> tuple[dict, list[dict]]:
    """Return the predict.v1 summary and the trace up to the requested cutoff."""
    if as_of is not None:
        if as_of.utcoffset() is None:
            raise ValueError("as_of must include a time zone")
        points = takewhile(lambda p: minutes(as_of, p.timestamp) >= 0, points)
    frames = list(replay(points, config))
    last = frames[-1] if frames else None
    if last is None and as_of is None:
        raise ValueError("an empty series requires an explicit as_of")
    latest_time = datetime.fromisoformat(last["as_of"]) if last else None
    cutoff = as_of or latest_time
    if last is None:
        status, reason, candidate, confirmed, first_pass = "insufficient", "no_observations", None, None, None
    elif minutes(cutoff, latest_time) > config.max_gap_min:
        status, reason, candidate, confirmed, first_pass = "insufficient", "stale_observation", None, None, None
    else:
        status, reason = last["status"], last["reason"]
        candidate, confirmed = last["candidate_at"], last["confirmed_at"]
        first_pass = last.get("first_pass_at")

    result = {
        "schema_version": "predict.v1",
        "run_id": run_id,
        "region_id": region_id,
        "source": source,
        "as_of": cutoff.isoformat(),
        "status": status,
        "candidate_at": candidate,
        "confirmed_at": confirmed,
        "failure_at": None,
        "interval": None,
        "reason": reason,
        "method": METHOD,
        "parameters": {
            **asdict(config),
            "first_pass_at": first_pass,
            "candidate_at_policy": "first_passing_dual_criteria_in_current_segment",
            "first_pass_at_policy": "first_time_both_criteria_passed",
        },
    }
    return result, frames
