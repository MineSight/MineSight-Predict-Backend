from __future__ import annotations

import re

from fastapi.testclient import TestClient


def load_frontend_sample(client: TestClient) -> dict:
    response = client.post("/api/v1/imports/sample")
    assert response.status_code == 201, response.text
    return response.json()


def create_frontend_run(
    client: TestClient,
    import_id: str,
    *,
    region_id: str = "C",
    params: dict | None = None,
) -> dict:
    response = client.post(
        "/api/v1/runs",
        json={
            "import_id": import_id,
            "region_id": region_id,
            "method_id": "dual",
            "params": params or {},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_frontend_meta_and_method_contract(client: TestClient) -> None:
    meta = client.get("/api/v1/meta")
    assert meta.status_code == 200
    assert meta.json()["capabilities"]["sample_dataset"] is True
    assert meta.json()["capabilities"]["async_runs"] is False
    assert meta.json()["limits"]["max_upload_mb"] == 10
    assert meta.json()["compatibility"]["algorithm_version"] == "algorithm-adapter-0.1.2"

    methods = client.get("/api/v1/methods").json()
    by_id = {item["method_id"]: item for item in methods["methods"]}
    assert set(by_id) == {"baseline", "dual"}
    assert by_id["baseline"]["is_enabled"] is True
    assert by_id["dual"]["is_enabled"] is True
    assert by_id["dual"]["default_params"]["persistence"] == 3
    assert by_id["dual"]["method_version"] == "dual-0.1.2"
    assert by_id["baseline"]["method_version"] == "baseline-0.1.0"
    assert {item["key"] for item in by_id["dual"]["param_schema"]} >= {
        "shortWindowMinutes",
        "incrementWindowMinutes",
        "minCoverage",
        "persistence",
        "maxGapMinutes",
    }
    assert by_id["baseline"]["default_params"] == {
        "windowMinutes": 6,
        "baselineMinutes": 14,
        "guardMinutes": 3,
        "minWindowSamples": 4,
        "minBaselineSamples": 5,
        "rateRatioThreshold": 1.6,
        "minAbsRateIncrease": 0.03,
        "rateFloorMmMin": 0.02,
        "persistence": 3,
    }
    for method in by_id.values():
        for field in method["param_schema"]:
            assert {"key", "label", "unit", "min", "max", "step", "integer"} <= set(field)
            assert isinstance(field["integer"], bool)

    modules = client.get("/api/v1/modules").json()["modules"]
    assert next(item for item in modules if item["id"] == "deformation_review")["available"]

    validation = client.post(
        "/api/v1/methods/dual/validate",
        json={"params": {"persistence": 3}},
    )
    assert validation.status_code == 200
    assert validation.json()["valid"] is True
    assert validation.json()["executable"] is True

    legacy_validation = client.post(
        "/api/v1/methods/dual/validate",
        json={
            "params": {
                "referenceWindowMinutes": 12,
                "minShortSamples": 5,
                "minReferenceSamples": 8,
                "epsilon": 0.03,
                "lagMinutes": 0,
            }
        },
    )
    assert legacy_validation.status_code == 200
    mapped = legacy_validation.json()["params"]
    assert mapped["incrementWindowMinutes"] == 12
    assert mapped["minVelocitySamples"] == 5
    assert mapped["minIncrementSamples"] == 8
    assert mapped["velocityFloorMmMin"] == 0.03
    assert mapped["incrementFloorMm"] == 0.2
    assert "referenceWindowMinutes" not in mapped


def test_frontend_sample_qc_and_rows(client: TestClient) -> None:
    imported = load_frontend_sample(client)
    assert imported["is_sample"] is True
    assert imported["region_order"] == ["A", "B", "C", "D", "E"]
    assert imported["stats"]["totalRows"] == 305
    assert imported["stats"]["valid"] == 284
    assert imported["stats"]["missing"] == 21
    assert len(imported["all_rows"]) == 305

    region_e = imported["regions"]["E"]
    assert region_e["stats"]["total"] == 61
    assert region_e["stats"]["valid"] == 40
    assert region_e["stats"]["missing"] == 21
    assert len(region_e["gaps"]) == 1
    assert region_e["gaps"][0]["count"] == 21

    qc = client.get(f"/api/v1/imports/{imported['import_id']}/qc").json()
    assert any("缺测带" in item["text"] for item in qc["checks"])
    assert any("21" in warning for warning in qc["warnings"])

    rows = client.get(
        f"/api/v1/imports/{imported['import_id']}/rows",
        params={"region_id": "E", "limit": 5, "offset": 20},
    ).json()
    assert rows["total"] == 61
    assert len(rows["rows"]) == 5
    assert rows["rows"][0]["quality"] == "missing"
    assert rows["rows"][0]["valid"] is False
    assert rows["rows"][0]["isMissing"] is True


def test_frontend_run_trace_compare_export_and_baseline_support(
    client: TestClient,
) -> None:
    imported = load_frontend_sample(client)
    import_id = imported["import_id"]
    first = create_frontend_run(client, import_id)
    assert re.fullmatch(r"PRED-\d{3}", first["run_id"])
    assert first["status"] == "succeeded"
    assert first["method_id"] == "dual"
    assert first["method"] == "dual_criteria_persistence"
    assert first["method_code"] == "velocity_increment_persistence"
    assert first["method_version"] == "dual-0.1.2"
    assert first["region_id"] == "C"
    assert first["final_status"] == "accelerating"
    assert first["candidate_at"] == "2026-01-01T00:30:00+08:00"
    assert first["confirmed_at"] == "2026-01-01T00:37:00+08:00"
    assert first["parameters"]["first_pass_at"] == "2026-01-01T00:35:00+08:00"
    assert first["params"]["persistence"] == 3
    assert first["candidate_index"] == 30
    assert first["confirmed_index"] == 37
    assert first["failure_at"] is None
    assert first["interval"] is None

    runs = client.get(
        "/api/v1/runs",
        params={
            "import_id": import_id,
            "region_id": "C",
            "method_id": "dual",
        },
    ).json()
    assert runs["total"] == 1
    assert runs["items"][0]["run_id"] == first["run_id"]

    trace = client.get(f"/api/v1/runs/{first['run_id']}/trace").json()
    assert trace["region_id"] == "C"
    assert len(trace["trace"]) == 61
    confirmed_frame = next(frame for frame in trace["trace"] if frame["confirmed"])
    assert confirmed_frame["index"] == 37
    assert confirmed_frame["phase"] == "confirmed"
    first_pass = next(frame for frame in trace["trace"] if frame["firstPass"])
    assert first_pass["index"] == 35
    candidate_frame = next(frame for frame in trace["trace"] if frame["candidate"])
    assert candidate_frame["index"] == 30
    assert "recentWindow" in confirmed_frame
    assert "referenceWindow" in confirmed_frame
    assert "rateRatio" in confirmed_frame

    second = create_frontend_run(
        client,
        import_id,
        params={"persistence": 6},
    )
    assert second["params"]["persistence"] == 6
    comparison = client.post(
        "/api/v1/comparisons",
        json={"a_run_id": first["run_id"], "b_run_id": second["run_id"]},
    )
    assert comparison.status_code == 200
    body = comparison.json()
    assert body["comparable"] is True
    assert body["parameter_changes"][0]["key"] == "persistence"

    exported = client.get(
        "/api/v1/export",
        params={"type": "run_json", "run_id": first["run_id"]},
    )
    assert exported.status_code == 200
    result = exported.json()
    assert list(result) == [
        "schema_version",
        "run_id",
        "region_id",
        "source",
        "as_of",
        "status",
        "candidate_at",
        "confirmed_at",
        "failure_at",
        "interval",
        "reason",
        "method",
        "parameters",
    ]

    replay_export = client.get(
        "/api/v1/export",
        params={
            "type": "run_json",
            "run_id": first["run_id"],
            "as_of": "2026-01-01T00:36:00+08:00",
        },
    ).json()
    assert replay_export["candidate_at"] is None
    assert replay_export["confirmed_at"] is None
    assert replay_export["parameters"]["first_pass_at"] == "2026-01-01T00:35:00+08:00"

    markdown = client.get(
        "/api/v1/export",
        params={
            "type": "comparison_md",
            "a_run_id": first["run_id"],
            "b_run_id": second["run_id"],
        },
    )
    assert markdown.status_code == 200
    assert markdown.text.startswith("# 运行对照纪要")

    baseline = client.post(
        "/api/v1/runs",
        json={
            "import_id": import_id,
            "region_id": "C",
            "method_id": "baseline",
            "params": {},
        },
    )
    assert baseline.status_code == 201, baseline.text
    baseline_body = baseline.json()
    assert baseline_body["method_id"] == "baseline"
    assert baseline_body["method_code"] == "sliding_window_rate_baseline"
    assert baseline_body["method_version"] == "baseline-0.1.0"
    assert baseline_body["final_status"] == "accelerating"
    assert baseline_body["candidate_at"] == "2026-01-01T00:30:00+08:00"
    assert baseline_body["confirmed_at"] == "2026-01-01T00:37:00+08:00"
    assert baseline_body["parameters"]["first_pass_at"] is None
    assert baseline_body["failure_at"] is None
    assert baseline_body["interval"] is None
    baseline_trace = client.get(
        f"/api/v1/runs/{baseline_body['run_id']}/trace"
    ).json()["trace"]
    assert len(baseline_trace) == 61
    assert any(frame["confirmed"] for frame in baseline_trace)
    baseline_candidate = next(frame for frame in baseline_trace if frame["candidate"])
    baseline_first_pass = next(frame for frame in baseline_trace if frame["firstPass"])
    baseline_confirmed = next(frame for frame in baseline_trace if frame["confirmed"])
    assert baseline_candidate["index"] == 30
    assert baseline_first_pass["index"] == 35
    assert baseline_confirmed["index"] == 37
    assert baseline_candidate["incrementRatio"] is None
    assert baseline_candidate["passIncrement"] is None
    assert baseline_first_pass["rate"] is not None
    assert baseline_first_pass["vRef"] is not None
    assert baseline_first_pass["rateRatio"] is not None
    assert baseline_first_pass["delta"] is not None
    assert baseline_first_pass["passRate"] is True
    assert isinstance(baseline_first_pass["recentWindow"]["start"], str)
    assert isinstance(baseline_first_pass["recentWindow"]["end"], str)


def test_algorithm_v012_acceptance_for_both_methods(client: TestClient) -> None:
    imported = load_frontend_sample(client)
    import_id = imported["import_id"]
    expected = {
        "A": "no_change",
        "B": "no_change",
        "C": "accelerating",
        "D": "no_change",
        "E": "insufficient",
    }
    for method_id in ("baseline", "dual"):
        for region_id, expected_status in expected.items():
            response = client.post(
                "/api/v1/runs",
                json={
                    "import_id": import_id,
                    "region_id": region_id,
                    "method_id": method_id,
                    "params": {},
                },
            )
            assert response.status_code == 201, response.text
            body = response.json()
            assert body["final_status"] == expected_status, (method_id, region_id, body)
            if region_id == "C":
                if method_id == "dual":
                    assert body["candidate_at"] == "2026-01-01T00:30:00+08:00"
                    assert body["confirmed_at"] == "2026-01-01T00:37:00+08:00"
                    assert body["parameters"]["first_pass_at"] == "2026-01-01T00:35:00+08:00"
                else:
                    assert body["candidate_at"] == "2026-01-01T00:30:00+08:00"
                    assert body["confirmed_at"] == "2026-01-01T00:37:00+08:00"
                    assert body["parameters"]["first_pass_at"] is None
                    canonical_trace = client.get(
                        f"/api/v1/runs/{body['run_id']}/regions/C/trace"
                    )
                    assert canonical_trace.status_code == 200
                    assert canonical_trace.json()["frame_count"] == 61

    invalid = client.post(
        "/api/v1/methods/dual/validate",
        json={"params": {"unknownParameter": 1}},
    )
    assert invalid.status_code == 422
    assert invalid.json()["code"] == "PARAMETER_INVALID"

    invalid_window = client.post(
        "/api/v1/methods/dual/validate",
        json={
            "params": {
                "shortWindowMinutes": 10,
                "incrementWindowMinutes": 10,
            }
        },
    )
    assert invalid_window.status_code == 422
    assert "incrementWindowMinutes" in invalid_window.json()["message"]


def test_cors_for_local_frontend_and_file_origin(client: TestClient) -> None:
    for origin in (
        "http://127.0.0.1:8080",
        "http://localhost:8080",
        "null",
    ):
        response = client.options(
            "/api/v1/meta",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "GET",
            },
        )
        assert response.status_code == 200
        assert response.headers.get("access-control-allow-origin") == origin
