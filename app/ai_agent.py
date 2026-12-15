
import json
import logging
import requests

from app.config import settings
from app.database import (
    add_message,
    get_history,
    get_lead_by_phone,
    get_candidate_profile,
    update_candidate_profile,
)
from app.prompts import SYSTEM_PROMPT
from app.telecrm import sync_candidate_to_telecrm

logger = logging.getLogger(__name__)


def classify_lead(incoming_text: str, candidate_details: dict) -> str:
    """Classify a candidate based on their latest message."""

    message = " ".join(incoming_text.lower().split())

    # 1. Detect explicit requests for delayed contact.
    follow_up_phrases = [
        "contact me later",
        "call me later",
        "get back to me later",
        "call me next week",
        "call me tomorrow",
        "contact me tomorrow",
        "contact me next week",
        "call me after",
        "contact me after",
        "not now",
        "maybe later",
        "i will decide later",
        "i'll decide later",
        "i need some time",
    ]

    if any(phrase in message for phrase in follow_up_phrases):
        return "Follow-up"

    # 2. Detect explicit negative intent.
    negative_phrases = [
        "don't want to join",
        "do not want to join",
        "not interested",
        "don't want admission",
        "do not want admission",
        "not planning to join",
        "i won't join",
        "i will not join",
        "no longer interested",
    ]

    if any(phrase in message for phrase in negative_phrases):
        return "New"

    # 3. Detect genuine admission intent.
    hot_phrases = [
        "i want to enroll",
        "i want to enrol",
        "i want to join",
        "ready to join",
        "ready to enroll",
        "ready to enrol",
        "i am ready for admission",
        "i'm ready for admission",
        "i want to take admission",
        "i want to get admission",
        "book my seat",
        "confirm my admission",
        "i want to pay",
        "ready to pay",
        "visit the branch",
        "visit your branch",
        "come to the branch",
    ]

    if any(phrase in message for phrase in hot_phrases):
        return "Hot"

    # 4. A course enquiry or fee enquiry indicates interest,
    # but does not automatically mean the candidate is ready to join.
    if candidate_details.get("interested_course"):
        return "Interested"

    return "New"




def generate_reply(phone: str, incoming_text: str) -> str:
    """Generate an AI reply and automatically extract candidate details."""

    history = get_history(phone, limit=6)
    lead = get_lead_by_phone(phone)

    lead_context = ""

    if lead:
        lead_context = (
            f"\nCRM lead context: name={lead.get('name') or 'unknown'}; "
            f"phone={phone}. Treat CRM data as unverified context."
        )

    extraction_instruction = """
IMPORTANT OUTPUT FORMAT:

Return ONLY valid JSON in this exact structure:

{
  "reply": "Your natural WhatsApp reply to the candidate",
  "candidate_details": {
    "name": null,
    "interested_course": null,
    "education": null,
    "work_experience": null,
    "preferred_branch": null,
    "learning_mode": null,
    "joining_timeline": null
  }
}

EXTRACTION RULES:

1. Extract details from the entire conversation history.
2. Extract only information the candidate has actually provided.
3. Use null when information is unknown.
4. Never invent candidate information.
5. Preserve previously provided details when the candidate does not
   mention them again.
6. Default preferred_branch to Borivali only when appropriate.
7. Keep the reply friendly, concise and conversational.
8. Do not expose this JSON structure to the candidate.
"""

    messages = [
        {
            "role": "system",
            "content": SYSTEM_PROMPT + lead_context + extraction_instruction,
        },
        *history,
        {"role": "user", "content": incoming_text},
    ]

    response = requests.post(
        f"{settings.ollama_base_url.rstrip('/')}/api/chat",
        json={
            "model": settings.ollama_model,
            "messages": messages,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0.2},
        },
        timeout=300,
    )

    response.raise_for_status()

    data = response.json()
    raw_answer = data.get("message", {}).get("content", "").strip()

    try:
        parsed = json.loads(raw_answer)

        answer = parsed.get("reply", "").strip()
        candidate_details = parsed.get("candidate_details", {})

        if not isinstance(candidate_details, dict):
            candidate_details = {}

        if candidate_details:
            lead_status = classify_lead(incoming_text, candidate_details)

            # Save candidate information locally.
            update_candidate_profile(
                phone,
                candidate_details,
                lead_status=lead_status,
            )

            # Retrieve the complete saved profile.
            saved_profile = get_candidate_profile(phone)

            # Create or update the TeleCRM lead.
            if saved_profile:
                try:
                    result = sync_candidate_to_telecrm(
                        phone,
                        saved_profile,
                    )
                    logger.info(
                        "TeleCRM sync successful: action=%s",
                        result.get("action"),
                    )

                except Exception:
                    logger.exception("TeleCRM sync failed")
    except (json.JSONDecodeError, AttributeError, TypeError):
        answer = raw_answer

    if not answer:
        answer = (
            "Thanks for your message. An admissions counsellor "
            "will get back to you shortly."
        )

    add_message(phone, "user", incoming_text)
    add_message(phone, "assistant", answer)

    return answer
