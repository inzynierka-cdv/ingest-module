from app.api.app import create_app
from app.bootstrap import configure_logging

configure_logging()

app = create_app()
