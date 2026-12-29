from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ImportBatch(Base):
    __tablename__ = "import_batch"

    import_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    raw_file_path: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    valid_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    invalid_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    quality_summary: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    datasets: Mapped[list[Dataset]] = relationship(
        secondary="dataset_batch", back_populates="import_batches"
    )


class Dataset(Base):
    __tablename__ = "dataset"
    __table_args__ = (
        CheckConstraint("status IN ('draft', 'frozen', 'retired')", name="ck_dataset_status"),
    )

    dataset_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    version_label: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    source_file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    raw_file_path: Mapped[str] = mapped_column(String(500), nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False)
    valid_count: Mapped[int] = mapped_column(Integer, nullable=False)
    invalid_count: Mapped[int] = mapped_column(Integer, nullable=False)
    warning_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    quality_summary: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    frozen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    import_batches: Mapped[list[ImportBatch]] = relationship(
        secondary="dataset_batch", back_populates="datasets"
    )
    observations: Mapped[list[Observation]] = relationship(
        back_populates="dataset", cascade="all, delete-orphan"
    )
    runs: Mapped[list[AnalysisRun]] = relationship(back_populates="dataset")


class DatasetBatch(Base):
    __tablename__ = "dataset_batch"

    dataset_id: Mapped[str] = mapped_column(
        ForeignKey("dataset.dataset_id", ondelete="CASCADE"), primary_key=True
    )
    import_id: Mapped[str] = mapped_column(
        ForeignKey("import_batch.import_id", ondelete="CASCADE"), primary_key=True
    )


class Observation(Base):
    __tablename__ = "observation"
    __table_args__ = (
        UniqueConstraint("dataset_id", "region_id", "observed_at_utc", name="uq_observation_point"),
        Index("ix_observation_series", "dataset_id", "region_id", "observed_at_utc"),
    )

    observation_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dataset_id: Mapped[str] = mapped_column(
        ForeignKey("dataset.dataset_id", ondelete="CASCADE"), nullable=False
    )
    region_id: Mapped[str] = mapped_column(String(64), nullable=False)
    observed_at_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    timestamp_text: Mapped[str] = mapped_column(String(64), nullable=False)
    tz_offset_min: Mapped[int] = mapped_column(Integer, nullable=False)
    raw_displacement_text: Mapped[str | None] = mapped_column(String(128), nullable=True)
    displacement_mm: Mapped[float | None] = mapped_column(Float, nullable=True)
    quality: Mapped[str] = mapped_column(String(64), nullable=False)
    source: Mapped[str] = mapped_column(String(128), nullable=False)
    is_valid: Mapped[bool] = mapped_column(Boolean, nullable=False)
    invalid_reason: Mapped[str | None] = mapped_column(String(128), nullable=True)
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    raw_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    dataset: Mapped[Dataset] = relationship(back_populates="observations")


class MethodDefinition(Base):
    __tablename__ = "method_definition"

    method_code: Mapped[str] = mapped_column(String(128), primary_key=True)
    method_version: Mapped[str] = mapped_column(String(64), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    parameter_schema: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    default_parameters: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    algorithm_version: Mapped[str] = mapped_column(String(64), nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    availability_note: Mapped[str | None] = mapped_column(Text, nullable=True)


class AnalysisRun(Base):
    __tablename__ = "analysis_run"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed')",
            name="ck_analysis_run_status",
        ),
    )

    run_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    dataset_id: Mapped[str] = mapped_column(
        ForeignKey("dataset.dataset_id"), nullable=False, index=True
    )
    method_code: Mapped[str] = mapped_column(String(128), nullable=False)
    method_version: Mapped[str] = mapped_column(String(64), nullable=False)
    method_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    scope_region_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    parameters: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    frontend_params: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    compatibility_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    as_of_text: Mapped[str] = mapped_column(String(64), nullable=False)
    algorithm_version: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    dataset: Mapped[Dataset] = relationship(back_populates="runs")
    region_results: Mapped[list[RegionResult]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )
    trace_frames: Mapped[list[TraceFrame]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )


class RegionResult(Base):
    __tablename__ = "region_result"
    __table_args__ = (
        CheckConstraint(
            "status IN ('no_change', 'accelerating', 'insufficient')",
            name="ck_region_result_status",
        ),
    )

    run_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_run.run_id", ondelete="CASCADE"), primary_key=True
    )
    region_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    schema_version: Mapped[str] = mapped_column(String(32), nullable=False)
    source: Mapped[str] = mapped_column(String(128), nullable=False)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    candidate_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failure_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    interval: Mapped[float | None] = mapped_column(Float, nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    method: Mapped[str] = mapped_column(String(255), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)

    run: Mapped[AnalysisRun] = relationship(back_populates="region_results")


class TraceFrame(Base):
    __tablename__ = "trace_frame"
    __table_args__ = (
        Index("ix_trace_lookup", "run_id", "region_id", "frame_index"),
    )

    run_id: Mapped[str] = mapped_column(
        ForeignKey("analysis_run.run_id", ondelete="CASCADE"), primary_key=True
    )
    region_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    frame_index: Mapped[int] = mapped_column(Integer, primary_key=True)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    displacement_mm: Mapped[float | None] = mapped_column(Float, nullable=True)
    quality: Mapped[str] = mapped_column(String(64), nullable=False)
    gap_min: Mapped[float | None] = mapped_column(Float, nullable=True)
    segment_reset: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    candidate_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmed_now: Mapped[bool] = mapped_column(Boolean, nullable=False)
    criteria_met: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    consecutive_hits: Mapped[int] = mapped_column(Integer, nullable=False)
    hit_duration_min: Mapped[float | None] = mapped_column(Float, nullable=True)
    velocity_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    increment_ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    velocity_denominator_mm_min: Mapped[float | None] = mapped_column(Float, nullable=True)
    increment_denominator_mm: Mapped[float | None] = mapped_column(Float, nullable=True)
    windows: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    failed_checks: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)

    run: Mapped[AnalysisRun] = relationship(back_populates="trace_frames")


class Artifact(Base):
    __tablename__ = "artifact"

    artifact_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str | None] = mapped_column(
        ForeignKey("analysis_run.run_id", ondelete="SET NULL"), nullable=True
    )
    dataset_id: Mapped[str | None] = mapped_column(
        ForeignKey("dataset.dataset_id", ondelete="SET NULL"), nullable=True
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    relative_path: Mapped[str] = mapped_column(String(500), nullable=False)
    content_type: Mapped[str] = mapped_column(String(128), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class AuditEvent(Base):
    __tablename__ = "audit_event"

    event_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
