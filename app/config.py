from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # gcs writes straight to the landing bucket from the architecture diagram.
    sink: Literal["local", "http", "gcs"] = "local"
    gcs_bucket: str | None = None
    gcp_project: str | None = None
    landing_base_url: str = "https://landing.placeholder.invalid"
    landing_auth_token: str | None = None
    # Off until a real bucket exists. Pull still writes a *.landing.json PUT descriptor.
    landing_dispatch: bool = False
    # Root for SINK=local; objects are written under landing/ and quarantine/ inside it.
    local_sink_dir: Path = Path("./data/sink")

    database_url: str = "sqlite:///./data/ingest.db"
    contracts_dir: Path = Path("./contracts")

    ingest_api_token: str | None = None

    http_timeout_s: float = 60.0
    http_max_retries: int = 3
    http_user_agent: str = "ingest-module/0.1 (+granty-msp)"
    http_backoff_base_s: float = 2.0

    # A run stuck in "running" longer than this no longer blocks new pulls of the same source.
    run_lock_ttl_s: int = 3600


@lru_cache
def get_settings() -> Settings:
    return Settings()
