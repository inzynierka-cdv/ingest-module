from app.connectors.feng import FengConnector
from app.connectors.mfipr_portal import MfiprPortalConnector
from app.connectors.mfipr_xlsx import MfiprXlsxConnector

CONNECTORS: dict[str, type] = {
    "mfipr_xlsx": MfiprXlsxConnector,
    "mfipr_portal": MfiprPortalConnector,
    "feng": FengConnector,
}
