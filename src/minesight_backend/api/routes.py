from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..algorithm_adapters import frontend_compat
from ..algorithm_adapters.registry import (
    get_method_spec_by_frontend_id,
    list_frontend_methods,
    list_methods,
)
from ..errors import AppError
from ..schemas import (
    ComparisonResponse,
    DatasetDetail,
    DatasetsResponse,
    ImportResponse,
    MethodsResponse,
    ObservationsResponse,
    RegionResultOut,
    RegionsResponse,
    RunCreate,
    RunOut,
    RunsResponse,
    TraceResponse,
)
from ..services import (
    build_result_at_as_of,
    compare_runs,
    compare_runs_frontend,
    comparison_markdown,
    create_export,
    create_run,
    dataset_regions,
    export_all_regions_json,
    frontend_dataset_payload,
    frontend_qc_payload,
    frontend_rows_payload,
    frontend_trace,
    get_artifact_file,
    get_dataset,
    get_region_result,
    get_run,
    get_trace,
    import_csv,
    import_sample_csv,
    list_datasets,
    list_runs,
    query_observations,
    serialize_dataset,
    serialize_run,
)
from ..settings import Settings
from .dependencies import get_app_settings, get_db

router = APIRouter()


def _require_timezone(value: datetime | None, name: str) -> datetime | None:
    if value is not None and value.utcoffset() is None:
        raise AppError(
            422,
            "AS_OF_INVALID",
            f"{name} 必须包含时区",
            {"parameter": name},
        )
    return value


@router.get("/healthz")
def health(request: Request, session: Session = Depends(get_db)) -> dict[str, str]:
    session.execute(text("SELECT 1"))
    settings: Settings = request.app.state.settings
    return {
        "status": "ok",
        "service": "minesight-backend",
        "version": settings.app_version,
        "database": "ok",
    }


@router.get("/api/v1/meta")
def meta(request: Request) -> dict[str, object]:
    settings: Settings = request.app.state.settings
    return {
        "api_version": "v1",
        "schema_version": "predict.v1",
        "software_version": settings.app_version,
        "capabilities": {
            "import_csv": True,
            "sample_dataset": True,
            "comparisons": True,
            "export_json": True,
            "export_comparison_md": True,
            "async_runs": False,
            "runs": True,
            "trace": True,
        },
        "limits": {"max_upload_mb": settings.max_upload_mb},
        "compatibility": {
            "frontend_contract": "v1",
            "algorithm_version": "algorithm-adapter-0.1.2",
            "baseline_method": "enabled-baseline-0.1.0",
            "dual_method": "enabled-dual-0.1.2",
        },
    }


@router.get("/api/v1/modules")
def modules() -> dict[str, object]:
    return {
        "modules": [
            {
                "id": "deformation_review",
                "label": "围岩变形时序分析",
                "available": True,
            },
            {
                "id": "evidence_agent",
                "label": "证据核查",
                "available": False,
                "reason": "接口与算法尚未提供",
            },
            {
                "id": "vehicle_retest",
                "label": "小车复测",
                "available": False,
                "reason": "车辆与任务接口尚未提供",
            },
            {
                "id": "detection_enhancement",
                "label": "检测与增强",
                "available": False,
                "reason": "检测模型接口尚未提供",
            },
            {
                "id": "geometric_retest",
                "label": "几何复测",
                "available": False,
                "reason": "测绘数据接口尚未提供",
            },
        ]
    }


