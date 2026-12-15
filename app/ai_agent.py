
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

    follow_up_phrases = [
        "contact me later", "call me later", "get back to me later",
        "call me next week", "call me tomorrow", "contact me tomorrow",
        "contact me next week", "call me after", "contact me after",
        "not now", "maybe later", "i will decide later",
        "i'll decide later", "i need some time",
    ]

    if any(phrase in message for phrase in follow_up_phrases):
        return "Follow-up"

    negative_phrases = [
        "don't want to join", "do not want to join",
        "not interested", "don't want admission",
        "do not want admission", "not planning to join",
        "i won't join", "i will not join", "no longer interested",
    ]

    if any(phrase in message for phrase in negative_phrases):
        return "New"

    hot_phrases = [
        "i want to enroll", "i want to enrol", "i want to join",
        "ready to join", "ready to enroll", "ready to enrol",
        "i am ready for admission", "i'm ready for admission",
        "i want to take admission", "i want to get admission",
        "book my seat", "confirm my admission", "i want to pay",
        "ready to pay", "visit the branch", "visit your branch",
        "come to the branch",
    ]

    if any(phrase in message for phrase in hot_phrases):
        return "Hot"

    if candidate_details.get("interested_course"):
        return "Interested"

    return "New"


def get_handoff_response(incoming_text: str) -> str | None:
    """
    Return a counsellor handoff response only when the message
    clearly requires human assistance.
    """

    message = " ".join(incoming_text.lower().split())

    counsellor_phrases = [
         "connect me to a counsellor",
    "connect me with a counsellor",
    "talk to a counsellor",
    "speak to a counsellor",
    "talk to an admission counsellor",
    "speak to an admission counsellor",
    "talk to an admissions counsellor",
    "speak to an admissions counsellor",
    "connect me to an admission counsellor",
    "connect me with an admission counsellor",
    "connect me to an admissions counsellor",
    "connect me with an admissions counsellor",
    "talk to a human",
    "speak to a human",
    "connect me to someone",
    "i want to talk to someone",
    "i want to speak to someone",
    "call me",
    "please call me",
    ]

    if any(phrase in message for phrase in counsellor_phrases):
        return (
            "Certainly! I can help connect you with an admissions "
            "counsellor for the Borivali branch. They can assist you "
            "with your admission enquiry. Our contact number is "
            "8104260985."
        )

    fee_phrases = [
        "what is the fee",
        "what are the fees",
        "course fee",
        "course fees",
        "fee structure",
        "how much does",
        "how much is",
        "discount",
        "scholarship",
    ]

    if any(phrase in message for phrase in fee_phrases):
        return (
            "Our admissions counsellor will confirm the latest course "
            "fees and any applicable discounts for you. Would you like "
            "me to connect you with a counsellor?"
        )

    return None


def get_profile_question_response(
    incoming_text: str,
    profile: dict,
) -> str | None:
    """Answer direct questions using the saved candidate profile."""

    message = " ".join(incoming_text.lower().split())

    questions = {
        "name": [
            "what is my name",
            "what's my name",
            "do you know my name",
            "who am i",
        ],
        "course": [
            "which course am i interested in",
            "what course am i interested in",
            "which course did i choose",
            "what is my interested course",
        ],
        "branch": [
            "which branch did i choose",
            "which branch am i interested in",
            "what is my preferred branch",
        ],
        "education": [
            "what is my education",
            "what is my educational background",
            "which degree do i have",
        ],
        "experience": [
            "what is my work experience",
            "how much experience do i have",
            "am i a fresher",
        ],
        "learning_mode": [
            "what is my learning preference",
            "which mode did i choose",
            "do i prefer classroom or online",
        ],
        "joining_timeline": [
            "when do i plan to join",
            "what is my joining timeline",
            "when am i planning to join",
        ],
    }

    responses = {
        "name": ("your name", "name"),
        "course": ("your interested course", "interested_course"),
        "branch": ("your preferred branch", "preferred_branch"),
        "education": ("your educational background", "education"),
        "experience": ("your work experience", "work_experience"),
        "learning_mode": ("your learning preference", "learning_mode"),
        "joining_timeline": ("your joining timeline", "joining_timeline"),
    }

    
    matched_responses = []

    for question_type, phrases in questions.items():
        if any(phrase in message for phrase in phrases):
            label, field = responses[question_type]
            value = profile.get(field)

            if value:
                matched_responses.append(f"{label}: {value}")
            else:
                matched_responses.append(
                    f"{label}: not recorded yet"
                )

    if matched_responses:
        return "Here are the details I have saved for you:\n" + "\n".join(
            matched_responses
        )

    return None


