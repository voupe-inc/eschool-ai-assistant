from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "eschool.ug Parent Search Assistant"
    eschool_base_url: str = "https://eschool.ug"
    eschool_search_path: str = "/find-schools/search"
    http_timeout_seconds: float = 12.0
    max_detail_fetches: int = 5
    log_level: str = "INFO"
    user_agent: str = "EschoolParentAssistant/1.0 (+reference-search)"

    # LLM settings (for Layer 2 structured extraction)
    llm_api_key: str = ""
    llm_model: str = "gpt-4o-mini"
    llm_base_url: str | None = None


settings = Settings()
