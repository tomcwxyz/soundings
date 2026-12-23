import os
from functools import lru_cache

from pydantic import Field, PostgresDsn
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SOUNDINGS_", env_file=None)

    database_url: PostgresDsn = (
        "postgresql+asyncpg://soundings:changeme-locally@localhost:5433/soundings"  # type: ignore[assignment]
    )
    log_level: str = "info"
    env: str = "dev"
    ui_origin: str = "http://localhost:8088"
    anthropic_api_key: str = ""
    # Signs contributor sign-in cookies. Empty means a temporary per-process secret.
    contributor_cookie_secret: str = ""
    # Sender for contributor emails, e.g. "Soundings <hello@example.org>". Needs
    # RESEND_API_KEY too, and the domain verified with Resend.
    email_from: str = ""
    # Public address of the site, for links in emails. Falls back to ui_origin.
    public_site_url: str = ""
    ask_model: str = "claude-sonnet-5"
    # Limits on new Ask questions, as each one costs money. Saved answers are free.
    ask_questions_per_hour: int = Field(default=10, ge=0)
    ask_questions_per_day: int = Field(default=20, ge=0)
    ask_daily_budget_usd: float = Field(default=5.0, ge=0)
    # Header the public proxy puts the visitor's address in, e.g. "CF-Connecting-IP".
    client_ip_header: str = ""
    # ONS NSPL bulk ZIP (stable ArcGIS item /data URL; redirects to a signed
    # S3 link). Pinned to the current quarterly release — bump the item ID when
    # ONS republishes. See docs/superpowers/specs/2026-07-07-nspl-loader-design.md.
    nspl_url: str = (
        "https://www.arcgis.com/sharing/rest/content/items/7668e0d35cab4f6db6f15f03be610fb0/data"
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    if "DATABASE_URL" in os.environ:
        return Settings(database_url=os.environ["DATABASE_URL"])
    return Settings()
