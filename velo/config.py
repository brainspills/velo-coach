"""Environment-driven configuration (pydantic-settings).

Importing this module never touches the network or the database — every field
has a default so the FastAPI app can be imported (and its OpenAPI schema
generated) without any secrets present.
"""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    # Data store
    supabase_db_url: str = ""

    # API auth + public URL
    velo_api_key: str = ""
    public_url: str = "http://localhost:8000"

    # Garmin token directory (empty -> garmy default ~/.garmy)
    garmin_token_dir: str = ""

    # Sync tuning (garmy reads these from the environment itself; sync.py also
    # applies them defensively).
    garmy_max_workers: int = 4
    garmy_retries: int = 3

    # LOCAL ONLY — used once by scripts/mint_tokens.py.
    garmin_email: str = ""
    garmin_password: str = ""


settings = Settings()
