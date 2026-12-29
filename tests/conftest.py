from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from minesight_backend.db import Base, create_db_engine
from minesight_backend.main import create_app
from minesight_backend.settings import Settings
from minesight_backend.windows_compat import install_windows_socketpair_workaround

ROOT = Path(__file__).resolve().parents[1]
SAMPLE_CSV = ROOT / "samples" / "series.csv"


install_windows_socketpair_workaround()


@pytest.fixture
def client(tmp_path: Path) -> Generator[TestClient, None, None]:
    settings = Settings(
        app_env="test",
        database_url=f"sqlite:///{(tmp_path / 'test.db').as_posix()}",
        upload_dir=tmp_path / "uploads",
        export_dir=tmp_path / "exports",
        max_upload_mb=10,
        cors_origins=(
            "http://testserver,http://127.0.0.1:5173,"
            "http://127.0.0.1:8080,http://localhost:8080,null"
        ),
    )
    engine = create_db_engine(settings.resolved_database_url)
    Base.metadata.create_all(engine)
    engine.dispose()
    app = create_app(settings)
    with TestClient(app) as test_client:
        yield test_client


def import_sample(client: TestClient) -> dict:
    with SAMPLE_CSV.open("rb") as handle:
        response = client.post(
            "/api/v1/imports",
            files={"file": ("series.csv", handle, "text/csv")},
            data={"name": "任务包样例", "version_label": "sample-v1", "freeze": "true"},
        )
    assert response.status_code == 201, response.text
    return response.json()


def create_sample_run(client: TestClient, dataset_id: str, **overrides) -> dict:
    payload = {
        "dataset_id": dataset_id,
        "method_code": "velocity_increment_persistence",
        "method_version": "dual-0.1.2",
        "parameters": {},
    }
    payload.update(overrides)
    response = client.post("/api/v1/runs", json=payload)
    assert response.status_code == 201, response.text
    return response.json()
