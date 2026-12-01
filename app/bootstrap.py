import logging
import os

from app.application.runner import IngestRunner
from app.config import Settings
from app.connectors.registry import CONNECTORS
from app.contracts import load_contracts
from app.db.session import create_db_engine, init_db
from app.db.store import SqlRunStore
from app.http_client import HttpFetcher
from app.sinks import build_sink


def configure_logging() -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def build_runner(settings: Settings) -> IngestRunner:
    engine = create_db_engine(settings.database_url)
    store = SqlRunStore(init_db(engine), settings.run_lock_ttl_s)

    def fetcher_factory(contract):
        return HttpFetcher.from_settings(settings, delay_s=contract.rate_limit_delay_s)

    return IngestRunner(
        settings=settings,
        store=store,
        sink=build_sink(settings),
        contracts=load_contracts(settings.contracts_dir),
        fetcher_factory=fetcher_factory,
        connectors=CONNECTORS,
    )
