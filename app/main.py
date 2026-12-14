import hashlib
import hmac
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

from app.config import settings
from app.database import (
    init_db, mark_message_processed, get_stats, get_lead_by_phone
)
from app.ai_agent import generate_reply
from app.whatsapp import send_text_message

logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO))
logger = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield

app = FastAPI(title=settings.app_name, lifespan=lifespan)

@app.get("/")
def root():
    return {"status": "running", "service": settings.app_name}

@app.get("/health")
def health():
    return {"status": "ok", "database": str(settings.db_path)}

@app.get("/stats")
def stats():
    return get_stats()

@app.get("/webhook")
async def verify_webhook(
    hub_mode: str | None = Query(default=None, alias="hub.mode"),
    hub_verify_token: str | None = Query(default=None, alias="hub.verify_token"),
    hub_challenge: str | None = Query(default=None, alias="hub.challenge"),
):
    """Meta webhook subscription verification."""
    if hub_mode == "subscribe" and hub_verify_token == settings.whatsapp_verify_token:
        return PlainTextResponse(hub_challenge or "")
    raise HTTPException(status_code=403, detail="Webhook verification failed")

def verify_meta_signature(raw_body: bytes, signature: str | None) -> bool:
    # Recommended for production. If app secret is configured, enforce X-Hub-Signature-256.
    if not settings.whatsapp_app_secret:
        return True
    if not signature or not signature.startswith("sha256="):
        return False
    expected = hmac.new(
        settings.whatsapp_app_secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(signature.split("=", 1)[1], expected)

@app.post("/webhook")
async def receive_webhook(request: Request):
    raw_body = await request.body()
    signature = request.headers.get("X-Hub-Signature-256")
    if not verify_meta_signature(raw_body, signature):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")

    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON")

    # Acknowledge status updates and other non-message events without replying.
    try:
        for entry in payload.get("entry", []):
            for change in entry.get("changes", []):
                value = change.get("value", {})
                for message in value.get("messages", []):
                    message_id = message.get("id")
                    phone = message.get("from")
                    if not message_id or not phone:
                        continue
                    if not mark_message_processed(message_id, phone):
                        continue

                    message_type = message.get("type")
                    if message_type != "text":
                        send_text_message(
                            phone,
                            "Thanks for contacting us. I can currently understand text messages. "
                            "An admissions counsellor can help with anything else."
                        )
                        continue

                    incoming_text = message.get("text", {}).get("body", "").strip()
                    if not incoming_text:
                        continue

                    if incoming_text.lower() in {"stop", "unsubscribe", "don't message", "do not message"}:
                        # Stop handling future replies in your own application.
                        # Also update the CRM/consent record in your production workflow.
                        send_text_message(phone, "Understood. We will not send further messages.")
                        continue

                    try:
                        answer = generate_reply(phone, incoming_text)
                    except Exception:
                        logger.exception("AI generation failed")
                        answer = (
                            "Thanks for your message. I'm having trouble responding right now. "
                            "An admissions counsellor will assist you shortly."
                        )
                    send_text_message(phone, answer)
    except Exception:
        # Return success to Meta for already accepted webhook payloads only if processed;
        # failures are logged so they can be investigated.
        logger.exception("Webhook processing error")
        raise HTTPException(status_code=500, detail="Webhook processing failed")

    return {"status": "received"}
