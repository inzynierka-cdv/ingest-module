import logging
import os

from app.config import Settings
from app.contracts import load_contracts
from app.db.session import create_db_engine, init_db
from app.services.runner import IngestRunner
from app.sinks import build_sink


def configure_logging() -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def build_runner(settings: Settings) -> IngestRunner:
    engine = create_db_engine(settings.database_url)
    return IngestRunner(
        settings=settings,
        session_factory=init_db(engine),
        sink=build_sink(settings),
        contracts=load_contracts(settings.contracts_dir),
    )