@router.get("/api/v1/methods", response_model=MethodsResponse)
def methods(
    include_disabled: bool = Query(default=False),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    rows = list_methods(session, include_disabled=True)
    enabled_rows = rows if include_disabled else [row for row in rows if row.is_enabled]
    specs = {spec.method_id: spec for spec in list_frontend_methods()}
    return {
        "items": [
            {
                "method_code": row.method_code,
                "method_version": row.method_version,
                "display_name": row.display_name,
                "description": row.description,
                "parameter_schema": row.parameter_schema,
                "default_parameters": row.default_parameters,
                "algorithm_version": row.algorithm_version,
                "is_enabled": row.is_enabled,
                "availability_note": row.availability_note,
            }
            for row in enabled_rows
        ],
        "methods": [
            {
                "method_id": spec.method_id,
                "method": spec.frontend_method,
                "method_code": spec.method_code,
                "method_version": spec.method_version,
                "label": spec.display_name,
                "tag": spec.tag,
                "description": spec.frontend_description,
                "algorithm_version": spec.algorithm_version,
                "default_params": spec.frontend_default_parameters,
                "param_schema": [
                    {
                        **field,
                        "integer": field.get("integer", False),
                    }
                    for field in spec.frontend_parameter_schema
                ],
                "is_enabled": spec.is_enabled,
                "available": spec.is_enabled,
                "availability_note": spec.availability_note,
                "compatibility_note": spec.compatibility_note,
            }
            for method_id, spec in sorted(specs.items())
        ],
    }


@router.post("/api/v1/methods/{method_id}/validate")
def validate_method_parameters(
    method_id: str,
    body: dict[str, object],
) -> dict[str, object]:
    params = body.get("params", body)
    if not isinstance(params, dict):
        raise AppError(422, "PARAMETER_INVALID", "params 必须是对象")
    try:
        spec = get_method_spec_by_frontend_id(method_id)
        assert spec.validator is not None
        mapped_params = frontend_compat.validate_frontend_params(method_id, params)
        validated = spec.validator(mapped_params)
        return {
            "valid": True,
            "executable": True,
            "method_id": method_id,
            "params": validated,
            "backend_parameters": validated,
        }
    except (TypeError, ValueError) as exc:
        raise AppError(422, "PARAMETER_INVALID", f"参数未通过校验：{exc}") from exc


@router.post("/api/v1/imports", response_model=ImportResponse, status_code=201)
async def imports(
    file: UploadFile = File(...),
    name: str | None = Form(default=None),
    version_label: str | None = Form(default=None),
    freeze: bool = Form(default=True),
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, object]:
    content = await file.read(settings.max_upload_mb * 1024 * 1024 + 1)
    created = import_csv(
        session,
        settings,
        file_name=file.filename or "upload.csv",
        content=content,
        name=name,
        version_label=version_label,
        freeze=freeze,
    )
    return frontend_dataset_payload(session, created["import_id"], is_sample=False)


@router.post("/api/v1/imports/sample", response_model=ImportResponse, status_code=201)
def import_sample(
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, object]:
    return import_sample_csv(session, settings)


@router.get("/api/v1/imports/{import_id}", response_model=ImportResponse)
def import_detail(
    import_id: str,
    session: Session = Depends(get_db),
) -> dict[str, object]:
    return frontend_dataset_payload(session, import_id)


@router.get("/api/v1/imports/{import_id}/regions")
def import_regions(
    import_id: str,
    session: Session = Depends(get_db),
) -> dict[str, object]:
    payload = frontend_dataset_payload(session, import_id)
    return {
        "import_id": import_id,
        "region_order": payload["region_order"],
        "regions": {
            region_id: {
                "id": region_id,
                "stats": region["stats"],
                "gaps": region["gaps"],
                "absentTimeJumps": region["absentTimeJumps"],
            }
            for region_id, region in payload["regions"].items()
        },
    }


@router.get("/api/v1/imports/{import_id}/qc")
def import_qc(
    import_id: str,
    session: Session = Depends(get_db),
) -> dict[str, object]:
    return frontend_qc_payload(session, import_id)


@router.get("/api/v1/imports/{import_id}/rows")
def import_rows(
    import_id: str,
    region_id: str | None = Query(default=None),
    from_at: datetime | None = Query(default=None, alias="from"),
    to_at: datetime | None = Query(default=None, alias="to"),
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    from_at = _require_timezone(from_at, "from")
    to_at = _require_timezone(to_at, "to")
    return frontend_rows_payload(
        session,
        import_id,
        region_id=region_id,
        from_at=from_at,
        to_at=to_at,
        limit=limit,
        offset=offset,
    )


@router.get("/api/v1/datasets", response_model=DatasetsResponse)
def datasets(session: Session = Depends(get_db)) -> dict[str, object]:
    return {"items": [serialize_dataset(row) for row in list_datasets(session)]}


@router.get("/api/v1/datasets/{dataset_id}", response_model=DatasetDetail)
def dataset_detail(
    dataset_id: str,
    session: Session = Depends(get_db),
) -> dict[str, object]:
    return serialize_dataset(get_dataset(session, dataset_id), detail=True)


@router.get("/api/v1/datasets/{dataset_id}/regions", response_model=RegionsResponse)
def regions(
    dataset_id: str,
    session: Session = Depends(get_db),
) -> dict[str, object]:
    return {"dataset_id": dataset_id, "items": dataset_regions(session, dataset_id)}


@router.get(
    "/api/v1/datasets/{dataset_id}/regions/{region_id}/observations",
    response_model=ObservationsResponse,
)
def observations(
    dataset_id: str,
    region_id: str,
    from_at: datetime | None = Query(default=None, alias="from"),
    to_at: datetime | None = Query(default=None, alias="to"),
    include_invalid: bool = Query(default=True),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    from_at = _require_timezone(from_at, "from")
    to_at = _require_timezone(to_at, "to")
    items = query_observations(
        session,
        dataset_id=dataset_id,
        region_id=region_id,
        from_at=from_at,
        to_at=to_at,
        include_invalid=include_invalid,
    )
    return {
        "dataset_id": dataset_id,
        "region_id": region_id,
        "unit": "mm",
        "down_positive": True,
        "items": items,
    }


@router.post("/api/v1/runs", response_model=RunOut, status_code=201)
def runs_create(
    payload: RunCreate,
    session: Session = Depends(get_db),
) -> dict[str, object]:
    return create_run(session, payload)


@router.get("/api/v1/runs", response_model=RunsResponse)
def runs_list(
    dataset_id: str | None = Query(default=None),
    method_code: str | None = Query(default=None),
    import_id: str | None = Query(default=None),
    region_id: str | None = Query(default=None),
    method_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    items = list_runs(
        session,
        dataset_id=dataset_id,
        method_code=method_code,
        import_id=import_id,
        region_id=region_id,
        method_id=method_id,
        limit=limit,
    )
    return {
        "items": items,
        "total": len(items),
    }


@router.get("/api/v1/runs/{run_id}", response_model=RunOut)
def run_detail(run_id: str, session: Session = Depends(get_db)) -> dict[str, object]:
    return serialize_run(get_run(session, run_id), session)


@router.get(
    "/api/v1/runs/{run_id}/regions/{region_id}",
    response_model=RegionResultOut,
)
def run_region(
    run_id: str,
    region_id: str,
    session: Session = Depends(get_db),
) -> dict[str, object]:
    return get_region_result(session, run_id, region_id)


@router.get(
    "/api/v1/runs/{run_id}/regions/{region_id}/trace",
    response_model=TraceResponse,
)
def run_trace(
    run_id: str,
    region_id: str,
    from_index: int | None = Query(default=None, ge=1),
    to_index: int | None = Query(default=None, ge=1),
    until: datetime | None = Query(default=None),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    until = _require_timezone(until, "until")
    if from_index is not None and to_index is not None and from_index > to_index:
        raise AppError(422, "VALIDATION_ERROR", "from_index 不能大于 to_index")
    return get_trace(
        session,
        run_id=run_id,
        region_id=region_id,
        from_index=from_index,
        to_index=to_index,
        until=until,
    )


@router.get("/api/v1/runs/{run_id}/trace")
def run_trace_frontend(
    run_id: str,
    session: Session = Depends(get_db),
) -> dict[str, object]:
    return frontend_trace(session, run_id)


@router.get("/api/v1/comparisons", response_model=ComparisonResponse)
def comparisons(
    left_run_id: str = Query(...),
    right_run_id: str = Query(...),
    session: Session = Depends(get_db),
) -> dict[str, object]:
    return compare_runs(session, left_run_id, right_run_id)


@router.post("/api/v1/comparisons")
def comparisons_post(
    body: dict[str, str],
    session: Session = Depends(get_db),
) -> dict[str, object]:
    a_run_id = body.get("a_run_id")
    b_run_id = body.get("b_run_id")
    if not a_run_id or not b_run_id:
        raise AppError(
            422,
            "VALIDATION_ERROR",
            "a_run_id 和 b_run_id 均为必填",
        )
    return compare_runs_frontend(session, a_run_id, b_run_id)


@router.get("/api/v1/export")
def export_frontend(
    export_type: Literal["run_json", "comparison_md", "run_json_all"] = Query(
        alias="type"
    ),
    run_id: str | None = Query(default=None),
    as_of: datetime | None = Query(default=None),
    a_run_id: str | None = Query(default=None),
    b_run_id: str | None = Query(default=None),
    import_id: str | None = Query(default=None),
    session: Session = Depends(get_db),
) -> Response:
    as_of = _require_timezone(as_of, "as_of")
    if export_type == "run_json":
        if not run_id:
            raise AppError(422, "VALIDATION_ERROR", "run_json 导出需要 run_id")
        payload = build_result_at_as_of(session, run_id, as_of)
        return JSONResponse(content=payload)
    if export_type == "comparison_md":
        if not a_run_id or not b_run_id:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                "comparison_md 导出需要 a_run_id 和 b_run_id",
            )
        return Response(
            content=comparison_markdown(session, a_run_id, b_run_id),
            media_type="text/markdown; charset=utf-8",
        )
    payload = export_all_regions_json(session, import_id)
    return JSONResponse(content=payload)


@router.get(
    "/api/v1/runs/{run_id}/regions/{region_id}/export",
    responses={
        200: {
            "content": {
                "application/json": {},
                "text/csv": {},
            }
        }
    },
)
def export_region(
    run_id: str,
    region_id: str,
    format: Literal["json", "csv"] = Query(default="json"),
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> FileResponse:
    artifact, path = create_export(
        session,
        settings,
        run_id=run_id,
        region_id=region_id,
        format_name=format,
    )
    return FileResponse(
        path,
        filename=artifact.file_name,
        media_type=artifact.content_type,
        headers={
            "X-Artifact-ID": artifact.artifact_id,
            "X-Content-SHA256": artifact.sha256,
        },
    )


@router.get("/api/v1/artifacts/{artifact_id}/download")
def download_artifact(
    artifact_id: str,
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
) -> FileResponse:
    artifact, path = get_artifact_file(session, settings, artifact_id)
    return FileResponse(
        path,
        filename=artifact.file_name,
        media_type=artifact.content_type,
        headers={"X-Content-SHA256": artifact.sha256},
    )
