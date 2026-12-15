import os
from dataclasses import dataclass

@dataclass(frozen=True)
class Settings:
    database_url: str = os.getenv('DATABASE_URL', 'postgresql://acadence_app@localhost/acadence_db')
    public_key_path: str = os.getenv('JWT_PUBLIC_KEY_PATH', '/keys/public.pem')
    issuer: str = os.getenv('JWT_ISSUER', 'acadence')
    audience: str = os.getenv('JWT_AUDIENCE', 'acadence-api')
    provider: str = os.getenv('MODEL_PROVIDER', 'local')
    api_key: str = os.getenv('OPENAI_API_KEY', '')
    gemini_api_key: str = os.getenv('GEMINI_API_KEY', '')
    model_url: str = os.getenv('MODEL_BASE_URL', 'https://api.openai.com/v1')
    embedding_model: str = os.getenv('EMBEDDING_MODEL', 'text-embedding-3-small')
    generation_model: str = os.getenv('GENERATION_MODEL', 'gpt-4.1-mini')
    dimensions: int = int(os.getenv('EMBEDDING_DIMENSIONS', '1536'))
    canvas_url: str = os.getenv('CANVAS_BASE_URL', '').rstrip('/')
    download_hosts: str = os.getenv('CANVAS_DOWNLOAD_HOSTS', '')
    max_bytes: int = 15 * 1024 * 1024

settings = Settings()
