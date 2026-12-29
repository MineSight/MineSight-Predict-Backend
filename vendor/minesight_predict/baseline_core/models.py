"""项目内部数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .config import DerivedWindow


@dataclass
class RowRecord:
    """一条带可解析时间戳的规范化记录。"""

    row_number: int
    region_id: str
    timestamp_raw: str
    timestamp: datetime
    timestamp_iso: str
    timestamp_utc: str
    displacement_raw: str
    displacement: float | None
    quality_raw: str
    quality: str
    source: str
    is_valid: bool
    exclude_reason: str = ""
    segment_id: str | None = None
    is_segment_start: bool = False
    spike_suspect: bool = False

    @property
    def timestamp_text(self) -> str:
        return self.timestamp_iso


@dataclass
class Segment:
    """连续有效记录段。长缺口处断开，不跨段计算速度。"""

    segment_id: str
    rows: list[RowRecord]
    start: datetime
    end: datetime

    @property
    def point_count(self) -> int:
        return len(self.rows)

    @property
    def duration_minutes(self) -> float:
        return (self.end - self.start).total_seconds() / 60.0


@dataclass
class RegionSeries:
    """一个测区的全部记录、有效段与质检统计。"""

    region_id: str
    rows: list[RowRecord]
    segments: list[Segment]
    nominal_interval_minutes: float
    derived_window: DerivedWindow
    stats: dict[str, Any] = field(default_factory=dict)

    @property
    def source(self) -> str:
        values = sorted({row.source for row in self.rows if row.source and row.source != "unspecified"})
        if not values:
            values = sorted({row.source for row in self.rows if row.source})
        return ",".join(values) if values else "unspecified"

    @property
    def as_of(self) -> datetime | None:
        return self.rows[-1].timestamp if self.rows else None

    @property
    def effective_rows(self) -> list[RowRecord]:
        return [row for row in self.rows if row.is_valid]


@dataclass
class Dataset:
    """一次运行的数据集与质检结果。"""

    input_meta: dict[str, Any]
    regions: list[RegionSeries]
    rejected_rows: list[dict[str, Any]]
    qc: dict[str, Any]
    column_info: dict[str, Any] = field(default_factory=dict)
