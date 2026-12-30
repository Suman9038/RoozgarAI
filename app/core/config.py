from pathlib import Path
from dotenv import load_dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict

DIR = Path(__file__).resolve().parent.parent.parent
load_dotenv(DIR / ".env")


class Settings(BaseSettings):
    # LLM API
    GROQ_API_KEY: str = ""
    GEMINI_API_KEY: str = ""
    FREE_LLM_API_KEY: str = ""

    # LLM MODELS
    GROQ_MODELS: str = "llama-3.3-70b-versatile"
    GEMINI_MODELS: str = "gemini-3.1-flash-lite"
    OLLAMA_MODEL: str = "qwen2.5-coder:1.5b"
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    HF_MODELS: str = "Qwen3.5-2B"
    HF_BASE_URL: str = "http://localhost:8000/v1"
    FREE_LLM_API_BASE_URL: str = "http://127.0.0.1:31415/v1"
    USE_LOCAL_HF_GREETING: bool = True

    # DATABASE
    DATABASE_URL: str

    # REDIS
    LOCAL_REDIS_URL: str = "redis://localhost:6379/0"

    # AUTH
    JWT_SECRET_KEY: str
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # Email SMTP
    VERIFICATION_URL: str = "http://localhost:8000"
    MAIL_USERNAME:str
    MAIL_PASSWORD:str
    MAIL_FROM:str
    MAIL_PORT:int
    MAIL_SERVER:str
    MAIL_FROM_NAME:str
    MAIL_STARTTLS:bool
    MAIL_SSL_TLS:bool

    # APPWRITE STORAGE — Project 1 (banners, social)
    APPWRITE_PROJECT_ID:str
    APPWRITE_API_KEY:str
    APPWRITE_ENDPOINT:str
    APPWRITE_BUCKET_ID:str
    # APPWRITE STORAGE — Project 2 (docs, logos); optional, falls back to Project 1 when all unset
    APPWRITE_PROJECT_ID_2: str 
    APPWRITE_API_KEY_2: str 
    APPWRITE_ENDPOINT_2: str 
    APPWRITE_BUCKET_ID_2: str 

    # CLOUDFLARE WORKERS AI (Asset B social image generation)
    CLOUDFLARE_ACCOUNT_ID: str 
    CLOUDFLARE_WORKER_API_TOKEN: str 
    CLOUDFLARE_IMAGE_MODEL: str = "@cf/black-forest-labs/flux-2-klein-4b"


    model_config = SettingsConfigDict(
        env_file=DIR / ".env",
        extra="ignore",
    )


settings = Settings()
