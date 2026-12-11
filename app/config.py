"""Settings. The API key never goes in the repo."""
from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    # On a host with an ephemeral filesystem (Render's free tier) point this at
    # /tmp via DATABASE_URL. The slots reseed on startup, so a reset leaves a clean
    # clinic rather than a broken one.
    database_url: str = f"sqlite:///{ROOT / 'clinic.db'}"
    openai_api_key: str | None = None
    openai_base_url: str = "https://api.openai.com/v1"
    # Flagship models are not allowed by the brief, and a mini model is plenty for
    # structured extraction. It is also roughly 25x cheaper, which matters on a $1 key.
    openai_model: str = "gpt-4o-mini"
    # Hard stop so a loop can never drain the budget.
    max_ai_calls: int = 40
    request_timeout_seconds: float = 20.0
    # Signing key for staff session cookies. Override in .env for any real use.
    session_secret: str = "dev-only-change-me"


@lru_cache
def get_settings() -> Settings:
    return Settings()
