from __future__ import annotations

import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from minesight_backend.algorithm_adapters.registry import (  # noqa: E402
    seed_method_definitions,
)
from minesight_backend.db import create_db_engine, create_session_factory  # noqa: E402
from minesight_backend.schemas import RunCreate  # noqa: E402
from minesight_backend.services import (  # noqa: E402
    create_run,
    import_sample_csv,
)
from minesight_backend.settings import Settings  # noqa: E402


def main() -> None:
    settings = Settings()
    engine = create_db_engine(settings.resolved_database_url)
    session_factory = create_session_factory(engine)
    with session_factory() as session:
        seed_method_definitions(session)
        sample = import_sample_csv(session, settings)
        dual = create_run(
            session,
            RunCreate(
                import_id=sample["import_id"],
                region_id="C",
                method_id="dual",
                params={},
            ),
        )
        baseline = create_run(
            session,
            RunCreate(
                import_id=sample["import_id"],
                region_id="C",
                method_id="baseline",
                params={},
            ),
        )
        cutoff = create_run(
            session,
            RunCreate(
                import_id=sample["import_id"],
                region_id="C",
                method_id="dual",
                params={},
                as_of="2026-01-01T00:36:00+08:00",
            ),
        )
    engine.dispose()
    payload = {
        "import_id": sample["import_id"],
        "dataset_id": sample["dataset_id"],
        "dual": {
            "run_id": dual["run_id"],
            "candidate_at": dual["candidate_at"],
            "confirmed_at": dual["confirmed_at"],
            "first_pass_at": dual["parameters"]["first_pass_at"],
        },
        "baseline": {
            "run_id": baseline["run_id"],
            "candidate_at": baseline["candidate_at"],
            "confirmed_at": baseline["confirmed_at"],
            "first_pass_at": baseline["parameters"]["first_pass_at"],
        },
        "cutoff": {
            "run_id": cutoff["run_id"],
            "candidate_at": cutoff["candidate_at"],
            "confirmed_at": cutoff["confirmed_at"],
            "first_pass_at": cutoff["parameters"]["first_pass_at"],
        },
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
