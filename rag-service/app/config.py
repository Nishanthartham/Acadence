import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str = os.getenv("DATABASE_URL", "postgresql://acadence_app@localhost/acadence_db")
    public_key_path: str = os.getenv("JWT_PUBLIC_KEY_PATH", "/keys/public.pem")
    issuer: str = os.getenv("JWT_ISSUER", "acadence")
    audience: str = os.getenv("JWT_AUDIENCE", "acadence-api")
    provider: str = os.getenv("MODEL_PROVIDER", "local")
    api_key: str = os.getenv("OPENAI_API_KEY", "")
    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "")
    model_url: str = os.getenv("MODEL_BASE_URL", "https://api.openai.com/v1")
    ollama_url: str = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    nomic_offerings: frozenset[int] = frozenset(
        int(n) for n in os.getenv("NOMIC_OFFERING_IDS", "").split(",") if n.strip()
    )
    embedding_model: str = os.getenv("EMBEDDING_MODEL", "text-embedding-3-small")
    generation_model: str = os.getenv("GENERATION_MODEL", "gpt-4.1-mini")
    gemini_embedding_rpm: int = int(os.getenv("GEMINI_EMBEDDING_RPM", "90"))
    gemini_query_reserve: int = int(os.getenv("GEMINI_QUERY_RESERVE", "10"))
    dimensions: int = int(os.getenv("EMBEDDING_DIMENSIONS", "1536"))
    canvas_url: str = os.getenv("CANVAS_BASE_URL", "").rstrip("/")
    download_hosts: str = os.getenv("CANVAS_DOWNLOAD_HOSTS", "")
    whisper_model: str = os.getenv("WHISPER_MODEL_PATH", "")
    time_zone: str = os.getenv("COURSE_TIME_ZONE", "America/Chicago")
    diagnostics: bool = os.getenv("RAG_DIAGNOSTICS") == "1"
    max_bytes: int = 15 * 1024 * 1024


settings = Settings()
