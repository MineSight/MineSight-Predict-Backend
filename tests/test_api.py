from __future__ import annotations

import json

from conftest import SAMPLE_CSV, create_sample_run, import_sample
from fastapi.testclient import TestClient


def test_health_and_method_registry(client: TestClient) -> None:
    health = client.get("/healthz")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert health.headers["X-Request-ID"].startswith("req_")

    methods = client.get("/api/v1/methods")
    assert methods.status_code == 200
    items = methods.json()["items"]
    assert {item["method_code"] for item in items} == {
        "sliding_window_rate_baseline",
        "velocity_increment_persistence",
    }
    assert all(item["is_enabled"] is True for item in items)

    all_methods = client.get("/api/v1/methods", params={"include_disabled": "true"})
    by_code = {item["method_code"]: item for item in all_methods.json()["items"]}
    assert by_code["sliding_window_rate_baseline"]["is_enabled"] is True
    assert by_code["velocity_increment_persistence"]["is_enabled"] is True


def test_import_dataset_and_query_observations(client: TestClient) -> None:
    imported = import_sample(client)
    assert imported["status"] == "frozen"
    assert imported["quality"]["raw_rows"] == 305
    assert imported["quality"]["valid_rows"] == 284
    assert imported["quality"]["invalid_rows"] == 21
    assert imported["quality"]["regions"] == ["A", "B", "C", "D", "E"]

    dataset_id = imported["dataset_id"]
    detail = client.get(f"/api/v1/datasets/{dataset_id}")
    assert detail.status_code == 200
    assert detail.json()["quality_summary"]["rows_by_region"]["E"] == 61

    regions = client.get(f"/api/v1/datasets/{dataset_id}/regions")
    assert regions.status_code == 200
    e_region = next(item for item in regions.json()["items"] if item["region_id"] == "E")
    assert e_region["point_count"] == 61
    assert e_region["invalid_count"] == 21

    e_observations = client.get(
        f"/api/v1/datasets/{dataset_id}/regions/E/observations"
    )
    assert e_observations.status_code == 200
    items = e_observations.json()["items"]
    assert len(items) == 61
    invalid = [item for item in items if not item["is_valid"]]
    assert len(invalid) == 21
    assert all(item["displacement_mm"] is None for item in invalid)
    assert all(item["invalid_reason"] == "quality_not_ok" for item in invalid)

    valid_only = client.get(
        f"/api/v1/datasets/{dataset_id}/regions/E/observations",
        params={"include_invalid": "false"},
    )
    assert len(valid_only.json()["items"]) == 40


def test_duplicate_and_invalid_imports(client: TestClient) -> None:
    import_sample(client)
    with SAMPLE_CSV.open("rb") as handle:
        duplicate = client.post(
            "/api/v1/imports",
            files={"file": ("series.csv", handle, "text/csv")},
        )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "IMPORT_ALREADY_EXISTS"

    bad_csv = (
        "region_id,timestamp,quality,source\n"
        "A,2026-01-01T00:00:00+08:00,ok,simulation\n"
    ).encode()
    invalid = client.post(
        "/api/v1/imports",
        files={"file": ("bad.csv", bad_csv, "text/csv")},
    )
    assert invalid.status_code == 400
    assert invalid.json()["error"]["code"] == "CSV_MISSING_COLUMN"


def test_csv_time_and_quality_rules(client: TestClient) -> None:
    duplicate_time = (
        "region_id,timestamp,displacement_mm,quality,source\n"
        "A,2026-01-01T00:00:00+08:00,0.0,ok,simulation\n"
        "A,2026-01-01T00:00:00+08:00,0.1,ok,simulation\n"
    ).encode()
    duplicate = client.post(
        "/api/v1/imports",
        files={"file": ("duplicate.csv", duplicate_time, "text/csv")},
    )
    assert duplicate.status_code == 400
    assert duplicate.json()["error"]["code"] == "CSV_DUPLICATE_TIMESTAMP"

    no_timezone = (
        "region_id,timestamp,displacement_mm,quality,source\n"
        "A,2026-01-01T00:00:00,0.0,ok,simulation\n"
    ).encode()
    missing_zone = client.post(
        "/api/v1/imports",
        files={"file": ("no-zone.csv", no_timezone, "text/csv")},
    )
    assert missing_zone.status_code == 400
    assert missing_zone.json()["error"]["code"] == "CSV_INVALID_TIMESTAMP"

    invalid_quality = (
        "region_id,timestamp,displacement_mm,quality,source\n"
        "A,2026-01-01T00:00:00+08:00,0.2,unknown,simulation\n"
        "A,2026-01-01T00:01:00+08:00,,ok,simulation\n"
        "A,2026-01-01T00:02:00+08:00,0.3,ok,simulation\n"
    ).encode()
    imported = client.post(
        "/api/v1/imports",
        files={"file": ("quality.csv", invalid_quality, "text/csv")},
    )
    assert imported.status_code == 201
    body = imported.json()
    assert body["quality"]["valid_rows"] == 1
    assert body["quality"]["invalid_rows"] == 2
    observations = client.get(
        f"/api/v1/datasets/{body['dataset_id']}/regions/A/observations"
    ).json()["items"]
    assert [item["invalid_reason"] for item in observations] == [
        "quality_not_ok",
        "invalid_displacement",
        None,
    ]
    assert observations[0]["displacement_mm"] is None
    assert observations[1]["displacement_mm"] is None


