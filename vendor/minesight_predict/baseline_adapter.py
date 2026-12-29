"""Adapter from normalized Point objects to the formal baseline detector."""

from datetime import datetime, timezone

try:
    from .baseline_core.config import DetectorConfig, derive_window
    from .baseline_core.detect import PRIMARY_METHOD, detect_region
    from .baseline_core.models import RegionSeries, RowRecord, Segment
except ImportError:
    from baseline_core.config import DetectorConfig, derive_window
    from baseline_core.detect import PRIMARY_METHOD, detect_region
    from baseline_core.models import RegionSeries, RowRecord, Segment


def _region(points, region_id: str, config: dict) -> RegionSeries:
    ordered = sorted(points, key=lambda p: p.timestamp)
    valid = [p for p in ordered if p.quality == "ok" and p.displacement_mm is not None]
    if not valid:
        raise ValueError("baseline requires at least one valid observation")
    interval = 1.0
    if len(valid) > 1:
        interval = (valid[1].timestamp - valid[0].timestamp).total_seconds() / 60
    detector_config = DetectorConfig(**config)
    derived = derive_window(detector_config, interval)
    rows = []
    for index, point in enumerate(ordered, start=1):
        rows.append(RowRecord(
            row_number=index,
            region_id=region_id,
            timestamp_raw=point.timestamp.isoformat(),
            timestamp=point.timestamp,
            timestamp_iso=point.timestamp.isoformat(timespec="seconds"),
            timestamp_utc=point.timestamp.astimezone(timezone.utc).isoformat(timespec="seconds"),
            displacement_raw="" if point.displacement_mm is None else str(point.displacement_mm),
            displacement=point.displacement_mm,
            quality_raw=point.quality,
            quality=point.quality,
            source="simulation",
            is_valid=point.quality == "ok" and point.displacement_mm is not None,
            exclude_reason="" if point.quality == "ok" and point.displacement_mm is not None else "quality_missing",
        ))
    valid_rows = [row for row in rows if row.is_valid]
    groups = [[]]
    for row in valid_rows:
        if groups[-1] and (row.timestamp - groups[-1][-1].timestamp).total_seconds() / 60 >= derived.gap_break_minutes:
            groups.append([])
        groups[-1].append(row)
    segments = []
    for segment_index, group in enumerate(groups, start=1):
        segment = Segment(segment_id=f"{region_id}-{segment_index}", rows=group, start=group[0].timestamp, end=group[-1].timestamp)
        for index, row in enumerate(group):
            row.segment_id = segment.segment_id
            row.is_segment_start = index == 0
        segments.append(segment)
    return RegionSeries(
        region_id=region_id,
        rows=rows,
        segments=segments,
        nominal_interval_minutes=interval,
        derived_window=derived,
        stats={"raw_rows": len(rows), "long_gaps": []},
    )


def run_baseline(points, *, region_id: str, run_id: str, config: dict):
    region = _region(points, region_id, config)
    detector_config = DetectorConfig(**config)
    detection = detect_region(region, detector_config, PRIMARY_METHOD)
    result = detection.to_result(run_id)
    trace = []
    for item in detection.evidence:
        payload = item.to_dict()
        timestamp = datetime.fromisoformat(item.timestamp_iso)
        source_row = next((row for row in detection.region.rows if row.row_number == item.row_number), None)
        trace.append({
            "as_of": item.timestamp_iso,
            "index": item.local_index,
            "timestamp": item.timestamp_iso,
            "ms": int(timestamp.timestamp() * 1000),
            "quality": "ok",
            "raw": source_row.displacement if source_row else None,
            "processed": source_row.displacement if source_row else None,
            "valid": True,
            "reasons": [item.failure_reason] if item.failure_reason else [],
            "status": "accelerating" if item.confirmed_here or item.consecutive_pass >= config["persistence_windows"] else "no_change",
            "phase": "confirmed" if item.confirmed_here else "monitoring",
            "reason": item.failure_reason,
            "candidate": detection.candidate_at is not None and detection.candidate_at.isoformat(timespec="seconds") == item.timestamp_iso,
            "firstPass": False,
            "confirmed": item.confirmed_here,
            "confirmed_now": item.confirmed_here,
            "rate": item.current_rate_mm_per_min,
            "evaluated": True,
            "vShort": item.current_rate_mm_per_min,
            "vRef": item.baseline_rate_mm_per_min,
            "rateRatio": item.rate_ratio,
            "incrementRatio": None,
            "passRate": item.rate_ratio_pass,
            "passIncrement": None,
            "recentWindow": {"start": item.window_first_timestamp, "end": item.window_last_timestamp},
            "referenceWindow": {"start": item.baseline_first_timestamp, "end": item.baseline_last_timestamp},
            "recentComplete": True,
            "referenceComplete": True,
            "recentSamples": None,
            "referenceSamples": None,
            "persistenceCount": item.consecutive_pass,
            "persistenceRequired": config["persistence_windows"],
            "rateRatioThreshold": config["rate_ratio_threshold"],
            "incrementRatioThreshold": None,
            "epsilon": config["rate_floor_mm_per_min"],
            "failureReason": item.failure_reason,
        })
    if len(trace) < len(points):
        by_index = {frame["index"]: frame for frame in trace}
        complete = []
        for index, point in enumerate(sorted(points, key=lambda item: item.timestamp)):
            frame = by_index.get(index)
            if frame is None:
                frame = {
                    "index": index,
                    "timestamp": point.timestamp.isoformat(),
                    "as_of": point.timestamp.isoformat(),
                    "ms": int(point.timestamp.timestamp() * 1000),
                    "quality": point.quality,
                    "raw": point.displacement_mm,
                    "processed": point.displacement_mm,
                    "valid": point.quality == "ok" and point.displacement_mm is not None,
                    "reasons": ["insufficient_window_evidence"],
                    "status": "insufficient",
                    "phase": "insufficient",
                    "reason": "insufficient_window_evidence",
                    "candidate": False,
                    "firstPass": False,
                    "confirmed": False,
                    "confirmed_now": False,
                    "evaluated": False,
                    "rate": None,
                    "vShort": None,
                    "vRef": None,
                    "rateRatio": None,
                    "incrementRatio": None,
                    "passRate": False,
                    "passIncrement": None,
                    "recentWindow": None,
                    "referenceWindow": None,
                    "recentComplete": False,
                    "referenceComplete": False,
                    "recentSamples": 0,
                    "referenceSamples": 0,
                    "persistenceCount": 0,
                    "persistenceRequired": config["persistence_windows"],
                    "rateRatioThreshold": config["rate_ratio_threshold"],
                    "incrementRatioThreshold": None,
                    "epsilon": config["rate_floor_mm_per_min"],
                    "failureReason": "insufficient_window_evidence",
                }
            complete.append(frame)
        trace = complete
    return result, trace
