from app.connectors.bzp import BzpConnector
from app.connectors.call_documents import CallDocumentsConnector
from app.connectors.call_pages import CallPagesConnector
from app.connectors.feng import FengConnector
from app.connectors.govpl import GovplConnector
from app.connectors.mfipr_portal import MfiprPortalConnector
from app.connectors.mfipr_xlsx import MfiprXlsxConnector
from app.connectors.sedia import SediaConnector
from app.connectors.ted import TedConnector

CONNECTORS: dict[str, type] = {
    "mfipr_xlsx": MfiprXlsxConnector,
    "mfipr_portal": MfiprPortalConnector,
    "feng": FengConnector,
    "govpl": GovplConnector,
    "sedia": SediaConnector,
    "bzp": BzpConnector,
    "ted": TedConnector,
    "call_pages": CallPagesConnector,
    "call_documents": CallDocumentsConnector,
}