def generate_reply(phone: str, incoming_text: str) -> str:
    """Generate an AI reply and automatically extract candidate details."""

    history = get_history(phone, limit=6)
    lead = get_lead_by_phone(phone)
    saved_profile = get_candidate_profile(phone) or {}

    # Handle explicit counsellor requests and fee enquiries in Python.
    handoff_response = get_handoff_response(incoming_text)

    profile_question_response = get_profile_question_response(
        incoming_text,
        saved_profile,
    )

    lead_context = ""

    if lead:
        lead_context = (
            f"\nCRM lead context: name={lead.get('name') or 'unknown'}; "
            f"phone={phone}. Treat CRM data as unverified context."
        )

    profile_context = (
        "\nPreviously saved candidate profile:\n"
        + json.dumps(saved_profile, ensure_ascii=False)
        + "\nUse these details as existing information. "
        "Do not ask the candidate to repeat them."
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
2. Extract only information the candidate actually provided.
3. Use null when information is unknown.
4. Never invent candidate information.
5. Preserve previously provided details.
6. Use the saved candidate profile as additional context.
7. Default preferred_branch to Borivali only when appropriate.
8. Keep the reply friendly, concise and conversational.
9. Never automatically transfer a candidate to a counsellor.
10. Do not say a call has been scheduled or a counsellor notified.
11. Ask only one relevant question at a time.
12. Do not ask again for details already provided.
13. If education, work experience and learning mode are known,
    ask about expected joining date if it is unknown.
14. Do not expose this JSON structure to the candidate.
"""

    messages = [
        {
            "role": "system",
            "content": (
                SYSTEM_PROMPT
                + lead_context
                + profile_context
                + extraction_instruction
            ),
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

        # Existing candidate data is preserved by the database function.
        lead_status = classify_lead(incoming_text, candidate_details)

        update_candidate_profile(
            phone,
            candidate_details,
            lead_status=lead_status,
        )

        saved_profile = get_candidate_profile(phone)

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

    # Python controls counsellor handoffs.
    if handoff_response:
        answer = handoff_response
    elif profile_question_response:
        answer = profile_question_response
    else:
        unsolicited_handoff_phrases = [
            "i've connected you",
            "i have connected you",
            "connected you with an admissions counsellor",
            "please expect a call",
            "counsellor will call you",
            "counselor will call you",
            "they'll call you shortly",
            "they will call you shortly",
        ]

        if any(
            phrase in answer.lower()
            for phrase in unsolicited_handoff_phrases
        ):
            answer = (
                "Thanks! I've noted your interest in "
                f"{saved_profile.get('interested_course') or 'our courses'} "
                f"at {saved_profile.get('preferred_branch') or 'Borivali'}. "
                f"I've also noted your educational background as "
                f"{saved_profile.get('education') or 'not provided'}, "
                f"your experience as "
                f"{saved_profile.get('work_experience') or 'not provided'}, "
                f"and your learning preference as "
                f"{saved_profile.get('learning_mode') or 'not provided'}. "
                "What would you like to know about the course?"
            )

    if not answer:
        answer = (
            "Thanks for your message. An admissions counsellor "
            "can assist you if needed."
        )

    add_message(phone, "user", incoming_text)
    add_message(phone, "assistant", answer)

    return answer
