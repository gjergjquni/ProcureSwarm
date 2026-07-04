from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "sqlite+aiosqlite:///./procureswarm.db"
    redis_url: str = "redis://localhost:6379/0"
    vultr_api_key: str = ""
    vultr_inference_base_url: str = "https://api.vultrinference.com/v1"
    vultr_chat_model: str = "qwen2.5-32b-instruct"
    vultr_rerank_model: str = "vultr/VultronRetrieverFlash-Qwen3.5-0.8B"
    demo_mode: bool = True
    secret_key: str = "dev-secret-key-change-in-production"
    cors_origins: str = "http://localhost:5173,http://localhost:3000"
    negotiation_max_rounds: int = 4
    negotiation_supplier_count: int = 4

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def use_vultr(self) -> bool:
        return bool(self.vultr_api_key) and not self.demo_mode


@lru_cache
def get_settings() -> Settings:
    return Settings()
