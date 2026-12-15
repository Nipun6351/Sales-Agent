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


def search_telecrm_lead(phone: str) -> dict | None:
    """Find an existing TeleCRM lead using its phone number."""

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
        params={"skip": 0, "limit": 10},
        json={"fields": {"phone": phone}},
        timeout=30,
    )

    response.raise_for_status()

    records = response.json().get("data", [])

    for record in records:
        fields = record.get("fields", {})
        if str(fields.get("phone", "")).strip() == phone.strip():
            return record

    return None



def build_telecrm_fields(profile: dict) -> dict:
    """Convert a valid local candidate profile into TeleCRM fields."""

    fields = {}

    def clean_value(value):
        if not isinstance(value, str):
            return None

        value = value.strip()

        if value.lower() in {"", "null", "none", "n/a", "na"}:
            return None

        return value

    field_mapping = {
        "name": "name",
        "interested_course": "course_interested_1",
        "work_experience": "experience",
    }

    for source, destination in field_mapping.items():
        value = clean_value(profile.get(source))
        if value:
            fields[destination] = value

    # Map exact education qualifications to broad categories.
    education = clean_value(profile.get("education")) or ""
    education_lower = education.lower()

    if education_lower:
        if any(value in education_lower for value in [
            "m.com", "m.sc", "m.a", "m.tech", "mba", "mca",
            "master", "post graduate", "postgraduate"
        ]):
            fields["education_level_1_1"] = "post graduate"

        elif any(value in education_lower for value in [
            "b.com", "b.sc", "b.a", "b.tech", "b.e",
    "bachelor", "graduate", "graduation"
        ]):
            fields["education_level_1_1"] = "graduate"

        elif "12th" in education_lower or "higher secondary" in education_lower:
            fields["education_level_1_1"] = "12th pass"

        elif any(value in education_lower for value in [
            "currently studying", "pursuing", "student"
        ]):
            fields["education_level_1_1"] = "Currently studying"

    # Map preferred branch.
    branch = clean_value(profile.get("preferred_branch"))

    valid_branches = {
        "Thane", "Dadar", "Andheri", "Kalyan",
        "Nerul", "Borivali", "Ghatkopar",
    }

    if branch:
        matching_branch = next(
            (item for item in valid_branches if item.lower() == branch.lower()),
            None
        )
        if matching_branch:
            fields["preferred_branch"] = matching_branch

    # Map learning mode.
    learning_mode = clean_value(profile.get("learning_mode"))
    learning_mode = learning_mode.lower() if learning_mode else ""

    if learning_mode == "online":
        fields["mode"] = "Online"

    elif learning_mode in {
        "classroom", "classroom training", "offline",
        "offline(classroom training)"
    }:
        fields["mode"] = "Offline(classroom Training)"

    # Map AI lead status to TeleCRM priority.
    status_mapping = {
        "Hot": "Hot",
        "Interested": "Warm",
        "Follow-up": "Warm",
        "New": "Cold",
    }

    lead_status = clean_value(profile.get("lead_status"))

    if lead_status:
        mapped_status = next(
            (value for key, value in status_mapping.items()
             if key.lower() == lead_status.lower()),
            None
        )
        if mapped_status:
            fields["lead_priority"] = mapped_status

    fields["lead_source"] = "Webhook"
    fields["platform"] = "WhatsApp"

    return fields




def sync_candidate_to_telecrm(phone: str, profile: dict) -> dict:
    """Create or update a TeleCRM lead for a WhatsApp candidate."""

    if not phone:
        raise ValueError("Phone number is required for TeleCRM sync")

    if not settings.telecrm_enterprise_id or not settings.telecrm_api_token:
        raise RuntimeError("TeleCRM credentials are missing in .env")

    fields = build_telecrm_fields(profile)

    existing_lead = search_telecrm_lead(phone)

    if existing_lead:
        lead_id = existing_lead.get("id")

        if not lead_id:
            raise RuntimeError("Existing TeleCRM lead has no ID")

        url = (
            f"{settings.telecrm_base_url.rstrip('/')}/enterprise/"
            f"{settings.telecrm_enterprise_id}/lead/{lead_id}"
        )

        response = requests.post(
            url,
            headers={
                "Authorization": f"Bearer {settings.telecrm_api_token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            json={"fields": fields},
            timeout=30,
        )

        response.raise_for_status()

        return {
            "action": "updated",
            "lead_id": lead_id,
            "status_code": response.status_code,
        }

    url = (
        f"{settings.telecrm_base_url.rstrip('/')}/enterprise/"
        f"{settings.telecrm_enterprise_id}/lead"
    )

    create_fields = {"phone": phone, **fields}

    response = requests.post(
        url,
        headers={
            "Authorization": f"Bearer {settings.telecrm_api_token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        json={"fields": create_fields},
        timeout=30,
    )

    if response.status_code == 409:
        # Another request may have created this lead simultaneously.
        existing_lead = search_telecrm_lead(phone)

        if existing_lead:
            lead_id = existing_lead.get("id")
            if not lead_id:
                raise RuntimeError("Existing TeleCRM lead has no ID")

            update_url = (
                f"{settings.telecrm_base_url.rstrip('/')}/enterprise/"
                f"{settings.telecrm_enterprise_id}/lead/{lead_id}"
            )

            update_response = requests.post(
                update_url,
                headers={
                    "Authorization": f"Bearer {settings.telecrm_api_token}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                json={"fields": fields},
                timeout=30,
            )
            update_response.raise_for_status()

            return {
                "action": "updated",
                "lead_id": lead_id,
                "status_code": update_response.status_code,
            }

    response.raise_for_status()

    result = response.json()

    return {
        "action": "created",
        "lead_id": result.get("lead_id"),
        "status_code": response.status_code,
    }

