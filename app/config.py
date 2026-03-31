from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Shared with fridolin
    encryption_key: str          # Fernet key (base64)
    knowledge_store_path: Path   # path to fridolin's knowledge_store/ dir

    # Anthropic (not used in Session 1, but declare now)
    anthropic_api_key: str = ""

    # App
    output_dir: Path = Path("/output")
    host: str = "0.0.0.0"
    port: int = 8080

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
