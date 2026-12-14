from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parent.parent

class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # TeleCRM
    telecrm_enterprise_id: str = ""
    telecrm_api_token: str = ""
    telecrm_base_url: str = "https://next.telecrm.in/autoupdate/v2"
    telecrm_page_size: int = 100

    # WhatsApp Cloud API
    whatsapp_access_token: str = ""
    whatsapp_phone_number_id: str = "1554807347706365"
    whatsapp_api_version: str = "v22.0"
    whatsapp_verify_token: str = ""
    whatsapp_app_secret: str = ""

    # Ollama
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2:3b"

    # App/database
    database_path: str = "data/leads.db"
    app_name: str = "TeleCRM WhatsApp AI Agent"
    log_level: str = "INFO"

    @property
    def db_path(self) -> Path:
        path = Path(self.database_path)
        return path if path.is_absolute() else ROOT_DIR / path

    @property
    def whatsapp_graph_url(self) -> str:
        return (
            f"https://graph.facebook.com/{self.whatsapp_api_version}/"
            f"{self.whatsapp_phone_number_id}/messages"
        )

settings = Settings()
