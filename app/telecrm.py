import logging
import requests

from app.config import settings
from app.database import init_db, save_leads

logger = logging.getLogger(__name__)

def fetch_lead_page(skip: int = 0, limit: int | None = None) -> dict:
    """
    Recovered from the earlier working integration:
    POST /enterprise/{ENTERPRISE_ID}/lead/search
    with Bearer token, JSON body {}, and skip/limit query parameters.
    """
    if not settings.telecrm_enterprise_id or not settings.telecrm_api_token:
        raise RuntimeError("Set TELECRM_ENTERPRISE_ID and TELECRM_API_TOKEN in .env")

    limit = limit or settings.telecrm_page_size
    url = (
        f"{settings.telecrm_base_url.rstrip('/')}/enterprise/"
        f"{settings.telecrm_enterprise_id}/lead/search"
    )
    headers = {
        "Authorization": f"Bearer {settings.telecrm_api_token}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    response = requests.post(
        url,
        headers=headers,
        params={"skip": skip, "limit": limit},
        json={},
        timeout=60,
    )
    if not response.ok:
        raise RuntimeError(
            f"TeleCRM HTTP {response.status_code}: {response.text[:1000]}"
        )
    data = response.json()
    if not isinstance(data, dict) or "data" not in data:
        raise RuntimeError(f"Unexpected TeleCRM response: {str(data)[:1000]}")
    return data

def sync_all_leads(max_pages: int | None = None) -> dict:
    init_db()
    skip = 0
    total_saved = 0
    pages = 0
    page_size = settings.telecrm_page_size

    while True:
        payload = fetch_lead_page(skip=skip, limit=page_size)
        records = payload.get("data") or []
        if not isinstance(records, list):
            raise RuntimeError("TeleCRM response 'data' field is not a list")

        saved = save_leads(records)
        total_saved += saved
        pages += 1
        logger.info("Fetched %s leads at skip=%s", len(records), skip)

        if len(records) < page_size:
            break
        skip += page_size
        if max_pages and pages >= max_pages:
            break

    return {"records_processed": total_saved, "pages": pages}

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(sync_all_leads())
