from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..errors import AppError
from ..models import MethodDefinition
from . import frontend_compat, official_v012
from .base import MethodSpec

_METADATA = official_v012.metadata_by_id()
_BASELINE_META = _METADATA["baseline"]
_DUAL_META = _METADATA["dual"]

METHODS: dict[str, MethodSpec] = {
    _BASELINE_META["method_code"]: MethodSpec(
        method_id="baseline",
        method_code=_BASELINE_META["method_code"],
        frontend_method=_BASELINE_META["method"],
        method_version=_BASELINE_META["method_version"],
        display_name=_BASELINE_META["label"],
        tag=_BASELINE_META["tag"],
        description=_BASELINE_META["description"],
        frontend_description=_BASELINE_META["description"],
        parameter_schema={
            item["key"]: item for item in frontend_compat.BASELINE_SCHEMA
        },
        frontend_parameter_schema=frontend_compat.BASELINE_SCHEMA,
        default_parameters=dict(_BASELINE_META["default_params"]),
        frontend_default_parameters=dict(_BASELINE_META["default_params"]),
        algorithm_version=official_v012.ALGORITHM_VERSION,
        is_enabled=True,
        runner=official_v012.run_baseline,
        validator=official_v012.validate_baseline,
    ),
    _DUAL_META["method_code"]: MethodSpec(
        method_id="dual",
        method_code=_DUAL_META["method_code"],
        frontend_method=_DUAL_META["method"],
        method_version=_DUAL_META["method_version"],
        display_name=_DUAL_META["label"],
        tag=_DUAL_META["tag"],
        description=_DUAL_META["description"],
        frontend_description=_DUAL_META["description"],
        parameter_schema={
            item["key"]: item for item in frontend_compat.DUAL_SCHEMA
        },
        frontend_parameter_schema=frontend_compat.DUAL_SCHEMA,
        default_parameters=dict(_DUAL_META["default_params"]),
        frontend_default_parameters=dict(_DUAL_META["default_params"]),
        algorithm_version=official_v012.ALGORITHM_VERSION,
        is_enabled=True,
        runner=official_v012.run_dual,
        validator=official_v012.validate_dual,
    ),
}


def seed_method_definitions(session: Session) -> None:
    current_codes = {spec.method_code for spec in METHODS.values()}
    for spec in METHODS.values():
        existing = session.get(
            MethodDefinition,
            {
                "method_code": spec.method_code,
                "method_version": spec.method_version,
            },
        )
        if existing is None:
            session.add(
                MethodDefinition(
                    method_code=spec.method_code,
                    method_version=spec.method_version,
                    display_name=spec.display_name,
                    description=spec.description,
                    parameter_schema=spec.parameter_schema,
                    default_parameters=spec.default_parameters,
                    algorithm_version=spec.algorithm_version,
                    is_enabled=spec.is_enabled,
                    availability_note=spec.availability_note,
                )
            )
        else:
            existing.display_name = spec.display_name
            existing.description = spec.description
            existing.parameter_schema = spec.parameter_schema
            existing.default_parameters = spec.default_parameters
            existing.algorithm_version = spec.algorithm_version
            existing.is_enabled = spec.is_enabled
            existing.availability_note = spec.availability_note
    for row in session.scalars(select(MethodDefinition)):
        if row.method_code not in current_codes:
            row.is_enabled = False
            row.availability_note = "旧版方法定义，仅用于历史运行追溯，不再作为新运行方法。"
    session.commit()


def get_method_spec(
    method_code: str,
    method_version: str | None = None,
) -> MethodSpec:
    spec = METHODS.get(method_code)
    if spec is None:
        raise AppError(422, "METHOD_NOT_AVAILABLE", f"方法不存在：{method_code}")
    if method_version is not None and method_version != spec.method_version:
        raise AppError(
            422,
            "METHOD_NOT_AVAILABLE",
            f"方法 {method_code} 的可用版本为 {spec.method_version}，请求版本为 {method_version}",
        )
    if not spec.is_enabled or spec.runner is None:
        raise AppError(
            422,
            "METHOD_NOT_AVAILABLE",
            spec.availability_note or f"方法尚未启用：{method_code}",
        )
    return spec


def get_method_spec_by_frontend_id(
    method_id: str,
    method_version: str | None = None,
) -> MethodSpec:
    for spec in METHODS.values():
        if spec.method_id == method_id:
            return get_method_spec(spec.method_code, method_version)
    raise AppError(422, "METHOD_NOT_AVAILABLE", f"方法不存在：{method_id}")


def list_frontend_methods() -> list[MethodSpec]:
    return sorted(
        METHODS.values(),
        key=lambda item: (item.method_id != "baseline", item.method_id),
    )


def list_methods(session: Session, include_disabled: bool = False) -> list[MethodDefinition]:
    rows = list(
        session.scalars(
            select(MethodDefinition).order_by(
                MethodDefinition.is_enabled.desc(),
                MethodDefinition.method_code,
            )
        )
    )
    if include_disabled:
        return rows
    return [row for row in rows if row.is_enabled]
