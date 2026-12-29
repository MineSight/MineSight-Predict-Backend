from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "MineSight-Predict Backend"
    app_version: str = "0.3.2"
    app_env: str = "dev"
    app_host: str = "127.0.0.1"
    app_port: int = 8000
    database_url: str = "sqlite:///./data/minesight_dev.db"
    upload_dir: Path = Path("./data/uploads")
    export_dir: Path = Path("./data/exports")
    max_upload_mb: int = 10
    cors_origins: str = (
        "http://127.0.0.1:5173,http://localhost:5173,"
        "http://127.0.0.1:8080,http://localhost:8080,null"
    )
    log_level: str = "INFO"

    @property
    def project_root(self) -> Path:
        return BASE_DIR

    @property
    def resolved_database_url(self) -> str:
        prefix = "sqlite:///./"
        if self.database_url.startswith(prefix):
            relative = self.database_url[len(prefix) :]
            absolute = (self.project_root / relative).resolve()
            return f"sqlite:///{absolute.as_posix()}"
        return self.database_url

    @property
    def resolved_upload_dir(self) -> Path:
        return self._resolve_path(self.upload_dir)

    @property
    def resolved_export_dir(self) -> Path:
        return self._resolve_path(self.export_dir)

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    def _resolve_path(self, value: Path) -> Path:
        return value if value.is_absolute() else (self.project_root / value).resolve()


@lru_cache
def get_settings() -> Settings:
    return Settings()
