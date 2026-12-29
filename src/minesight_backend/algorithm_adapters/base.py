from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..models import AnalysisRun  # noqa: F401

Runner = Callable[..., tuple[dict[str, Any], list[dict[str, Any]]]]
Validator = Callable[[dict[str, Any]], Any]


@dataclass(frozen=True)
class MethodSpec:
    method_id: str
    method_code: str
    frontend_method: str
    method_version: str
    display_name: str
    tag: str
    description: str
    frontend_description: str
    parameter_schema: dict[str, Any]
    frontend_parameter_schema: list[dict[str, Any]]
    default_parameters: dict[str, Any]
    frontend_default_parameters: dict[str, Any]
    algorithm_version: str
    is_enabled: bool
    availability_note: str | None = None
    compatibility_note: str | None = None
    runner: Runner | None = None
    validator: Validator | None = None
