import os
import secrets
from typing import Optional
from pydantic import BaseModel, Field


class Settings(BaseModel):
    database_url: str = Field(default_factory=lambda: os.getenv("DATABASE_URL", "sqlite:///./dev.db"))  # PostgreSQL in deployment
    data_url: str = Field(default_factory=lambda: os.getenv("DATA_URL", "sqlite:///dev_data.db"))  # postgresql://... in deployment
    auth_mode: str = Field(default_factory=lambda: os.getenv("AUTH_MODE", "local"))  # local (interim sign-in) | dev (header, tests only) | entra (future SSO)
    secret_key: str = Field(default_factory=lambda: os.getenv("SECRET_KEY") or secrets.token_hex(32))  # set SECRET_KEY so sessions survive restarts
    data_dir: str = Field(default_factory=lambda: os.getenv("DATA_DIR", "data"))  # one data file per organisation (SQLite); with a PostgreSQL DATA_URL, one schema per organisation
    deployment_mode: str = Field(default_factory=lambda: os.getenv("DEPLOYMENT_MODE", "single").lower())  # single = one organisation's own installation | platform = you host many customers
    signup_enabled: bool = Field(default_factory=lambda: os.getenv("SIGNUP_ENABLED", "false").lower() == "true")  # true = people can ASK for an account; only the platform owner creates organisations
    translation_provider: str = Field(default_factory=lambda: os.getenv("TRANSLATION_PROVIDER", "glossary").lower())  # glossary (offline, built in) | llm (an outside language model; also needs each organisation's permission)
    translation_api_key: str = Field(default_factory=lambda: os.getenv("TRANSLATION_API_KEY", os.getenv("ANTHROPIC_API_KEY", "")))
    translation_model: str = Field(default_factory=lambda: os.getenv("TRANSLATION_MODEL", "claude-haiku-5-5"))
    public_url: str = Field(default_factory=lambda: os.getenv("PUBLIC_URL", "").rstrip("/"))  # e.g. https://app.yourdomain.com, used in set-up links
    default_org_name: str = Field(default_factory=lambda: os.getenv("DEFAULT_ORG_NAME", "My Organisation"))
    ai_provider: str = Field(default_factory=lambda: os.getenv("AI_PROVIDER", "none"))
    group_reporting_currency: Optional[str] = Field(default_factory=lambda: os.getenv("GROUP_CURRENCY") or None)  # never assumed
    all_opco_roles: tuple = ("Administrator",)  # others see only their assigned OpCos (or ALL)

    @property
    def platform(self):
        return self.deployment_mode == "platform"
