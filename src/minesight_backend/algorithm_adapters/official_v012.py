from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[3]
VENDOR_DIR = PROJECT_ROOT / "vendor"
if str(VENDOR_DIR) not in sys.path:
    sys.path.insert(0, str(VENDOR_DIR))

from minesight_predict import algorithm_api  # noqa: E402

ALGORITHM_VERSION = algorithm_api.ALGORITHM_VERSION


def metadata_by_id() -> dict[str, dict[str, Any]]:
    return {
        item["method_id"]: item
        for item in algorithm_api.method_metadata()["methods"]
    }


def validate_baseline(parameters: dict[str, Any]) -> dict[str, Any]:
    return algorithm_api.validate_parameters("baseline", parameters)


def validate_dual(parameters: dict[str, Any]) -> dict[str, Any]:
    return algorithm_api.validate_parameters("dual", parameters)


def _points(items: list[Any]) -> list[algorithm_api.Point]:
    return [
        algorithm_api.Point(
            timestamp=datetime.fromisoformat(item.timestamp_text),
            displacement_mm=item.displacement_mm if item.is_valid else None,
            quality=item.quality,
        )
        for item in items
    ]


def _run(
    method_id: str,
    items: list[Any],
    *,
    import_id: str = "",
    region_id: str,
    source: str,
    run_id: str,
    parameters: dict[str, Any],
    as_of: datetime,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    return algorithm_api.run_algorithm(
        _points(items),
        method_id=method_id,
        params=parameters,
        run_id=run_id,
        import_id=import_id,
        region_id=region_id,
        source=source,
        as_of=as_of,
    )


def run_baseline(
    items: list[Any],
    *,
    import_id: str = "",
    region_id: str,
    source: str,
    run_id: str,
    parameters: dict[str, Any],
    as_of: datetime,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    return _run(
        "baseline",
        items,
        import_id=import_id,
        region_id=region_id,
        source=source,
        run_id=run_id,
        parameters=parameters,
        as_of=as_of,
    )


def run_dual(
    items: list[Any],
    *,
    import_id: str = "",
    region_id: str,
    source: str,
    run_id: str,
    parameters: dict[str, Any],
    as_of: datetime,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    return _run(
        "dual",
        items,
        import_id=import_id,
        region_id=region_id,
        source=source,
        run_id=run_id,
        parameters=parameters,
        as_of=as_of,
    )
