# WhatsApp AI Lead Automation

Python + Next TeleCRM + SQLite + Meta WhatsApp Cloud API + FastAPI + Ollama.

## Important notes

- TeleCRM credentials and Meta credentials are not included. Add your own values to `.env`.
- The recovered TeleCRM integration used `POST /enterprise/{ENTERPRISE_ID}/lead/search`,
  Bearer authentication, an empty JSON body, and `skip`/`limit` query parameters.
  Confirm this against your current TeleCRM API documentation before large syncs.
- The earlier account test used WhatsApp phone number ID `1554807347706365`.
  Keep it only if it is still the correct ID in your Meta app.
- `WHATSAPP_API_VERSION` is configurable. Set it to a currently supported Graph API version
  shown in your Meta app/docs.
- Local Ollama inference has no per-token API fee, but uses your computer's resources.
- WhatsApp delivery is not universally free. Use approved templates for business-initiated
  messages outside the 24-hour customer service window. Obtain and record opt-in.
- This starter project does NOT automatically blast leads. It only syncs leads and responds
  to incoming WhatsApp messages. Outbound campaigns should be added only with explicit
  opt-in checks, approved templates, rate limits, and an unsubscribe process.

## 1. Install prerequisites on Windows

Install:
- Python 3.11 or newer
- Git (optional)
- Ollama for Windows
- Ngrok account/client for webhook testing

Open PowerShell in this folder:

```powershell
py -3.11 -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

If PowerShell blocks activation, run:
```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\venv\Scripts\Activate.ps1
```

## 2. Configure environment

```powershell
Copy-Item .env.example .env
notepad .env
```

Fill in:
- `TELECRM_API_TOKEN`
- `WHATSAPP_ACCESS_TOKEN`
- `WHATSAPP_VERIFY_TOKEN`
- `WHATSAPP_APP_SECRET` (recommended for production signature validation)

Never paste tokens into chat or commit `.env`.

## 3. Install/run Ollama

Install Ollama, then in PowerShell:

```powershell
ollama --version
ollama pull llama3.2:3b
ollama run llama3.2:3b
```

Exit the model chat with `/bye`. Keep Ollama running in the background.

## 4. Initialize database

```powershell
python -c "from app.database import init_db; init_db(); print('Database ready')"
```

## 5. Test TeleCRM sync

```powershell
python -m app.telecrm
```

This fetches pages from TeleCRM and upserts leads into `data/leads.db`.
The exact custom-field names vary between TeleCRM accounts. If phone/name fields are
not detected, inspect a sample lead and update `extract_contact()` in `app/database.py`.

## 6. Start FastAPI

```powershell
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Open:
- http://127.0.0.1:8000/
- http://127.0.0.1:8000/health
- http://127.0.0.1:8000/docs

## 7. Expose local webhook with Ngrok

In another PowerShell window:

```powershell
ngrok config add-authtoken YOUR_NGROK_TOKEN
ngrok http 8000
```

Copy the HTTPS forwarding URL, for example `https://example.ngrok-free.app`.

In Meta Developer App > WhatsApp > Configuration:
- Callback URL: `https://example.ngrok-free.app/webhook`
- Verify token: the exact value of `WHATSAPP_VERIFY_TOKEN`
- Subscribe to the `messages` webhook field.

The callback URL must be reachable while your local FastAPI and Ngrok processes are running.
A free Ngrok URL may change when restarted; update the Meta callback URL if it changes.

## 8. WhatsApp webhook behavior

- GET `/webhook`: Meta verification.
- POST `/webhook`: receives incoming events.
- Text messages are sent to Ollama and the response is sent back through Meta.
- Duplicate webhook message IDs are ignored.
- Delivery/read status events are acknowledged but do not trigger an AI reply.
- The app replies to incoming customer messages; it does not initiate a conversation.

For production, verify webhook signatures by setting the Meta App Secret. Also add proper
logging, retry handling, queueing, monitoring, and a human handoff process.

## 9. WhatsApp outbound messages

`app/whatsapp.py` provides:
- `send_text_message()` for replies in the customer service window.
- `send_template_message()` for approved templates.

Do not use free-form text to initiate a business conversation. Before sending a template:
1. Confirm the person opted in to receive WhatsApp messages.
2. Use an approved template name and language code from WhatsApp Manager.
3. Keep proof of consent and honor opt-outs.
4. Check current Meta pricing for the recipient country and message category.

Example test from Python (only send to a test recipient you control and are allowed to message):

```powershell
python -c "from app.whatsapp import send_template_message; print(send_template_message('91XXXXXXXXXX', 'your_approved_template_name', 'en_US'))"
```

## 10. Configure the AI knowledge base

Edit `app/prompts.py`. Replace the placeholder section with verified information:
- Institute name and location
- Course names, duration, syllabus
- Fees and payment terms
- Eligibility and prerequisites
- Batch timings and learning mode
- Placement support wording (no unsupported guarantees)
- Counsellor contact/escalation process

Do not put confidential student or customer information in the system prompt.

## 11. Check database stats

```powershell
python -c "from app.database import init_db,get_stats; init_db(); print(get_stats())"
```

## Troubleshooting

### TeleCRM 401/403
Check the enterprise ID, API token, and current TeleCRM permissions.

### TeleCRM 404
Confirm the base URL and endpoint with the current TeleCRM API documentation.

### Ollama connection error
Run `ollama list`, confirm the model exists, and check `http://localhost:11434`.

### WhatsApp recipient not in allowed list
In Meta's WhatsApp API setup, add and verify your test recipient, or use a properly configured production number.

### Webhook verification fails
The verify token in Meta must exactly match `WHATSAPP_VERIFY_TOKEN` in `.env`.

### No incoming webhook
Keep both FastAPI and Ngrok running, subscribe to the `messages` webhook field, and check Meta's webhook test/delivery logs.
