"""Causal acceleration detection for a single cleaned MineSight series."""

from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from itertools import combinations, takewhile
from math import isfinite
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
    if len(points) < min_samples:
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
            elapsed = median(times[-3:]) - median(times[:3])
            estimate = (median(values[-3:]) - median(values[:3])) * width / elapsed
        info["value"] = estimate
        info["reason"] = None
    return info


def replay(points: Iterable[Point], config: Config = Config()) -> Iterator[dict]:
    """Yield a snapshot for each point in a strictly time-ordered single region."""
    history = deque()
    previous = segment_start = candidate = confirmed = None
    streak = 0
    for point in points:
        now = point.timestamp.astimezone(timezone.utc)
        gap = minutes(now, previous) if previous is not None else None
        if gap is not None and gap <= 0:
            raise ValueError(f"timestamps must be strictly increasing: {point.timestamp.isoformat()}")
        previous = now
        invalid = point.quality != "ok" or point.displacement_mm is None
        gap_reset = gap is not None and gap > config.max_gap_min
        if invalid or gap_reset:
            history.clear()
            segment_start = candidate = confirmed = None
            streak = 0

        frame = {
            "as_of": point.timestamp.isoformat(),
            "displacement_mm": point.displacement_mm,
            "quality": point.quality,
            "gap_min": gap,
            "segment_reset": "invalid_sample" if invalid else "long_gap" if gap_reset else None,
            "status": "insufficient",
            "candidate_at": None,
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
        history.append((now, point))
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
                streak += 1
                duration = minutes(now, candidate)
                if streak >= config.confirm_points and duration >= config.confirm_duration_min:
                    confirmed = point.timestamp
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
        status, reason, candidate, confirmed = "insufficient", "no_observations", None, None
    elif minutes(cutoff, latest_time) > config.max_gap_min:
        status, reason, candidate, confirmed = "insufficient", "stale_observation", None, None
    else:
        status, reason = last["status"], last["reason"]
        candidate, confirmed = last["candidate_at"], last["confirmed_at"]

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
        "parameters": asdict(config),
    }
    return result, frames
