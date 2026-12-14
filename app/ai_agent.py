import requests

from app.config import settings
from app.database import add_message, get_history, get_lead_by_phone
from app.prompts import SYSTEM_PROMPT

def generate_reply(phone: str, incoming_text: str) -> str:
    """Generate a response with local Ollama and persist conversation history."""
    history = get_history(phone, limit=12)
    lead = get_lead_by_phone(phone)
    lead_context = ""
    if lead:
        lead_context = (
            f"\nCRM lead context: name={lead.get('name') or 'unknown'}; "
            f"phone={phone}. Treat CRM data as unverified context."
        )

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT + lead_context},
        *history,
        {"role": "user", "content": incoming_text},
    ]

    response = requests.post(
        f"{settings.ollama_base_url.rstrip('/')}/api/chat",
        json={
            "model": settings.ollama_model,
            "messages": messages,
            "stream": False,
            "options": {"temperature": 0.4},
        },
        timeout=120,
    )
    response.raise_for_status()
    data = response.json()
    answer = data.get("message", {}).get("content", "").strip()
    if not answer:
        answer = "Thanks for your message. An admissions counsellor will get back to you shortly."

    add_message(phone, "user", incoming_text)
    add_message(phone, "assistant", answer)
    return answer
