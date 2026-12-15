import json
import sqlite3
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

from app.config import settings

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()

def get_connection() -> sqlite3.Connection:
    settings.db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(settings.db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn

def init_db() -> None:
    with get_connection() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS leads (
            id TEXT PRIMARY KEY,
            phone TEXT,
            name TEXT,
            raw_json TEXT NOT NULL,
            opted_in INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_leads_phone ON leads(phone);
                CREATE TABLE IF NOT EXISTS candidate_profiles (
            phone TEXT PRIMARY KEY,
            name TEXT,
            interested_course TEXT,
            education TEXT,
            work_experience TEXT,
            preferred_branch TEXT DEFAULT 'Borivali',
            learning_mode TEXT,
            joining_timeline TEXT,
            lead_status TEXT NOT NULL DEFAULT 'New',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            phone TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
            message TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_conversations_phone
        ON conversations(phone, id);

        CREATE TABLE IF NOT EXISTS processed_messages (
            message_id TEXT PRIMARY KEY,
            phone TEXT,
            processed_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'processed'
        );

        CREATE TABLE IF NOT EXISTS outbound_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            phone TEXT NOT NULL,
            message_type TEXT NOT NULL,
            status TEXT NOT NULL,
            provider_message_id TEXT,
            response_json TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS outbound_messages (
            incoming_message_id TEXT PRIMARY KEY,
            phone TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            provider_message_id TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """)
        columns = {
            row["name"]
            for row in conn.execute(
                "PRAGMA table_info(processed_messages)"
            ).fetchall()
        }

        if "status" not in columns:
            conn.execute("""
                ALTER TABLE processed_messages
                ADD COLUMN status TEXT NOT NULL DEFAULT 'processed'
            """)

def save_leads(leads: list[dict[str, Any]]) -> int:
    """Insert/update TeleCRM records. Returns number of records processed."""
    now = utc_now()
    with get_connection() as conn:
        for lead in leads:
            lead_id = str(lead.get("id") or lead.get("_id") or "")
            if not lead_id:
                # Do not invent a stable ID from mutable lead data.
                continue
            phone, name = extract_contact(lead)
            conn.execute("""
                INSERT INTO leads (id, phone, name, raw_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    phone=excluded.phone,
                    name=excluded.name,
                    raw_json=excluded.raw_json,
                    updated_at=excluded.updated_at
            """, (lead_id, phone, name, json.dumps(lead, ensure_ascii=False), now, now))
    return len([x for x in leads if x.get("id") or x.get("_id")])

def extract_contact(lead: dict[str, Any]) -> tuple[str | None, str | None]:
    """Best-effort extraction; TeleCRM custom fields vary by account."""
    fields = lead.get("fields") or {}
    if not isinstance(fields, dict):
        fields = {}

    phone_keys = ("phone", "mobile", "mobileno", "mobile_number",
                  "contact", "contactnumber", "whatsapp", "whatsappnumber")
    name_keys = ("name", "fullname", "full_name", "leadname", "first_name")

    def normalize_key(value: str) -> str:
        return "".join(ch.lower() for ch in value if ch.isalnum())

    phone = None
    name = None
    candidates = [lead, fields]
    for source in candidates:
        for key, value in source.items():
            nk = normalize_key(str(key))
            if phone is None and nk in phone_keys and value:
                phone = str(value).strip()
            if name is None and nk in name_keys and value:
                name = str(value).strip()

    # Some TeleCRM exports represent custom fields as a list of {name,value}.
    if isinstance(lead.get("fields"), list):
        for item in lead["fields"]:
            if not isinstance(item, dict):
                continue
            key = normalize_key(str(item.get("name") or item.get("label") or ""))
            value = item.get("value")
            if value and phone is None and key in phone_keys:
                phone = str(value).strip()
            if value and name is None and key in name_keys:
                name = str(value).strip()

    return phone, name

def get_lead_by_phone(phone: str):
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM leads WHERE phone = ? ORDER BY updated_at DESC LIMIT 1",
            (phone,)
        ).fetchone()
        return dict(row) if row else None

def set_lead_opt_in(lead_id: str, opted_in: bool = True) -> bool:
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE leads SET opted_in=?, updated_at=? WHERE id=?",
            (1 if opted_in else 0, utc_now(), lead_id)
        )
        return cur.rowcount > 0

def is_opted_in(phone: str) -> bool:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT opted_in FROM leads WHERE phone=? ORDER BY updated_at DESC LIMIT 1",
            (phone,)
        ).fetchone()
        return bool(row["opted_in"]) if row else False

def add_message(phone: str, role: str, message: str) -> None:
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO conversations(phone, role, message, created_at) VALUES (?, ?, ?, ?)",
            (phone, role, message, utc_now())
        )

def get_history(phone: str, limit: int = 12) -> list[dict[str, str]]:
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT role, message FROM (
                SELECT id, role, message FROM conversations
                WHERE phone=? ORDER BY id DESC LIMIT ?
            ) ORDER BY id ASC
        """, (phone, limit)).fetchall()
        return [{"role": r["role"], "content": r["message"]} for r in rows]

def claim_message_processing(message_id: str, phone: str | None) -> bool:
    """Claim a new or retryable message for processing."""

    now = utc_now()
    stale_before = (
        datetime.now(timezone.utc) - timedelta(minutes=5)
    ).isoformat()

    with get_connection() as conn:
        cursor = conn.execute("""
            INSERT INTO processed_messages
                (message_id, phone, processed_at, status)
            VALUES (?, ?, ?, 'processing')
            ON CONFLICT(message_id) DO NOTHING
        """, (message_id, phone, now))

        if cursor.rowcount == 1:
            return True

        cursor = conn.execute("""
            UPDATE processed_messages
            SET phone = ?, processed_at = ?, status = 'processing'
            WHERE message_id = ?
              AND (
                  status = 'failed'
                  OR (
                      status = 'processing'
                      AND processed_at < ?
                  )
              )
        """, (phone, now, message_id, stale_before))

        return cursor.rowcount == 1


def mark_message_completed(message_id: str) -> None:
    """Mark a message as successfully processed and replied to."""

    with get_connection() as conn:
        conn.execute("""
            UPDATE processed_messages
            SET status = 'processed', processed_at = ?
            WHERE message_id = ?
        """, (utc_now(), message_id))


def mark_message_failed(message_id: str) -> None:
    """Allow a failed message to be retried."""

    with get_connection() as conn:
        conn.execute("""
            UPDATE processed_messages
            SET status = 'failed', processed_at = ?
            WHERE message_id = ?
        """, (utc_now(), message_id))

def claim_outbound_message(incoming_message_id: str, phone: str) -> bool:
    """Reserve one outbound reply for an incoming WhatsApp message."""

    now = utc_now()

    with get_connection() as conn:
        cursor = conn.execute("""
            INSERT INTO outbound_messages (
                incoming_message_id,
                phone,
                status,
                created_at,
                updated_at
            )
            VALUES (?, ?, 'pending', ?, ?)
            ON CONFLICT(incoming_message_id) DO NOTHING
        """, (incoming_message_id, phone, now, now))

        return cursor.rowcount == 1


def update_outbound_message(
    incoming_message_id: str,
    status: str,
    provider_message_id: str | None = None,
) -> None:
    """Update the status of an outbound message."""

    with get_connection() as conn:
        conn.execute("""
            UPDATE outbound_messages
            SET status = ?,
                provider_message_id = COALESCE(?, provider_message_id),
                updated_at = ?
            WHERE incoming_message_id = ?
        """, (
            status,
            provider_message_id,
            utc_now(),
            incoming_message_id,
        ))

def log_outbound(phone: str, message_type: str, status: str,
                 provider_message_id: str | None, response: dict) -> None:
    with get_connection() as conn:
        conn.execute("""
            INSERT INTO outbound_log
            (phone, message_type, status, provider_message_id, response_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (phone, message_type, status, provider_message_id,
              json.dumps(response, ensure_ascii=False), utc_now()))

def get_stats() -> dict:
    with get_connection() as conn:
        leads = conn.execute("SELECT COUNT(*) n FROM leads").fetchone()["n"]
        opted = conn.execute("SELECT COUNT(*) n FROM leads WHERE opted_in=1").fetchone()["n"]
        messages = conn.execute("SELECT COUNT(*) n FROM conversations").fetchone()["n"]
    return {"leads": leads, "opted_in_leads": opted, "conversation_messages": messages}


def get_candidate_profile(phone: str):
    """Retrieve a candidate's qualification profile."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM candidate_profiles WHERE phone = ?",
            (phone,)
        ).fetchone()
        return dict(row) if row else None




def update_candidate_profile(
    phone: str,
    details: dict[str, Any],
    lead_status: str | None = None,
) -> None:
    """Create or update candidate details and safely progress lead status."""

    allowed_fields = {
        "name",
        "interested_course",
        "education",
        "work_experience",
        "preferred_branch",
        "learning_mode",
        "joining_timeline",
    }

    cleaned_details = {}

    for key, value in details.items():
        if key not in allowed_fields or value is None:
            continue

        if isinstance(value, str):
            value = value.strip()

            if value.lower() in {"", "null", "none", "n/a"}:
                continue

        cleaned_details[key] = value

    details = cleaned_details

    now = utc_now()

    status_priority = {
        "New": 0,
        "Interested": 1,
        "Follow-up": 2,
        "Hot": 3,
    }

    with get_connection() as conn:
        conn.execute("""
            INSERT OR IGNORE INTO candidate_profiles
            (phone, created_at, updated_at)
            VALUES (?, ?, ?)
        """, (phone, now, now))

        row = conn.execute(
            "SELECT lead_status FROM candidate_profiles WHERE phone = ?",
            (phone,)
        ).fetchone()

        current_status = row["lead_status"] if row else "New"

        updates = dict(details)

        if lead_status in status_priority:
            if status_priority[lead_status] >= status_priority.get(
                current_status, 0
            ):
                updates["lead_status"] = lead_status

        if updates:
            set_clause = ", ".join(
                f"{field} = ?" for field in updates
            )

            conn.execute(
                f"""
                UPDATE candidate_profiles
                SET {set_clause}, updated_at = ?
                WHERE phone = ?
                """,
                (*updates.values(), now, phone)
            )

