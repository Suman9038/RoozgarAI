from pydantic_settings import BaseSettings, SettingsConfigDict
from dotenv import load_dotenv
from pathlib import Path

DIR = Path(__file__).resolve().parent.parent.parent
load_dotenv(DIR/".env")

class Settings(BaseSettings):
    # LLM API
    GROQ_API_KEY: str = ""
    GEMINI_API_KEY: str = ""

    # LLM MODELS
    GROQ_MODELS: str = "llama-3.3-70b-versatile"
    GEMINI_MODELS: str = "gemini-2.5-flash"
    OLLAMA_MODEL: str = "qwen2.5-coder:1.5b"
    OLLAMA_BASE_URL: str = "http://localhost:11434"

    # LOCAL DATABASE
    DATABASE_URL: str




    model_config = SettingsConfigDict(
        env_file=DIR / ".env",
        extra="ignore"
    )

settings = Settings()