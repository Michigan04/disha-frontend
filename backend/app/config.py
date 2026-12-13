import hashlib
import os
from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
# Vercel sets VERCEL=1 in its functions; serverless defaults below follow it.
ON_VERCEL = bool(os.environ.get("VERCEL"))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", extra="ignore")

    # --- Database ---
    # For local dev: postgresql+psycopg://user:pass@localhost:5432/disha
    # For Neon: postgresql+psycopg://user:pass@ep-xxx.neon.tech/disha?sslmode=require
    # Vercel's Neon integration sets POSTGRES_URL; DATABASE_URL wins when both exist.
    database_url: str = Field("postgresql+psycopg://postgres:postgres@localhost:5432/disha",
                              validation_alias=AliasChoices("DATABASE_URL", "POSTGRES_URL"))
    # Connection pool per process. On Vercel a warm instance keeps one connection
    # (plus a few for bursts) to Neon's pooler; USE_NULL_POOL=true opens a fresh
    # connection for every request instead.
    use_null_pool: bool = False
    db_pool_size: int = 1 if ON_VERCEL else 5
    db_max_overflow: int = 4 if ON_VERCEL else 10

    @field_validator("database_url")
    @classmethod
    def _use_psycopg(cls, url: str) -> str:
        """Accept the plain URL Neon shows (postgres:// or postgresql://) and use psycopg 3."""
        url = url.strip()
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                return "postgresql+psycopg://" + url[len(prefix):]
        return url

    # --- Auth ---
    # Unset: derived from DATABASE_URL, so it is secret without extra set-up.
    # Set JWT_SECRET to keep sign-ins valid when the database URL changes.
    jwt_secret: str = ""
    jwt_expire_minutes: int = 720

    # --- CORS ---
    # Comma-separated list of allowed origins.
    # On Vercel, add your frontend URL, e.g. https://my-app.vercel.app
    cors_origins: str = "http://localhost:5173,http://localhost:4173"

    # --- Startup behaviour ---
    # Off by default on Vercel: set the database up once with `python -m app.bootstrap`.
    auto_migrate: bool = not ON_VERCEL
    auto_seed: bool = not ON_VERCEL
    # Seed the 60-student demo cohort (false = only admin + reference data)
    seed_demo_data: bool = True

    # --- Default admin account (created if the DB is empty) ---
    default_admin_email: str = "admin@disha.demo"
    default_admin_password: str = "disha123"
    default_admin_name: str = "Suresh Pillai"

    # --- Demo accounts shown on the sign-in page ---
    demo_password: str = "disha123"
    show_demo_accounts: bool = True

    # --- Passwords ---
    # false = stored as plain text (team's current choice for the demo).
    # true  = PBKDF2-SHA256 hashes; existing plain passwords keep working
    #         and are upgraded the next time each user signs in.
    hash_passwords: bool = False

    # --- Chatbot ---
    # If both model providers are unset, the frontend uses its built-in replies.
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = ""
    # --- Academic RAG embeddings ---
    embedding_model: str = "nomic-embed-text:v1.5"
    embedding_dimensions: int = 768
    embedding_timeout_seconds: int = 60
    openrouter_api_key: SecretStr = Field(default=SecretStr(""), repr=False)
    # Free OpenRouter models (no credits used). The first is tried first; OpenRouter
    # moves to the next one if it is rate-limited or down. Free models are limited by
    # OpenRouter (about 20 requests a minute, and a daily cap), so a busy demo can
    # still hit a limit; Disha then gives its built-in answer instead of an error.
    openrouter_model: str = "nvidia/nemotron-3-ultra-550b-a55b:free"
    openrouter_fallback_models: str = "nvidia/nemotron-3.5-super-vl:free,meta/muse-ember-1.1:free"
    openrouter_timeout_seconds: int = 25
    # Google Gemini (AI Studio key). Used as a second cloud provider for chat answers;
    # embeddings stay on OpenRouter so stored passage vectors keep one vector space.
    gemini_api_key: SecretStr = Field(default=SecretStr(""), repr=False)
    # Flash-Lite answers in 2-3 s on the free tier; full Flash often took 30-60 s.
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_fallback_models: str = "gemini-3.1-flash-lite"
    gemini_timeout_seconds: int = 15
    # Cloud providers tried in order when Ollama is not used; providers without a key
    # are skipped. Production (Vercel) prefers OpenRouter's free models and falls back
    # to Gemini; local development prefers Gemini and falls back to OpenRouter.
    llm_provider_order: str = "openrouter,gemini" if ON_VERCEL else "gemini,openrouter"
    # Seconds one generation attempt may spend across all providers. The graph can
    # retry once, and Vercel stops the function at 60 s, so keep two attempts under it.
    llm_attempt_budget_seconds: int = 26 if ON_VERCEL else 60
    # Free OpenRouter embedding model. Vercel has no Ollama, so passages also carry this
    # vector (academic_knowledge_chunks.embedding_remote) and questions are embedded with it.
    openrouter_embedding_model: str = "nvidia/nemotron-3.5-embed-1b:free"
    openrouter_embedding_dimensions: int = 1024
    mcp_host: str = "127.0.0.1"
    mcp_port: int = 8001
    # Set MCP_URL to the reachable MCP endpoint; the local default is the MCP server above.
    mcp_url: str = "http://127.0.0.1:8001/mcp"

    @model_validator(mode="after")
    def _default_jwt_secret(self):
        if not self.jwt_secret:
            self.jwt_secret = hashlib.sha256(("disha-jwt:" + self.database_url).encode()).hexdigest()
        return self

    @property
    def cors_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


def _secret(settings, name: str) -> str:
    value = getattr(settings, name, None)
    if value is None:
        return ""
    if isinstance(value, SecretStr):
        value = value.get_secret_value()
    return str(value).strip()


def cloud_providers(settings) -> list[str]:
    """Cloud chat providers that have a key, in the order to try them."""
    keys = {"openrouter": _secret(settings, "openrouter_api_key"),
            "gemini": _secret(settings, "gemini_api_key")}
    default = "openrouter,gemini" if ON_VERCEL else "gemini,openrouter"
    order = str(getattr(settings, "llm_provider_order", default) or default)
    names = [name.strip().lower() for name in order.split(",") if name.strip()]
    # A provider left out of the order is still used last when it has a key.
    names += [name for name in keys if name not in names]
    return [name for name in dict.fromkeys(names) if keys.get(name)]


@lru_cache
def get_settings() -> Settings:
    return Settings()
