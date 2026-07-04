from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_ENV = Path(__file__).resolve().parents[2] / ".env"
_ROOT_ENV = Path(__file__).resolve().parents[3] / ".env"
_ENV_FILES = tuple(str(p) for p in (_BACKEND_ENV, _ROOT_ENV) if p.is_file())


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_ENV_FILES or ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "sqlite+aiosqlite:///./procureswarm.db"
    redis_url: str = "redis://localhost:6379/0"

    # Vultr account (optional) + Serverless Inference (required for live agents)
    vultr_api_key: str = ""
    vultr_inference_api_key: str = ""
    vultr_inference_base_url: str = "https://api.vultrinference.com/v1"
    vultr_chat_model: str = "deepseek-ai/DeepSeek-V4-Flash"
    # DeepSeek-V4-Flash is reliable for structured JSON agent outputs on Vultr.
    # VultronRetriever models are retrieval-only — never used for agent reasoning.
    vultr_reasoning_model: str = "deepseek-ai/DeepSeek-V4-Flash"
    vultr_negotiation_model: str = "moonshotai/Kimi-K2.6"
    vultr_rerank_model: str = "vultr/VultronRetrieverFlash-Qwen3.5-0.8B"

    # Fallbacks when Vultr is unavailable
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_model: str = "google/gemini-2.5-flash"
    google_ai_api_key: str = ""

    demo_mode: bool = False
    secret_key: str = "dev-secret-key-change-in-production"
    cors_origins: str = "http://localhost:5173,http://localhost:3000"
    negotiation_max_rounds: int = 4
    negotiation_supplier_count: int = 4
    vultr_vector_collection_id: str = ""
    vultr_vector_collection_name: str = "procureswarm-enterprise-docs"

    # Public URL for webhook callbacks (n8n async mode)
    public_base_url: str = "http://localhost:8000"

    # Per-supplier n8n webhook URLs — external supplier agents (one workflow each)
    n8n_webhook_dell: str = ""
    n8n_webhook_lenovo: str = ""
    n8n_webhook_hp: str = ""
    n8n_webhook_apple: str = ""

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def inference_api_key(self) -> str:
        """Serverless Inference key only — never use VULTR_API_KEY (account key) here."""
        return self.vultr_inference_api_key.strip()

    @property
    def use_live_llm(self) -> bool:
        """Live agents when we have inference or account key to resolve one."""
        has_key = bool(
            self.vultr_inference_api_key or self.vultr_api_key
        )
        return has_key and not self.demo_mode

    # Back-compat for older call sites
    @property
    def use_vultr(self) -> bool:
        return self.use_live_llm


@lru_cache
def get_settings() -> Settings:
    return Settings()
