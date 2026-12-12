"""Configuracion centralizada leida desde variables de entorno."""

from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Parametros de runtime para desarrollo local privacy-first."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    ollama_model: str = "gemma3:4b"
    llm_base_url: str = "http://llm-engine:11434"
    llm_timeout_seconds: int = 120
    mock_llm: bool = False

    max_upload_mb: int = 10
    whisper_model: str = "base"

    sqlite_path: str = "/data/db/clinicbrief.sqlite"
    upload_dir: str = "/data/uploads"
    dci_catalog_path: str = "/app/data/pnume_medicamentos.csv"
    ipress_catalog_path: str = "/app/data/ipress_lima.csv"
    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    """Retorna configuracion cacheada."""
    return Settings()