def test_run_result_trace_replay_and_determinism(client: TestClient) -> None:
    dataset_id = import_sample(client)["dataset_id"]
    first = create_sample_run(client, dataset_id)
    assert first["status"] == "succeeded"
    statuses = {item["region_id"]: item["status"] for item in first["region_summary"]}
    assert statuses == {
        "A": "no_change",
        "B": "no_change",
        "C": "accelerating",
        "D": "no_change",
        "E": "insufficient",
    }

    run_id = first["run_id"]
    region_c = client.get(f"/api/v1/runs/{run_id}/regions/C")
    assert region_c.status_code == 200
    result_c = region_c.json()
    assert result_c["candidate_at"] == "2026-01-01T00:30:00+08:00"
    assert result_c["confirmed_at"] == "2026-01-01T00:37:00+08:00"
    assert result_c["failure_at"] is None
    assert result_c["interval"] is None

    trace = client.get(f"/api/v1/runs/{run_id}/regions/C/trace")
    assert trace.status_code == 200
    trace_data = trace.json()
    assert trace_data["frame_count"] == 61
    assert len(trace_data["items"]) == 61
    confirmation = next(item for item in trace_data["items"] if item["confirmed_now"])
    assert confirmation["frame_index"] == 38
    assert confirmation["windows"]
    sliced_trace = client.get(
        f"/api/v1/runs/{run_id}/regions/C/trace",
        params={"from_index": 35, "to_index": 38},
    ).json()["items"]
    assert [item["frame_index"] for item in sliced_trace] == [35, 36, 37, 38]

    cutoff = create_sample_run(
        client,
        dataset_id,
        as_of="2026-01-01T00:36:00+08:00",
    )
    cutoff_result = client.get(f"/api/v1/runs/{cutoff['run_id']}/regions/C").json()
    assert cutoff_result["candidate_at"] is None
    assert cutoff_result["confirmed_at"] is None
    assert cutoff_result["as_of"] == "2026-01-01T00:36:00+08:00"
    assert cutoff_result["parameters"]["first_pass_at"] == "2026-01-01T00:35:00+08:00"
    cutoff_trace = client.get(f"/api/v1/runs/{cutoff['run_id']}/regions/C/trace").json()
    assert len(cutoff_trace["items"]) == 37
    assert all(item["as_of"] <= "2026-01-01T00:36:00+08:00" for item in cutoff_trace["items"])

    second = create_sample_run(client, dataset_id)
    second_trace = client.get(
        f"/api/v1/runs/{second['run_id']}/regions/C/trace"
    ).json()["items"]
    assert trace_data["items"] == second_trace
    second_result = client.get(f"/api/v1/runs/{second['run_id']}/regions/C").json()
    for key in (
        "status",
        "candidate_at",
        "confirmed_at",
        "failure_at",
        "interval",
        "reason",
        "method",
        "parameters",
    ):
        assert result_c[key] == second_result[key]

    comparison = client.get(
        "/api/v1/comparisons",
        params={"left_run_id": run_id, "right_run_id": second["run_id"]},
    )
    assert comparison.status_code == 200
    assert comparison.json()["same_dataset"] is True
    assert comparison.json()["same_parameters"] is True


def test_export_json_and_csv(client: TestClient) -> None:
    dataset_id = import_sample(client)["dataset_id"]
    run_id = create_sample_run(client, dataset_id)["run_id"]

    exported_json = client.get(
        f"/api/v1/runs/{run_id}/regions/C/export",
        params={"format": "json"},
    )
    assert exported_json.status_code == 200
    assert exported_json.headers["x-artifact-id"].startswith("art_")
    parsed = json.loads(exported_json.content.decode("utf-8"))
    assert parsed["schema_version"] == "predict.v1"
    assert parsed["region_id"] == "C"

    exported_csv = client.get(
        f"/api/v1/runs/{run_id}/regions/C/export",
        params={"format": "csv"},
    )
    assert exported_csv.status_code == 200
    assert exported_csv.text.lstrip("\ufeff").startswith("frame_index,as_of,displacement_mm")
    assert len(exported_csv.text.splitlines()) == 62


def test_method_and_missing_resource_errors(client: TestClient) -> None:
    dataset_id = import_sample(client)["dataset_id"]
    unavailable = client.post(
        "/api/v1/runs",
        json={
            "dataset_id": dataset_id,
            "method_code": "unknown_method",
            "parameters": {},
        },
    )
    assert unavailable.status_code == 422
    assert unavailable.json()["error"]["code"] == "METHOD_NOT_AVAILABLE"

    bad_parameters = client.post(
        "/api/v1/runs",
        json={
            "dataset_id": dataset_id,
            "method_code": "velocity_increment_persistence",
            "method_version": "dual-0.1.2",
            "parameters": {"confirm_points": 1},
        },
    )
    assert bad_parameters.status_code == 422
    assert bad_parameters.json()["error"]["code"] == "PARAMETER_INVALID"

    missing = client.get("/api/v1/datasets/ds_missing")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "DATASET_NOT_FOUND"

    schema = client.get("/openapi.json")
    assert schema.status_code == 200
    assert "/api/v1/imports" in schema.json()["paths"]


def test_draft_dataset_cannot_run(client: TestClient) -> None:
    with SAMPLE_CSV.open("rb") as handle:
        imported = client.post(
            "/api/v1/imports",
            files={"file": ("draft.csv", handle, "text/csv")},
            data={"freeze": "false"},
        )
    assert imported.status_code == 201
    assert imported.json()["status"] == "draft"
    response = client.post(
        "/api/v1/runs",
        json={
            "dataset_id": imported.json()["dataset_id"],
            "method_code": "velocity_increment_persistence",
            "method_version": "dual-0.1.2",
            "parameters": {},
        },
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "DATASET_NOT_FROZEN"
