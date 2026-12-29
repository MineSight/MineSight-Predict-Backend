from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from minesight_backend.settings import Settings  # noqa: E402
from minesight_backend.windows_compat import (  # noqa: E402
    install_windows_socketpair_workaround,
)


def main() -> None:
    install_windows_socketpair_workaround()
    import uvicorn

    settings = Settings()
    uvicorn.run(
        "minesight_backend.main:app",
        host=settings.app_host,
        port=settings.app_port,
        log_level=settings.log_level.lower(),
    )


if __name__ == "__main__":
    main()
