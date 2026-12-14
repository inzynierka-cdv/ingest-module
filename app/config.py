from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # populate_by_name: Settings(gcs_bucket=...) still works alongside the env aliases below
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", populate_by_name=True)

    # gcs writes straight to the landing bucket from the architecture diagram.
    sink: Literal["local", "http", "gcs"] = "local"
    # BUCKET_NAME / PROJECT_ID are the names Terraform writes to /etc/app/config.env on the VM
    # (infra repo is the source of truth); GCS_BUCKET / GCP_PROJECT are kept for local setups.
    gcs_bucket: str | None = Field(default=None, validation_alias=AliasChoices("BUCKET_NAME", "GCS_BUCKET", "gcs_bucket"))
    gcp_project: str | None = Field(default=None, validation_alias=AliasChoices("PROJECT_ID", "GCP_PROJECT", "gcp_project"))
    landing_base_url: str = "https://landing.placeholder.invalid"
    landing_auth_token: str | None = None
    # Off until a real bucket exists. Pull still writes a *.landing.json PUT descriptor.
    landing_dispatch: bool = False
    # call_page: where the loader's list of call pages is read from. Empty: gs://GCS_BUCKET/control/...
    # from the contract; locally a JSON file path ({"urls": [...]}).
    call_page_targets: str | None = None
    # call_document: the same for the loader's list of call documents (regulamin, criteria)
    call_document_targets: str | None = None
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
