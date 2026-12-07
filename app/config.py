from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=Path(__file__).resolve().parent.parent / ".env")

    odoo_url: str = "http://localhost:8069"
    odoo_db: str
    odoo_username: str
    odoo_password: str

    driver_username: str
    driver_password: str = Field(min_length=8)
    jwt_secret: str = Field(min_length=32)
    token_minutes: int = 60


@lru_cache
def get_settings() -> Settings:
    return Settings()
