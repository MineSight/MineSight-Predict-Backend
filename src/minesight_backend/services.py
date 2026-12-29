from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import math
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from .algorithm_adapters import frontend_compat
from .algorithm_adapters.registry import (
    METHODS,
    get_method_spec,
    get_method_spec_by_frontend_id,
)
from .errors import AppError
from .models import (
    AnalysisRun,
    Artifact,
    AuditEvent,
    Dataset,
    DatasetBatch,
    ImportBatch,
    Observation,
    RegionResult,
    TraceFrame,
    utcnow,
)
from .schemas import RunCreate
from .settings import Settings

REQUIRED_COLUMNS = {"region_id", "timestamp", "displacement_mm", "quality", "source"}
UTC = timezone.utc
logger = logging.getLogger(__name__)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex}"


def as_utc(value: datetime) -> datetime:
    if value.utcoffset() is None:
        raise ValueError("timestamp must include a time zone")
    return value.astimezone(UTC)


def from_db_datetime(value: datetime) -> datetime:
    if value.utcoffset() is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def parse_iso(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid ISO timestamp: {value}") from exc
    return as_utc(parsed)


def serialize_dataset(dataset: Dataset, *, detail: bool = False) -> dict[str, Any]:
    result: dict[str, Any] = {
        "dataset_id": dataset.dataset_id,
        "name": dataset.name,
        "version_label": dataset.version_label,
        "status": dataset.status,
        "source_file_name": dataset.source_file_name,
        "source_sha256": dataset.source_sha256,
        "row_count": dataset.row_count,
        "valid_count": dataset.valid_count,
        "invalid_count": dataset.invalid_count,
        "warning_count": dataset.warning_count,
        "created_at": from_db_datetime(dataset.created_at),
        "frozen_at": from_db_datetime(dataset.frozen_at) if dataset.frozen_at else None,
    }
    if detail:
        result["quality_summary"] = dataset.quality_summary
    return result


def serialize_run(run: AnalysisRun, session: Session) -> dict[str, Any]:
    results = list(
        session.scalars(
            select(RegionResult)
            .where(RegionResult.run_id == run.run_id)
            .order_by(RegionResult.region_id)
        )
    )
    method_spec = METHODS.get(run.method_code)
    scoped_result = results[0] if len(results) == 1 else None
    if run.scope_region_id:
        scoped_result = next(
            (row for row in results if row.region_id == run.scope_region_id),
            scoped_result,
        )
    candidate_index = None
    confirmed_index = None
    if run.scope_region_id:
        target_candidate = (
            from_db_datetime(parse_iso(scoped_result.payload["candidate_at"]))
            if scoped_result and scoped_result.payload.get("candidate_at")
            else None
        )
        target_confirmed = (
            from_db_datetime(parse_iso(scoped_result.payload["confirmed_at"]))
            if scoped_result and scoped_result.payload.get("confirmed_at")
            else None
        )
        for frame in session.scalars(
            select(TraceFrame)
            .where(
                TraceFrame.run_id == run.run_id,
                TraceFrame.region_id == run.scope_region_id,
            )
            .order_by(TraceFrame.frame_index)
        ):
            frame_time = from_db_datetime(frame.as_of)
            if target_candidate == frame_time and candidate_index is None:
                candidate_index = frame.frame_index - 1
            if target_confirmed == frame_time and confirmed_index is None:
                confirmed_index = frame.frame_index - 1
    frontend_parameters = frontend_compat.canonical_to_frontend_parameters(run.parameters)
    ui_params = run.frontend_params or frontend_compat.canonical_to_frontend_ui_params(
        run.parameters
    )
    api_status = "succeeded" if run.status == "completed" else run.status
    error = (
        {"code": run.error_code or "RUN_FAILED", "message": run.error_message or "运行失败"}
        if run.status == "failed"
        else None
    )
    return {
        "run_id": run.run_id,
        "import_id": import_id_for_dataset(session, run.dataset_id),
        "dataset_id": run.dataset_id,
        "method_code": run.method_code,
        "method_id": run.method_id or (method_spec.method_id if method_spec else run.method_code),
        "method_version": run.method_version,
        "method": (
            method_spec.frontend_method if method_spec else run.method_code
        ),
        "region_id": run.scope_region_id,
        "source": scoped_result.source if scoped_result else None,
        "parameters": frontend_parameters,
        "backend_parameters": run.parameters,
        "params": ui_params,
        "as_of": from_db_datetime(run.as_of),
        "as_of_text": run.as_of_text,
        "algorithm_version": run.algorithm_version,
        "status": api_status,
        "error_code": run.error_code,
        "error_message": run.error_message,
        "error": error,
        "created_at": from_db_datetime(run.created_at),
        "generated_at": from_db_datetime(run.created_at),
        "completed_at": from_db_datetime(run.completed_at) if run.completed_at else None,
        "final_status": scoped_result.status if scoped_result else None,
        "candidate_index": candidate_index,
        "confirmed_index": confirmed_index,
        "candidate_at": (
            scoped_result.payload.get("candidate_at")
            if scoped_result
            else None
        ),
        "confirmed_at": (
            scoped_result.payload.get("confirmed_at")
            if scoped_result
            else None
        ),
        "failure_at": None,
        "interval": None,
        "compatibility_note": run.compatibility_note,
        "region_summary": [
            {
                "region_id": row.region_id,
                "status": row.status,
                "candidate_at": (
                    row.payload.get("candidate_at") if row.candidate_at else None
                ),
                "confirmed_at": (
                    row.payload.get("confirmed_at") if row.confirmed_at else None
                ),
            }
            for row in results
        ],
    }


def add_audit(
    session: Session,
    event_type: str,
    entity_type: str,
    entity_id: str,
    payload: dict[str, Any] | None = None,
) -> None:
    session.add(
        AuditEvent(
            event_type=event_type,
            entity_type=entity_type,
            entity_id=entity_id,
            payload=payload or {},
        )
    )


def parse_csv(content: bytes) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise AppError(400, "CSV_INVALID_ENCODING", "CSV 必须使用 UTF-8 编码") from exc

    try:
        reader = csv.DictReader(io.StringIO(text, newline=""))
        field_names = set(reader.fieldnames or [])
        missing = sorted(REQUIRED_COLUMNS.difference(field_names))
        if missing:
            raise AppError(
                400,
                "CSV_MISSING_COLUMN",
                f"CSV 缺少必需列：{', '.join(missing)}",
                {"missing_columns": missing},
            )

        seen: set[tuple[str, datetime]] = set()
        region_sources: dict[str, str] = {}
        rows: list[dict[str, Any]] = []

        for row_number, row in enumerate(reader, start=2):
            region_id = (row.get("region_id") or "").strip()
            source = (row.get("source") or "").strip()
            quality = (row.get("quality") or "").strip()
            timestamp_text = (row.get("timestamp") or "").strip()
            raw_displacement = (row.get("displacement_mm") or "").strip()

            if not region_id or not source:
                raise AppError(
                    400,
                    "CSV_INVALID_ROW",
                    f"CSV 第 {row_number} 行缺少 region_id 或 source",
                    {"row": row_number},
                )
            try:
                timestamp = datetime.fromisoformat(timestamp_text)
            except ValueError as exc:
                raise AppError(
                    400,
                    "CSV_INVALID_TIMESTAMP",
                    f"CSV 第 {row_number} 行时间格式不合法",
                    {"row": row_number, "value": timestamp_text},
                ) from exc
            if timestamp.utcoffset() is None:
                raise AppError(
                    400,
                    "CSV_INVALID_TIMESTAMP",
                    f"CSV 第 {row_number} 行时间缺少时区",
                    {"row": row_number, "value": timestamp_text},
                )
            timestamp_utc = timestamp.astimezone(UTC)

            key = (region_id, timestamp_utc)
            if key in seen:
                raise AppError(
                    400,
                    "CSV_DUPLICATE_TIMESTAMP",
                    f"测区 {region_id} 存在重复时间：{timestamp_text}",
                    {"row": row_number, "region_id": region_id, "timestamp": timestamp_text},
                )
            seen.add(key)

            known_source = region_sources.setdefault(region_id, source)
            if known_source != source:
                raise AppError(
                    400,
                    "CSV_MIXED_SOURCE",
                    f"测区 {region_id} 混用了来源 {known_source!r} 和 {source!r}",
                    {"row": row_number, "region_id": region_id},
                )

            displacement: float | None = None
            is_valid = False
            invalid_reason: str | None = None
            if quality == "ok":
                try:
                    candidate = float(raw_displacement)
                    if math.isfinite(candidate):
                        displacement = candidate
                        is_valid = True
                    else:
                        invalid_reason = "non_finite_displacement"
                except ValueError:
                    invalid_reason = "invalid_displacement"
            else:
                invalid_reason = "quality_not_ok"

            offset = timestamp.utcoffset()
            tz_offset_min = int(offset.total_seconds() // 60) if offset is not None else 0
            rows.append(
                {
                    "region_id": region_id,
                    "observed_at_utc": timestamp_utc,
                    "timestamp_text": timestamp_text,
                    "tz_offset_min": tz_offset_min,
                    "raw_displacement_text": raw_displacement or None,
                    "displacement_mm": displacement,
                    "quality": quality,
                    "source": source,
                    "is_valid": is_valid,
                    "invalid_reason": invalid_reason,
                    "row_number": row_number,
                    "raw_payload": {
                        "region_id": row.get("region_id"),
                        "timestamp": row.get("timestamp"),
                        "displacement_mm": row.get("displacement_mm"),
                        "quality": row.get("quality"),
                        "source": row.get("source"),
                    },
                }
            )
    except csv.Error as exc:
        raise AppError(400, "CSV_PARSE_ERROR", f"CSV 解析失败：{exc}") from exc

    if not rows:
        raise AppError(400, "CSV_EMPTY", "CSV 不包含任何观测记录")

    rows.sort(key=lambda item: (item["region_id"], item["observed_at_utc"]))
    region_counts = Counter(item["region_id"] for item in rows)
    valid_count = sum(1 for item in rows if item["is_valid"])
    summary = {
        "raw_rows": len(rows),
        "valid_rows": valid_count,
        "invalid_rows": len(rows) - valid_count,
        "duplicate_rows": 0,
        "regions": sorted(region_counts),
        "rows_by_region": dict(sorted(region_counts.items())),
    }
    return rows, summary


def import_csv(
    session: Session,
    settings: Settings,
    *,
    file_name: str,
    content: bytes,
    name: str | None,
    version_label: str | None,
    freeze: bool,
) -> dict[str, Any]:
    max_bytes = settings.max_upload_mb * 1024 * 1024
    if len(content) > max_bytes:
        raise AppError(
            413,
            "IMPORT_TOO_LARGE",
            f"文件超过大小限制 {settings.max_upload_mb} MB",
        )
    safe_file_name = Path(file_name or "upload.csv").name or "upload.csv"
    file_hash = hashlib.sha256(content).hexdigest()
    existing = session.scalar(select(Dataset).where(Dataset.source_sha256 == file_hash))
    if existing is not None:
        raise AppError(
            409,
            "IMPORT_ALREADY_EXISTS",
            "文件内容已经导入过",
            {"dataset_id": existing.dataset_id, "sha256": file_hash},
        )

    rows, summary = parse_csv(content)
    dataset_id = new_id("ds")
    import_id = new_id("imp")
    import_dir = settings.resolved_upload_dir
    import_dir.mkdir(parents=True, exist_ok=True)
    target_path = import_dir / f"{file_hash}.csv"
    target_path.write_bytes(content)

    now = utcnow()
    dataset_status = "frozen" if freeze else "draft"
    relative_path = f"uploads/{file_hash}.csv"
    dataset = Dataset(
        dataset_id=dataset_id,
        name=name or safe_file_name,
        version_label=version_label or "v1",
        status=dataset_status,
        source_file_name=safe_file_name,
        source_sha256=file_hash,
        raw_file_path=relative_path,
        row_count=summary["raw_rows"],
        valid_count=summary["valid_rows"],
        invalid_count=summary["invalid_rows"],
        warning_count=0,
        quality_summary=summary,
        created_at=now,
        frozen_at=now if freeze else None,
    )
    batch = ImportBatch(
        import_id=import_id,
        file_name=safe_file_name,
        source_sha256=file_hash,
        raw_file_path=relative_path,
        status="completed",
        row_count=summary["raw_rows"],
        valid_count=summary["valid_rows"],
        invalid_count=summary["invalid_rows"],
        quality_summary=summary,
        created_at=now,
    )
    session.add_all([dataset, batch])
    session.flush()
    session.add(DatasetBatch(dataset_id=dataset_id, import_id=import_id))
    session.add_all(
        [
            Observation(
                dataset_id=dataset_id,
                region_id=row["region_id"],
                observed_at_utc=row["observed_at_utc"],
                timestamp_text=row["timestamp_text"],
                tz_offset_min=row["tz_offset_min"],
                raw_displacement_text=row["raw_displacement_text"],
                displacement_mm=row["displacement_mm"],
                quality=row["quality"],
                source=row["source"],
                is_valid=row["is_valid"],
                invalid_reason=row["invalid_reason"],
                row_number=row["row_number"],
                raw_payload=row["raw_payload"],
            )
            for row in rows
        ]
    )
    add_audit(
        session,
        "dataset.imported",
        "dataset",
        dataset_id,
        {"import_id": import_id, "sha256": file_hash, "status": dataset_status},
    )
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        target_path.unlink(missing_ok=True)
        logger.exception("import persistence failed due to integrity conflict")
        raise AppError(
            409,
            "IMPORT_ALREADY_EXISTS",
            "文件内容已存在或导入与现有记录冲突",
            {"sha256": file_hash},
        ) from exc
    except SQLAlchemyError:
        session.rollback()
        target_path.unlink(missing_ok=True)
        raise

    return {
        "import_id": import_id,
        "dataset_id": dataset_id,
        "status": dataset_status,
        "source": {"file_name": safe_file_name, "sha256": file_hash},
        "quality": summary,
        "warnings": [],
    }


def import_sample_csv(session: Session, settings: Settings) -> dict[str, Any]:
    sample_path = settings.project_root / "samples" / "series.csv"
    if not sample_path.is_file():
        raise AppError(404, "SAMPLE_NOT_FOUND", "内置样例 samples/series.csv 不存在")
    content = sample_path.read_bytes()
    file_hash = hashlib.sha256(content).hexdigest()
    existing = session.scalar(select(Dataset).where(Dataset.source_sha256 == file_hash))
    if existing is None:
        created = import_csv(
            session,
            settings,
            file_name="series.csv",
            content=content,
            name="Minesight 内置样例",
            version_label="sample-v1",
            freeze=True,
        )
        import_id = created["import_id"]
    else:
        import_id = session.scalar(
            select(DatasetBatch.import_id).where(
                DatasetBatch.dataset_id == existing.dataset_id
            )
        )
        if import_id is None:
            raise AppError(409, "IMPORT_DATASET_MISSING", "内置样例缺少导入记录")
    return frontend_dataset_payload(session, import_id, is_sample=True)


def get_dataset(session: Session, dataset_id: str) -> Dataset:
    dataset = session.get(Dataset, dataset_id)
    if dataset is None:
        raise AppError(
            404,
            "DATASET_NOT_FOUND",
            f"数据集不存在：{dataset_id}",
            {"dataset_id": dataset_id},
        )
    return dataset


def get_import_batch(session: Session, import_id: str) -> ImportBatch:
    batch = session.get(ImportBatch, import_id)
    if batch is None:
        raise AppError(
            404,
            "IMPORT_NOT_FOUND",
            f"导入记录不存在：{import_id}",
            {"import_id": import_id},
        )
    return batch


def dataset_for_import(session: Session, import_id: str) -> Dataset:
    get_import_batch(session, import_id)
    dataset_id = session.scalar(
        select(DatasetBatch.dataset_id).where(DatasetBatch.import_id == import_id)
    )
    if dataset_id is None:
        raise AppError(
            409,
            "IMPORT_DATASET_MISSING",
            f"导入记录 {import_id} 尚未关联数据集",
        )
    return get_dataset(session, dataset_id)


def import_id_for_dataset(session: Session, dataset_id: str) -> str | None:
    return session.scalar(
        select(DatasetBatch.import_id)
        .where(DatasetBatch.dataset_id == dataset_id)
        .order_by(DatasetBatch.import_id)
        .limit(1)
    )


def list_datasets(session: Session) -> list[Dataset]:
    return list(session.scalars(select(Dataset).order_by(Dataset.created_at.desc())))


def dataset_regions(session: Session, dataset_id: str) -> list[dict[str, Any]]:
    get_dataset(session, dataset_id)
    rows = session.execute(
        select(
            Observation.region_id,
            func.count(Observation.observation_id),
            func.sum(case((Observation.is_valid.is_(True), 1), else_=0)),
            func.min(Observation.observed_at_utc),
            func.max(Observation.observed_at_utc),
        )
        .where(Observation.dataset_id == dataset_id)
        .group_by(Observation.region_id)
        .order_by(Observation.region_id)
    ).all()
    result = []
    for region_id, point_count, valid_count, first_at, last_at in rows:
        valid = int(valid_count or 0)
        result.append(
            {
                "region_id": region_id,
                "point_count": int(point_count),
                "valid_count": valid,
                "invalid_count": int(point_count) - valid,
                "first_at": from_db_datetime(first_at),
                "last_at": from_db_datetime(last_at),
            }
        )
    return result


def query_observations(
    session: Session,
    *,
    dataset_id: str,
    region_id: str,
    from_at: datetime | None,
    to_at: datetime | None,
    include_invalid: bool,
) -> list[dict[str, Any]]:
    get_dataset(session, dataset_id)
    query = select(Observation).where(
        Observation.dataset_id == dataset_id,
        Observation.region_id == region_id,
    )
    if from_at is not None:
        query = query.where(Observation.observed_at_utc >= as_utc(from_at))
    if to_at is not None:
        query = query.where(Observation.observed_at_utc <= as_utc(to_at))
    if not include_invalid:
        query = query.where(Observation.is_valid.is_(True))
    rows = list(session.scalars(query.order_by(Observation.observed_at_utc)))
    if not rows:
        exists = session.scalar(
            select(func.count(Observation.observation_id)).where(
                Observation.dataset_id == dataset_id,
                Observation.region_id == region_id,
            )
        )
        if not exists:
            raise AppError(
                404,
                "REGION_NOT_FOUND",
                f"数据集 {dataset_id} 不包含测区 {region_id}",
            )
    return [
        {
            "observed_at": row.timestamp_text,
            "displacement_mm": row.displacement_mm,
            "quality": row.quality,
            "source": row.source,
            "is_valid": row.is_valid,
            "invalid_reason": row.invalid_reason,
        }
        for row in rows
    ]


def epoch_ms(value: datetime) -> int:
    return int(from_db_datetime(value).timestamp() * 1000)


def _median_interval_minutes(rows: list[Observation]) -> float:
    if len(rows) < 2:
        return 0.0
    values = sorted(
        (from_db_datetime(rows[index].observed_at_utc)
         - from_db_datetime(rows[index - 1].observed_at_utc)).total_seconds() / 60
        for index in range(1, len(rows))
    )
    middle = len(values) // 2
    if len(values) % 2:
        return round(values[middle], 6)
    return round((values[middle - 1] + values[middle]) / 2, 6)


def frontend_row(row: Observation) -> dict[str, Any]:
    missing = not row.is_valid and row.quality == "missing"
    invalid = not row.is_valid and not missing
    reasons: list[str] = []
    if missing:
        reasons.append("QUALITY_MISSING" if row.quality == "missing" else "DISPLACEMENT_EMPTY")
    elif invalid:
        reasons.append(
            "UNKNOWN_QUALITY" if row.quality != "ok" else "INVALID_DISPLACEMENT"
        )
    raw = row.raw_payload or {
        "region_id": row.region_id,
        "timestamp": row.timestamp_text,
        "displacement_mm": row.raw_displacement_text or "",
        "quality": row.quality,
        "source": row.source,
    }
    return {
        "line": row.row_number,
        "raw": raw,
        "regionId": row.region_id,
        "timestampRaw": row.timestamp_text,
        "ms": epoch_ms(row.observed_at_utc),
        "quality": row.quality,
        "displacementRaw": row.raw_displacement_text or "",
        "rawNumber": row.displacement_mm,
        "source": row.source,
        "numeric": row.displacement_mm if row.is_valid else None,
        "isMissing": missing,
        "valid": row.is_valid,
        "reasons": reasons,
        "inSeries": True,
        "segment": None,
    }


def _region_gaps(rows: list[Observation]) -> list[dict[str, Any]]:
    gaps: list[dict[str, Any]] = []
    index = 0
    while index < len(rows):
        row = rows[index]
        is_missing = not row.is_valid and row.quality == "missing"
        is_invalid = not row.is_valid and not is_missing
        if not (is_missing or is_invalid):
            index += 1
            continue
        start = index
        missing_count = 0
        invalid_count = 0
        while index < len(rows):
            current = rows[index]
            current_missing = not current.is_valid and current.quality == "missing"
            current_invalid = not current.is_valid and not current_missing
            if not (current_missing or current_invalid):
                break
            missing_count += int(current_missing)
            invalid_count += int(current_invalid)
            index += 1
        end = index - 1
        start_row = rows[start]
        end_row = rows[end]
        gaps.append(
            {
                "startIndex": start,
                "endIndex": end,
                "start_ms": epoch_ms(start_row.observed_at_utc),
                "end_ms": epoch_ms(end_row.observed_at_utc),
                "startTimestamp": start_row.timestamp_text,
                "endTimestamp": end_row.timestamp_text,
                "count": end - start + 1,
                "missingCount": missing_count,
                "invalidCount": invalid_count,
                "kind": "missing" if missing_count >= invalid_count else "invalid",
            }
        )
    return gaps


def frontend_dataset_payload(
    session: Session,
    import_id: str,
    *,
    is_sample: bool = False,
) -> dict[str, Any]:
    batch = get_import_batch(session, import_id)
    dataset = dataset_for_import(session, import_id)
    observations = list(
        session.scalars(
            select(Observation)
            .where(Observation.dataset_id == dataset.dataset_id)
            .order_by(Observation.region_id, Observation.observed_at_utc)
        )
    )
    rows = [frontend_row(row) for row in observations]
    region_order = sorted({row.region_id for row in observations})
    regions: dict[str, Any] = {}
    warnings: list[str] = []
    for region_id in region_order:
        region_rows = [row for row in observations if row.region_id == region_id]
        region_front_rows = [row for row in rows if row["regionId"] == region_id]
        valid = sum(row.is_valid for row in region_rows)
        missing = sum(
            not row.is_valid and row.quality == "missing" for row in region_rows
        )
        invalid = len(region_rows) - valid - missing
        gaps = _region_gaps(region_rows)
        median_interval = _median_interval_minutes(region_rows)
        regions[region_id] = {
            "id": region_id,
            "rows": region_front_rows,
            "stats": {
                "total": len(region_rows),
                "valid": valid,
                "missing": missing,
                "invalid": invalid,
                "duplicates": 0,
                "excluded": 0,
                "outOfOrder": False,
                "irregularCount": 0,
                "medianInterval": median_interval,
                "gapCount": len(gaps),
                "missingPoints": missing,
            },
            "gaps": gaps,
            "absentTimeJumps": [],
            "source": region_rows[0].source,
            "minMs": epoch_ms(region_rows[0].observed_at_utc),
            "maxMs": epoch_ms(region_rows[-1].observed_at_utc),
            "medianInterval": median_interval,
        }
        if missing:
            warnings.append(
                f"测区 {region_id} 存在 {missing} 个缺测点，不插值、不补零、不跨缺口计算。"
            )
    stats = {
        "totalRows": len(rows),
        "seriesRows": len(rows),
        "valid": sum(row["valid"] for row in rows),
        "missing": sum(row["isMissing"] for row in rows),
        "invalid": sum(
            not row["valid"] and not row["isMissing"] for row in rows
        ),
        "duplicates": 0,
        "outOfOrderRegions": 0,
        "invalidTimestampCount": 0,
        "rejectedRows": 0,
    }
    return {
        "import_id": import_id,
        "dataset_id": dataset.dataset_id,
        "status": dataset.status,
        "source": {"file_name": batch.file_name, "sha256": batch.source_sha256},
        "quality": {
            "raw_rows": batch.row_count,
            "valid_rows": batch.valid_count,
            "invalid_rows": batch.invalid_count,
            "duplicate_rows": 0,
            "regions": region_order,
            "rows_by_region": {
                region_id: regions[region_id]["stats"]["total"]
                for region_id in region_order
            },
        },
        "warnings": warnings,
        "errors": [],
        "file_name": batch.file_name,
        "is_sample": is_sample,
        "columns": ["region_id", "timestamp", "displacement_mm", "quality", "source"],
        "region_order": region_order,
        "regions": regions,
        "all_rows": rows,
        "stats": stats,
    }


def frontend_qc_payload(session: Session, import_id: str) -> dict[str, Any]:
    payload = frontend_dataset_payload(session, import_id)
    stats = payload["stats"]
    gaps = [
        gap
        for region in payload["regions"].values()
        for gap in region["gaps"]
    ]
    checks = [
        {
            "ok": True,
            "text": "必需字段：region_id、timestamp、displacement_mm、quality、source",
        },
        {"ok": True, "text": "单位：位移 mm，下沉为正"},
        {"ok": True, "text": "时间：ISO 时间且带时区"},
        {
            "ok": stats["duplicates"] == 0,
            "text": "重复时间戳：未发现" if stats["duplicates"] == 0 else "发现重复时间戳",
        },
        {"ok": True, "text": "质量标记：ok / missing 合法"},
        {
            "ok": not gaps,
            "text": (
                "缺测带：未发现"
                if not gaps
                else f"缺测带：{len(gaps)} 段，共 {stats['missing']} 点"
            ),
        },
    ]
    return {
        "import_id": import_id,
        "checks": checks,
        "warnings": payload["warnings"],
    }


def frontend_rows_payload(
    session: Session,
    import_id: str,
    *,
    region_id: str | None,
    from_at: datetime | None,
    to_at: datetime | None,
    limit: int,
    offset: int,
) -> dict[str, Any]:
    payload = frontend_dataset_payload(session, import_id)
    rows = payload["all_rows"]
    if region_id:
        rows = [row for row in rows if row["regionId"] == region_id]
    if from_at:
        from_ms = int(as_utc(from_at).timestamp() * 1000)
        rows = [row for row in rows if row["ms"] >= from_ms]
    if to_at:
        to_ms = int(as_utc(to_at).timestamp() * 1000)
        rows = [row for row in rows if row["ms"] <= to_ms]
    total = len(rows)
    return {
        "import_id": import_id,
        "total": total,
        "rows": rows[offset : offset + limit],
    }


def _prepare_points(
    session: Session,
    dataset_id: str,
    as_of_utc: datetime,
) -> tuple[dict[str, list[Observation]], datetime, str]:
    observations = list(
        session.scalars(
            select(Observation)
            .where(
                Observation.dataset_id == dataset_id,
                Observation.observed_at_utc <= as_of_utc,
            )
            .order_by(Observation.region_id, Observation.observed_at_utc)
        )
    )
    if not observations:
        raise AppError(
            422,
            "AS_OF_INVALID",
            "截止时刻之前没有可用观测记录",
            {"dataset_id": dataset_id, "as_of": as_of_utc.isoformat()},
        )
    grouped: dict[str, list[Observation]] = defaultdict(list)
    for row in observations:
        grouped[row.region_id].append(row)
    return grouped, observations[-1].observed_at_utc, observations[0].source


def create_run(
    session: Session,
    payload: RunCreate,
) -> dict[str, Any]:
    dataset = (
        get_dataset(session, payload.dataset_id)
        if payload.dataset_id
        else dataset_for_import(session, payload.import_id or "")
    )
    import_id_value = payload.import_id or import_id_for_dataset(
        session, dataset.dataset_id
    ) or ""
    if dataset.status != "frozen":
        raise AppError(
            409,
            "DATASET_NOT_FROZEN",
            "数据集尚未冻结，不能运行算法",
            {"dataset_id": dataset.dataset_id, "status": dataset.status},
        )
    spec = (
        get_method_spec_by_frontend_id(payload.method_id, payload.method_version)
        if payload.method_id
        else get_method_spec(payload.method_code or "", payload.method_version)
    )
    assert spec.validator is not None
    assert spec.runner is not None
    frontend_params: dict[str, Any] | None = None
    compatibility_note = spec.compatibility_note
    try:
        if payload.method_id:
            supplied = frontend_compat.validate_frontend_params(
                payload.method_id, payload.params or {}
            )
            if spec.method_id == "dual":
                mapped, compatibility_note = frontend_compat.dual_frontend_to_canonical(
                    supplied
                )
                full_parameters = spec.validator(mapped)
            else:
                full_parameters = spec.validator(supplied)
            frontend_params = {
                **spec.frontend_default_parameters,
                **supplied,
            }
        else:
            full_parameters = spec.validator(payload.parameters or {})
            frontend_params = frontend_compat.canonical_to_frontend_ui_params(
                full_parameters
            )
    except (TypeError, ValueError) as exc:
        raise AppError(
            422,
            "PARAMETER_INVALID",
            f"方法参数不合法：{exc}",
            {"method_code": spec.method_code},
        ) from exc

    requested_as_of = payload.as_of
    if payload.region_id:
        known_region = session.scalar(
            select(func.count(Observation.observation_id)).where(
                Observation.dataset_id == dataset.dataset_id,
                Observation.region_id == payload.region_id,
            )
        )
        if not known_region:
            raise AppError(
                404,
                "REGION_NOT_FOUND",
                f"数据集 {dataset.dataset_id} 不包含测区 {payload.region_id}",
            )
    if requested_as_of is None:
        latest_query = select(Observation).where(
            Observation.dataset_id == dataset.dataset_id
        )
        if payload.region_id:
            latest_query = latest_query.where(Observation.region_id == payload.region_id)
        latest_observation = session.scalar(
            latest_query.order_by(Observation.observed_at_utc.desc()).limit(1)
        )
        if latest_observation is None:
            raise AppError(409, "DATASET_EMPTY", "数据集不包含观测记录")
        requested_as_of = datetime.fromisoformat(latest_observation.timestamp_text)
    as_of_input = requested_as_of
    as_of_utc = as_utc(requested_as_of)
    grouped, _, _ = _prepare_points(session, dataset.dataset_id, as_of_utc)

    existing_ids = list(
        session.scalars(select(AnalysisRun.run_id).where(AnalysisRun.run_id.like("PRED-%")))
    )
    max_number = 0
    for existing_id in existing_ids:
        try:
            max_number = max(max_number, int(existing_id.split("-", 1)[1]))
        except (IndexError, ValueError):
            continue
    run_id = f"PRED-{max_number + 1:03d}"
    run = AnalysisRun(
        run_id=run_id,
        dataset_id=dataset.dataset_id,
        method_code=spec.method_code,
        method_version=spec.method_version,
        method_id=spec.method_id,
        scope_region_id=payload.region_id,
        parameters=full_parameters,
        frontend_params=frontend_params,
        compatibility_note=compatibility_note,
        as_of=as_of_utc,
        as_of_text=requested_as_of.isoformat(),
        algorithm_version=spec.algorithm_version,
        status="running",
        created_at=utcnow(),
    )
    session.add(run)
    add_audit(
        session,
        "run.started",
        "run",
        run_id,
        {"dataset_id": dataset.dataset_id, "method_code": spec.method_code},
    )
    session.commit()

    outputs: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    try:
        selected_regions = (
            [payload.region_id] if payload.region_id else sorted(grouped)
        )
        for region_id in selected_regions:
            region_rows = grouped[region_id]
            source = region_rows[0].source
            result, frames = spec.runner(
                region_rows,
                import_id=import_id_value,
                region_id=region_id,
                source=source,
                run_id=run_id,
                parameters=full_parameters,
                as_of=as_of_input,
            )
            outputs.append((result, frames))
    except Exception as exc:
        session.rollback()
        failed = session.get(AnalysisRun, run_id)
        if failed is not None:
            failed.status = "failed"
            failed.error_code = "ALGORITHM_FAILED"
            failed.error_message = str(exc)
            failed.parameters = full_parameters
            add_audit(
                session,
                "run.failed",
                "run",
                run_id,
                {"error": str(exc)},
            )
            session.commit()
        raise AppError(
            500,
            "ALGORITHM_FAILED",
            f"算法运行失败：{exc}",
            {"run_id": run_id},
        ) from exc

    try:
        for result, frames in outputs:
            result_as_of = parse_iso(result["as_of"])
            candidate_at = parse_iso(result["candidate_at"]) if result["candidate_at"] else None
            confirmed_at = (
                parse_iso(result["confirmed_at"]) if result["confirmed_at"] else None
            )
            session.add(
                RegionResult(
                    run_id=run_id,
                    region_id=result["region_id"],
                    schema_version=result["schema_version"],
                    source=result["source"],
                    as_of=result_as_of,
                    status=result["status"],
                    candidate_at=candidate_at,
                    confirmed_at=confirmed_at,
                    failure_at=None,
                    interval=None,
                    reason=result["reason"],
                    method=result["method"],
                    payload=result,
                )
            )
            for frame_index, frame in enumerate(frames, start=1):
                frame_payload = dict(frame)
                frame_payload["frame_index"] = frame_index
                frame_time_text = frame.get("as_of") or frame.get("timestamp")
                frame_displacement = frame.get(
                    "displacement_mm",
                    frame.get("processed"),
                )
                frame_confirmed_now = bool(
                    frame.get("confirmed_now", frame.get("confirmed", False))
                )
                frame_criteria_met = frame.get(
                    "criteria_met",
                    frame.get("evaluated"),
                )
                frame_checks = frame.get("failed_checks", frame.get("reasons") or [])
                frame_windows = frame.get("windows") or {
                    "recent": frame.get("recentWindow") or {},
                    "reference": frame.get("referenceWindow") or {},
                    "current": frame.get("window") or {},
                    "baseline": frame.get("baselineWindow") or {},
                }
                session.add(
                    TraceFrame(
                        run_id=run_id,
                        region_id=result["region_id"],
                        frame_index=frame_index,
                        as_of=parse_iso(frame_time_text),
                        displacement_mm=frame_displacement,
                        quality=frame["quality"],
                        gap_min=frame.get("gap_min"),
                        segment_reset=frame.get("segment_reset"),
                        status=frame["status"],
                        candidate_at=(
                            parse_iso(frame["candidate_at"]) if frame.get("candidate_at") else None
                        ),
                        confirmed_at=(
                            parse_iso(frame["confirmed_at"])
                            if frame.get("confirmed_at")
                            else None
                        ),
                        confirmed_now=frame_confirmed_now,
                        criteria_met=frame_criteria_met,
                        consecutive_hits=int(frame.get("consecutive_hits", 0)),
                        hit_duration_min=frame.get("hit_duration_min"),
                        velocity_ratio=frame.get("velocity_ratio"),
                        increment_ratio=frame.get("increment_ratio"),
                        velocity_denominator_mm_min=frame.get(
                            "velocity_denominator_mm_min"
                        ),
                        increment_denominator_mm=frame.get("increment_denominator_mm"),
                        windows=frame_windows,
                        failed_checks=frame_checks,
                        payload=frame_payload,
                    )
                )
        persisted_run = session.get(AnalysisRun, run_id)
        assert persisted_run is not None
        if outputs:
            persisted_run.parameters = dict(outputs[0][0].get("parameters") or full_parameters)
        persisted_run.status = "completed"
        persisted_run.completed_at = utcnow()
        add_audit(
            session,
            "run.completed",
            "run",
            run_id,
            {"region_count": len(outputs)},
        )
        session.commit()
    except SQLAlchemyError:
        session.rollback()
        failed = session.get(AnalysisRun, run_id)
        if failed is not None:
            failed.status = "failed"
            failed.error_code = "PERSISTENCE_FAILED"
            failed.error_message = "运行结果写入数据库失败"
            session.commit()
        raise

    persisted_run = session.get(AnalysisRun, run_id)
    assert persisted_run is not None
    return serialize_run(persisted_run, session)


def get_run(session: Session, run_id: str) -> AnalysisRun:
    run = session.get(AnalysisRun, run_id)
    if run is None:
        raise AppError(404, "RUN_NOT_FOUND", f"运行不存在：{run_id}", {"run_id": run_id})
    return run


def list_runs(
    session: Session,
    *,
    dataset_id: str | None = None,
    method_code: str | None = None,
    import_id: str | None = None,
    region_id: str | None = None,
    method_id: str | None = None,
    limit: int | None = None,
    include_multiregion: bool = False,
    include_legacy: bool = False,
) -> list[dict[str, Any]]:
    query = select(AnalysisRun).order_by(AnalysisRun.created_at.desc())
    if not include_multiregion:
        query = query.where(AnalysisRun.scope_region_id.is_not(None))
    if not include_legacy:
        query = query.where(
            AnalysisRun.method_code.in_([spec.method_code for spec in METHODS.values()])
        )
    if import_id:
        dataset_id = dataset_for_import(session, import_id).dataset_id
    if dataset_id:
        query = query.where(AnalysisRun.dataset_id == dataset_id)
    if method_code:
        query = query.where(AnalysisRun.method_code == method_code)
    if method_id:
        matching_spec = next(
            (spec for spec in METHODS.values() if spec.method_id == method_id),
            None,
        )
        if matching_spec is None:
            return []
        query = query.where(AnalysisRun.method_code == matching_spec.method_code)
    if region_id:
        query = query.where(
            AnalysisRun.run_id.in_(
                select(RegionResult.run_id).where(RegionResult.region_id == region_id)
            )
        )
    if limit is not None:
        query = query.limit(limit)
    return [serialize_run(row, session) for row in session.scalars(query)]


def get_region_result(session: Session, run_id: str, region_id: str) -> dict[str, Any]:
    get_run(session, run_id)
    row = session.get(RegionResult, {"run_id": run_id, "region_id": region_id})
    if row is None:
        raise AppError(
            404,
            "REGION_NOT_FOUND",
            f"运行 {run_id} 不包含测区 {region_id}",
        )
    return row.payload


def get_trace(
    session: Session,
    *,
    run_id: str,
    region_id: str,
    from_index: int | None,
    to_index: int | None,
    until: datetime | None,
) -> dict[str, Any]:
    get_run(session, run_id)
    total = session.scalar(
        select(func.count(TraceFrame.frame_index)).where(
            TraceFrame.run_id == run_id,
            TraceFrame.region_id == region_id,
        )
    )
    if not total:
        raise AppError(
            404,
            "REGION_NOT_FOUND",
            f"运行 {run_id} 不包含测区 {region_id}",
        )
    query = select(TraceFrame).where(
        TraceFrame.run_id == run_id,
        TraceFrame.region_id == region_id,
    )
    if from_index is not None:
        query = query.where(TraceFrame.frame_index >= from_index)
    if to_index is not None:
        query = query.where(TraceFrame.frame_index <= to_index)
    if until is not None:
        query = query.where(TraceFrame.as_of <= as_utc(until))
    frames = list(session.scalars(query.order_by(TraceFrame.frame_index)))
    return {
        "run_id": run_id,
        "region_id": region_id,
        "frame_count": int(total),
        "items": [frame.payload for frame in frames],
    }


def frontend_window(window: dict[str, Any] | None, fallback_minutes: float) -> dict[str, Any]:
    if not window:
        return {
            "startMs": None,
            "endMs": None,
            "start": None,
            "end": None,
            "samples": 0,
            "spanMinutes": fallback_minutes,
        }
    start = parse_iso(window["window_start"])
    end = parse_iso(window["window_end"])
    return {
        "startMs": epoch_ms(start),
        "endMs": epoch_ms(end),
        "start": window["window_start"],
        "end": window["window_end"],
        "samples": int(window.get("sample_count", 0)),
        "spanMinutes": fallback_minutes,
    }


def frontend_trace(session: Session, run_id: str) -> dict[str, Any]:
    run = get_run(session, run_id)
    if not run.scope_region_id:
        raise AppError(
            422,
            "REGION_REQUIRED",
            "该运行覆盖多个测区，请使用 /runs/{run_id}/regions/{region_id}/trace",
        )
    region_id = run.scope_region_id
    rows = list(
        session.scalars(
            select(TraceFrame)
            .where(
                TraceFrame.run_id == run_id,
                TraceFrame.region_id == region_id,
            )
            .order_by(TraceFrame.frame_index)
        )
    )
    trace: list[dict[str, Any]] = []
    for row in rows:
        payload = dict(row.payload)
        payload["index"] = row.frame_index - 1
        payload["timestamp"] = payload.get("timestamp", payload.get("as_of"))
        payload["ms"] = payload.get(
            "ms",
            epoch_ms(row.as_of),
        )
        payload.setdefault("quality", row.quality)
        payload.setdefault("raw", row.displacement_mm)
        payload.setdefault("processed", row.displacement_mm)
        payload.setdefault(
            "valid",
            row.displacement_mm is not None and row.quality == "ok",
        )
        payload.setdefault("reasons", row.failed_checks or [])
        payload.setdefault("status", row.status)
        payload.setdefault("phase", "observe")
        payload.setdefault("reason", "")
        payload.setdefault("candidate", False)
        payload.setdefault("firstPass", False)
        payload.setdefault("confirmed", bool(row.confirmed_now))
        payload.setdefault("evaluated", row.criteria_met is not None)
        payload.setdefault("rate", None)
        payload.setdefault("vShort", None)
        payload.setdefault("vRef", None)
        payload.setdefault("rateRatio", row.velocity_ratio)
        payload.setdefault("incrementRatio", row.increment_ratio)
        payload.setdefault("passRate", False)
        payload.setdefault("passIncrement", False)
        payload.setdefault("recentWindow", {})
        payload.setdefault("referenceWindow", {})
        payload.setdefault("recentComplete", False)
        payload.setdefault("referenceComplete", False)
        payload.setdefault("recentSamples", 0)
        payload.setdefault("referenceSamples", 0)
        payload.setdefault("persistenceCount", row.consecutive_hits)
        payload.setdefault(
            "persistenceRequired",
            run.parameters.get(
                "persistence",
                run.parameters.get("confirm_points"),
            ),
        )
        payload.setdefault(
            "rateRatioThreshold",
            run.parameters.get(
                "rateRatioThreshold",
                run.parameters.get("velocity_ratio_min"),
            ),
        )
        payload.setdefault(
            "incrementRatioThreshold",
            run.parameters.get(
                "incrementRatioThreshold",
                run.parameters.get("increment_ratio_min"),
            ),
        )
        payload.setdefault("failureReason", row.payload.get("failureReason"))
        trace.append(payload)
    return {
        "run_id": run_id,
        "region_id": region_id,
        "trace": trace,
    }


def compare_runs(session: Session, left_run_id: str, right_run_id: str) -> dict[str, Any]:
    left_run = get_run(session, left_run_id)
    right_run = get_run(session, right_run_id)
    left_results = {
        row.region_id: row
        for row in session.scalars(
            select(RegionResult).where(RegionResult.run_id == left_run_id)
        )
    }
    right_results = {
        row.region_id: row
        for row in session.scalars(
            select(RegionResult).where(RegionResult.run_id == right_run_id)
        )
    }
    region_rows = []
    for region_id in sorted(set(left_results) | set(right_results)):
        left = left_results.get(region_id)
        right = right_results.get(region_id)
        left_status = left.status if left else None
        right_status = right.status if right else None
        if left_status != right_status:
            note = "两次运行的最终状态不同"
        elif left and right and left.candidate_at != right.candidate_at:
            note = "最终状态相同，候选时间不同"
        elif left and right and left.confirmed_at != right.confirmed_at:
            note = "最终状态相同，确认时间不同"
        else:
            note = "最终状态与关键时间一致"
        region_rows.append(
            {
                "region_id": region_id,
                "left_status": left_status,
                "right_status": right_status,
                "left_candidate_at": (
                    from_db_datetime(left.candidate_at)
                    if left and left.candidate_at
                    else None
                ),
                "right_candidate_at": (
                    from_db_datetime(right.candidate_at)
                    if right and right.candidate_at
                    else None
                ),
                "left_confirmed_at": (
                    from_db_datetime(left.confirmed_at)
                    if left and left.confirmed_at
                    else None
                ),
                "right_confirmed_at": (
                    from_db_datetime(right.confirmed_at)
                    if right and right.confirmed_at
                    else None
                ),
                "note": note,
            }
        )

    def comparison_run(run: AnalysisRun) -> dict[str, Any]:
        return {
            "run_id": run.run_id,
            "dataset_id": run.dataset_id,
            "method_code": run.method_code,
            "method_version": run.method_version,
            "parameters": run.parameters,
            "as_of": from_db_datetime(run.as_of),
        }

    return {
        "left": comparison_run(left_run),
        "right": comparison_run(right_run),
        "same_dataset": left_run.dataset_id == right_run.dataset_id,
        "same_method": (
            left_run.method_code == right_run.method_code
            and left_run.method_version == right_run.method_version
        ),
        "same_parameters": left_run.parameters == right_run.parameters,
        "regions": region_rows,
    }


def compare_runs_frontend(session: Session, a_run_id: str, b_run_id: str) -> dict[str, Any]:
    a_run = get_run(session, a_run_id)
    b_run = get_run(session, b_run_id)
    a_summary = serialize_run(a_run, session)
    b_summary = serialize_run(b_run, session)
    comparable = (
        a_run.scope_region_id == b_run.scope_region_id
        and a_run.method_id == b_run.method_id
        and a_run.scope_region_id is not None
    )
    parameter_changes: list[dict[str, Any]] = []
    a_params = a_summary["params"] or {}
    b_params = b_summary["params"] or {}
    method_spec = METHODS.get(a_run.method_code)
    labels = {
        field["key"]: field
        for field in (method_spec.frontend_parameter_schema if method_spec else [])
    }
    if comparable:
        for key in sorted(set(a_params) | set(b_params)):
            if a_params.get(key) != b_params.get(key):
                field = labels.get(key, {})
                parameter_changes.append(
                    {
                        "key": key,
                        "label": field.get("label", key),
                        "unit": field.get("unit", ""),
                        "from": a_params.get(key),
                        "to": b_params.get(key),
                    }
                )
    if a_run.scope_region_id != b_run.scope_region_id:
        insight = "两次运行测区不同，不能直接比较方法灵敏度。"
        comparable = False
        parameter_changes = []
    elif a_run.method_id != b_run.method_id:
        insight = "两次运行方法不同，只比较同测区结论与时间，不解释为同一方法优劣。"
        parameter_changes = []
    elif parameter_changes:
        insight = (
            f"同一测区、同一方法，参数变化 {len(parameter_changes)} 项；"
            f"状态由 {a_summary['final_status']} 变为 {b_summary['final_status']}。"
        )
    else:
        insight = "同一测区、同一方法且参数一致，用于核验相同配置复算。"
    return {
        "a_run_id": a_run_id,
        "b_run_id": b_run_id,
        "comparable": comparable,
        "parameter_changes": parameter_changes,
        "insight": insight,
        "a": {
            "run_id": a_run_id,
            "final_status": a_summary["final_status"],
            "confirmed_at": a_summary["confirmed_at"],
            "candidate_at": a_summary["candidate_at"],
        },
        "b": {
            "run_id": b_run_id,
            "final_status": b_summary["final_status"],
            "confirmed_at": b_summary["confirmed_at"],
            "candidate_at": b_summary["candidate_at"],
        },
    }


def build_result_at_as_of(
    session: Session,
    run_id: str,
    as_of: datetime | None,
) -> dict[str, Any]:
    run = get_run(session, run_id)
    region_id = run.scope_region_id
    if not region_id:
        raise AppError(
            422,
            "REGION_REQUIRED",
            "多测区运行不能通过单运行 JSON 导出，请使用多测区导出接口",
        )
    if as_of is None or as_utc(as_of) == from_db_datetime(run.as_of):
        return get_region_result(session, run_id, region_id)
    spec = METHODS.get(run.method_code)
    if spec is None or spec.runner is None:
        raise AppError(422, "METHOD_NOT_AVAILABLE", "运行对应算法方法当前不可用")
    cutoff = as_of
    cutoff_utc = as_utc(cutoff)
    rows = list(
        session.scalars(
            select(Observation)
            .where(
                Observation.dataset_id == run.dataset_id,
                Observation.region_id == region_id,
                Observation.observed_at_utc <= cutoff_utc,
            )
            .order_by(Observation.observed_at_utc)
        )
    )
    if not rows:
        raise AppError(
            422,
            "AS_OF_INVALID",
            "导出截止时刻之前没有可用观测记录",
        )
    clean_parameters = {
        key: value
        for key, value in run.parameters.items()
        if key in spec.default_parameters
    }
    result, _ = spec.runner(
        rows,
        import_id=import_id_for_dataset(session, run.dataset_id) or "",
        region_id=region_id,
        source=rows[0].source,
        run_id=run.run_id,
        parameters=clean_parameters,
        as_of=cutoff,
    )
    return result


def export_all_regions_json(session: Session, import_id: str | None = None) -> dict[str, Any]:
    if import_id:
        dataset = dataset_for_import(session, import_id)
    else:
        latest_run = session.scalar(
            select(AnalysisRun)
            .where(AnalysisRun.status == "completed")
            .order_by(AnalysisRun.created_at.desc())
            .limit(1)
        )
        if latest_run is None:
            raise AppError(404, "RUN_NOT_FOUND", "没有可导出的已完成运行")
        dataset = get_dataset(session, latest_run.dataset_id)
    runs = list(
        session.scalars(
            select(AnalysisRun)
            .where(
                AnalysisRun.dataset_id == dataset.dataset_id,
                AnalysisRun.status == "completed",
            )
            .order_by(AnalysisRun.created_at.desc())
        )
    )
    selected: dict[str, dict[str, Any]] = {}
    for run in runs:
        for result in session.scalars(
            select(RegionResult).where(RegionResult.run_id == run.run_id)
        ):
            selected.setdefault(result.region_id, result.payload)
    if not selected:
        raise AppError(409, "DATASET_NOT_RUN", "该数据集尚未生成可导出的运行结果")
    return {
        "schema_version": "predict.v1",
        "dataset_id": dataset.dataset_id,
        "regions": [selected[key] for key in sorted(selected)],
    }


def comparison_markdown(session: Session, a_run_id: str, b_run_id: str) -> str:
    comparison = compare_runs_frontend(session, a_run_id, b_run_id)
    lines = [
        "# 运行对照纪要",
        "",
        f"- 基准运行：`{a_run_id}`",
        f"- 对照运行：`{b_run_id}`",
        f"- 可直接比较：{'是' if comparison['comparable'] else '否'}",
        f"- 解读：{comparison['insight']}",
        "",
        "## 状态与关键时间",
        "",
        "| 运行 | 最终状态 | 候选时间 | 确认时间 |",
        "|---|---|---|---|",
    ]
    for label in ("a", "b"):
        row = comparison[label]
        lines.append(
            f"| {row['run_id']} | {row['final_status']} | "
            f"{row['candidate_at'] or '—'} | {row['confirmed_at'] or '—'} |"
        )
    lines.extend(["", "## 参数差异", ""])
    if comparison["parameter_changes"]:
        lines.extend(["| 参数 | 基准 | 对照 |", "|---|---:|---:|"])
        for change in comparison["parameter_changes"]:
            lines.append(
                f"| {change['label']} ({change['unit']}) | "
                f"{change['from']} | {change['to']} |"
            )
    else:
        lines.append("无可比较的参数差异。")
    lines.extend(
        [
            "",
            "> 本纪要用于模拟实训中的算法复核，不代表现场失稳结论。",
            "",
        ]
    )
    return "\n".join(lines)


def create_export(
    session: Session,
    settings: Settings,
    *,
    run_id: str,
    region_id: str,
    format_name: str,
) -> tuple[Artifact, Path]:
    if format_name not in {"json", "csv"}:
        raise AppError(
            422,
            "EXPORT_FORMAT_INVALID",
            "导出格式只支持 json 或 csv",
            {"format": format_name},
        )
    get_run(session, run_id)
    result = get_region_result(session, run_id, region_id)
    export_dir = settings.resolved_export_dir
    export_dir.mkdir(parents=True, exist_ok=True)
    safe_region = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in region_id)
    artifact_id = new_id("art")
    file_name = f"{run_id}_{safe_region}.{format_name}"
    target = export_dir / file_name

    if format_name == "json":
        body = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        target.write_text(body, encoding="utf-8")
        content_type = "application/json; charset=utf-8"
        kind = "json"
    else:
        trace = get_trace(
            session,
            run_id=run_id,
            region_id=region_id,
            from_index=None,
            to_index=None,
            until=None,
        )
        columns = [
            "frame_index",
            "as_of",
            "displacement_mm",
            "quality",
            "status",
            "candidate_at",
            "confirmed_at",
            "confirmed_now",
            "criteria_met",
            "consecutive_hits",
            "velocity_ratio",
            "increment_ratio",
            "segment_reset",
        ]
        with target.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
            writer.writeheader()
            for frame in trace["items"]:
                writer.writerow({column: frame.get(column) for column in columns})
        content_type = "text/csv; charset=utf-8"
        kind = "csv"

    content = target.read_bytes()
    artifact = Artifact(
        artifact_id=artifact_id,
        run_id=run_id,
        dataset_id=None,
        kind=kind,
        file_name=file_name,
        relative_path=file_name,
        content_type=content_type,
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        created_at=utcnow(),
    )
    session.add(artifact)
    add_audit(
        session,
        "artifact.exported",
        "artifact",
        artifact_id,
        {"run_id": run_id, "region_id": region_id, "format": format_name},
    )
    session.commit()
    return artifact, target


def get_artifact_file(
    session: Session,
    settings: Settings,
    artifact_id: str,
) -> tuple[Artifact, Path]:
    artifact = session.get(Artifact, artifact_id)
    if artifact is None:
        raise AppError(404, "ARTIFACT_NOT_FOUND", f"导出文件不存在：{artifact_id}")
    export_dir = settings.resolved_export_dir
    target = (export_dir / artifact.relative_path).resolve()
    if not target.is_relative_to(export_dir.resolve()) or not target.is_file():
        raise AppError(404, "ARTIFACT_NOT_FOUND", f"导出文件已丢失：{artifact_id}")
    return artifact, target
