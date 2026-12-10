from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "SmartPost AI"
    app_access_token: str = ""
    smartpost_ui_password: str = ""
    database_url: str = "sqlite:///./smartpost.db"
    llm_provider: str = "ollama"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5vl:3b"
    google_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    tavily_api_key: str = ""
    langsmith_api_key: str = ""
    langchain_tracing_v2: bool = False
    langchain_project: str = "smartpost-ai"
    token_encryption_key: str = ""
    linkedin_client_id: str = ""
    linkedin_client_secret: str = ""
    linkedin_redirect_uri: str = ""
    public_base_url: str = ""
    frontend_url: str = "http://localhost:8501"
    linkedin_scopes: str = "openid profile w_member_social"
    linkedin_api_version: str = "202609"
    max_upload_mb: int = 10

    @property
    def scope_list(self) -> list[str]:
        return self.linkedin_scopes.split()


@lru_cache
def get_settings() -> Settings:
    return Settings()
