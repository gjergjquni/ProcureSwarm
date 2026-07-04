from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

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

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def inference_api_key(self) -> str:
        return self.vultr_inference_api_key or self.vultr_api_key

    @property
    def use_live_llm(self) -> bool:
        """Live agents when we have an inference key and demo mode is off."""
        return bool(self.inference_api_key) and not self.demo_mode

    # Back-compat for older call sites
    @property
    def use_vultr(self) -> bool:
        return self.use_live_llm


@lru_cache
def get_settings() -> Settings:
    return Settings()
