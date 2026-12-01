from pathlib import Path

import httpx
import pytest

from app.application.runner import IngestRunner
from app.config import Settings
from app.connectors.registry import CONNECTORS
from app.contracts import load_contracts
from app.db.session import create_db_engine, init_db
from app.db.store import SqlRunStore
from app.http_client import HttpFetcher
from app.sinks import LocalSink

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures"
XLSX_BYTES = b"PK\x03\x04" + b"\x00" * 64


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        sink="local",
        local_sink_dir=tmp_path / "sink",
        database_url=f"sqlite:///{(tmp_path / 'ingest.db').as_posix()}",
        contracts_dir=REPO_ROOT / "contracts",
        http_backoff_base_s=0,
        http_max_retries=1,
        ingest_api_token=None,
    )


def make_runner(settings: Settings, sink=None, contracts=None, connectors=None) -> IngestRunner:
    def fetcher_factory(_contract):
        client = httpx.Client(follow_redirects=True, timeout=5)
        return HttpFetcher(client, max_retries=settings.http_max_retries, backoff_base_s=0, delay_s=0)

    return IngestRunner(
        settings=settings,
        store=SqlRunStore(init_db(create_db_engine(settings.database_url)), settings.run_lock_ttl_s),
        sink=sink or LocalSink(settings.local_sink_dir),
        contracts=contracts or load_contracts(settings.contracts_dir),
        fetcher_factory=fetcher_factory,
        connectors=CONNECTORS if connectors is None else connectors,
    )


@pytest.fixture
def runner(settings: Settings) -> IngestRunner:
    return make_runner(settings)
