from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class RunCreate(BaseModel):
    dataset_id: str | None = Field(default=None, min_length=1, max_length=64)
    import_id: str | None = Field(default=None, min_length=1, max_length=64)
    region_id: str | None = Field(default=None, min_length=1, max_length=64)
    method_code: str | None = Field(default=None, min_length=1, max_length=128)
    method_id: str | None = Field(default=None, min_length=1, max_length=64)
    method_version: str | None = Field(default=None, max_length=64)
    parameters: dict[str, Any] | None = None
    params: dict[str, Any] | None = None
    backend_parameters: dict[str, Any] | None = None
    as_of: datetime | None = None

    @field_validator("as_of")
    @classmethod
    def validate_as_of(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.utcoffset() is None:
            raise ValueError("as_of must include a time zone")
        return value

    @model_validator(mode="after")
    def validate_identifiers(self):
        if not (self.dataset_id or self.import_id):
            raise ValueError("dataset_id 或 import_id 至少提供一个")
        if not (self.method_code or self.method_id):
            raise ValueError("method_code 或 method_id 至少提供一个")
        return self


class MethodOut(BaseModel):
    method_code: str
    method_version: str
    display_name: str
    description: str
    parameter_schema: dict[str, Any]
    default_parameters: dict[str, Any]
    algorithm_version: str
    is_enabled: bool
    availability_note: str | None = None


class MethodsResponse(BaseModel):
    items: list[MethodOut]
    methods: list[dict[str, Any]] = Field(default_factory=list)


class ImportQualityOut(BaseModel):
    raw_rows: int
    valid_rows: int
    invalid_rows: int
    duplicate_rows: int
    regions: list[str]
    rows_by_region: dict[str, int]


class SourceInfoOut(BaseModel):
    file_name: str
    sha256: str


class ImportResponse(BaseModel):
    import_id: str
    dataset_id: str
    status: str
    source: SourceInfoOut
    quality: ImportQualityOut
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    file_name: str | None = None
    is_sample: bool = False
    columns: list[str] = Field(default_factory=list)
    region_order: list[str] = Field(default_factory=list)
    regions: dict[str, Any] = Field(default_factory=dict)
    all_rows: list[dict[str, Any]] = Field(default_factory=list)
    stats: dict[str, Any] = Field(default_factory=dict)


class DatasetOut(BaseModel):
    dataset_id: str
    name: str
    version_label: str
    status: str
    source_file_name: str
    source_sha256: str
    row_count: int
    valid_count: int
    invalid_count: int
    warning_count: int
    created_at: datetime
    frozen_at: datetime | None


class DatasetsResponse(BaseModel):
    items: list[DatasetOut]


class DatasetDetail(DatasetOut):
    quality_summary: dict[str, Any]


class RegionSummaryOut(BaseModel):
    region_id: str
    point_count: int
    valid_count: int
    invalid_count: int
    first_at: datetime
    last_at: datetime


class RegionsResponse(BaseModel):
    dataset_id: str
    items: list[RegionSummaryOut]


class ObservationOut(BaseModel):
    model_config = ConfigDict(extra="allow")

    observed_at: str
    displacement_mm: float | None
    quality: str
    source: str
    is_valid: bool
    invalid_reason: str | None


class ObservationsResponse(BaseModel):
    dataset_id: str
    region_id: str
    unit: str = "mm"
    down_positive: bool = True
    items: list[ObservationOut]


class RegionBriefOut(BaseModel):
    region_id: str
    status: Literal["no_change", "accelerating", "insufficient"]
    candidate_at: datetime | None
    confirmed_at: datetime | None


class RunOut(BaseModel):
    run_id: str
    import_id: str | None = None
    dataset_id: str
    method_code: str
    method_version: str
    parameters: dict[str, Any]
    as_of: datetime
    as_of_text: str
    algorithm_version: str
    status: str
    error_code: str | None
    error_message: str | None
    created_at: datetime
    completed_at: datetime | None
    region_summary: list[RegionBriefOut] = Field(default_factory=list)
    method_id: str | None = None
    method: str | None = None
    region_id: str | None = None
    source: str | None = None
    final_status: str | None = None
    candidate_index: int | None = None
    confirmed_index: int | None = None
    candidate_at: datetime | None = None
    confirmed_at: datetime | None = None
    failure_at: datetime | None = None
    interval: float | None = None
    generated_at: datetime | None = None
    params: dict[str, Any] | None = None
    compatibility_note: str | None = None
    error: dict[str, Any] | None = None


class RunsResponse(BaseModel):
    items: list[RunOut]
    total: int = 0


class RegionResultOut(BaseModel):
    schema_version: str
    run_id: str
    region_id: str
    source: str
    as_of: str
    status: Literal["no_change", "accelerating", "insufficient"]
    candidate_at: str | None
    confirmed_at: str | None
    failure_at: None
    interval: None
    reason: str
    method: str
    parameters: dict[str, Any]


class TraceFrameOut(BaseModel):
    model_config = ConfigDict(extra="allow")

    as_of: str
    displacement_mm: float | None = None
    quality: str = "ok"
    gap_min: float | None = None
    segment_reset: str | None = None
    status: str
    candidate_at: str | None = None
    confirmed_at: str | None = None
    confirmed_now: bool = False
    criteria_met: bool | None = None
    consecutive_hits: int = 0
    hit_duration_min: float | None = None
    velocity_ratio: float | None = None
    increment_ratio: float | None = None
    velocity_denominator_mm_min: float | None = None
    increment_denominator_mm: float | None = None
    windows: dict[str, Any] = Field(default_factory=dict)
    failed_checks: list[str] = Field(default_factory=list)
    frame_index: int


class TraceResponse(BaseModel):
    run_id: str
    region_id: str
    frame_count: int
    items: list[TraceFrameOut]


class ExportArtifactOut(BaseModel):
    artifact_id: str
    file_name: str
    content_type: str
    size_bytes: int
    sha256: str
    download_url: str


class ComparisonRegionOut(BaseModel):
    region_id: str
    left_status: str | None
    right_status: str | None
    left_candidate_at: datetime | None
    right_candidate_at: datetime | None
    left_confirmed_at: datetime | None
    right_confirmed_at: datetime | None
    note: str


class ComparisonRunOut(BaseModel):
    run_id: str
    dataset_id: str
    method_code: str
    method_version: str
    parameters: dict[str, Any]
    as_of: datetime


class ComparisonResponse(BaseModel):
    left: ComparisonRunOut
    right: ComparisonRunOut
    same_dataset: bool
    same_method: bool
    same_parameters: bool
    regions: list[ComparisonRegionOut]
