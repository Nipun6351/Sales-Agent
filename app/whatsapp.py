import logging
import requests

from app.config import settings
from app.database import log_outbound, update_outbound_message

logger = logging.getLogger(__name__)

def _headers() -> dict:
    if not settings.whatsapp_access_token:
        raise RuntimeError("Set WHATSAPP_ACCESS_TOKEN in .env")
    return {
        "Authorization": f"Bearer {settings.whatsapp_access_token}",
        "Content-Type": "application/json",
    }

def send_text_message(
    to: str,
    text: str,
    incoming_message_id: str | None = None,
) -> dict:
    """
    Sends a normal text reply and optionally tracks its outbound status.
    """

    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": normalize_phone(to),
        "type": "text",
        "text": {"preview_url": False, "body": text},
    }

    if incoming_message_id:
        update_outbound_message(incoming_message_id, "sending")

    try:
        response = requests.post(
            settings.whatsapp_graph_url,
            headers=_headers(),
            json=payload,
            timeout=30,
        )
    except Exception:
        if incoming_message_id:
            update_outbound_message(incoming_message_id, "unknown")
        raise

    try:
        data = response.json()
    except ValueError:
        data = {"raw_response": response.text}

    if not response.ok:
        if incoming_message_id:
            update_outbound_message(incoming_message_id, "failed")

        log_outbound(to, "text", "failed", None, data)
        raise RuntimeError(f"WhatsApp HTTP {response.status_code}: {data}")

    messages = data.get("messages") or []
    message_id = messages[0].get("id") if messages else None

    if incoming_message_id:
        update_outbound_message(
            incoming_message_id,
            "accepted",
            message_id,
        )

    log_outbound(to, "text", "sent", message_id, data)
    return data
def send_template_message(to: str, template_name: str,
                          language_code: str = "en_US",
                          body_parameters: list[str] | None = None) -> dict:
    """
    Sends an approved WhatsApp template to a lead who has opted in.
    This is the supported route for business-initiated messages outside
    the 24-hour customer service window. Template must exist in WhatsApp Manager.
    """
    components = []
    if body_parameters:
        components.append({
            "type": "body",
            "parameters": [{"type": "text", "text": str(v)} for v in body_parameters],
        })
    payload = {
        "messaging_product": "whatsapp",
        "to": normalize_phone(to),
        "type": "template",
        "template": {
            "name": template_name,
            "language": {"code": language_code},
            **({"components": components} if components else {}),
        },
    }
    response = requests.post(
        settings.whatsapp_graph_url, headers=_headers(), json=payload, timeout=30
    )
    try:
        data = response.json()
    except ValueError:
        data = {"raw_response": response.text}
    if not response.ok:
        log_outbound(to, "template", "failed", None, data)
        raise RuntimeError(f"WhatsApp HTTP {response.status_code}: {data}")
    messages = data.get("messages") or []
    message_id = messages[0].get("id") if messages else None
    log_outbound(to, "template", "sent", message_id, data)
    return data

def normalize_phone(phone: str) -> str:
    """Meta expects country code + number, digits only; e.g. 919876543210."""
    return "".join(ch for ch in str(phone) if ch.isdigit())
