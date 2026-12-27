from functools import lru_cache
from typing import Optional
from langchain_core.runnables import Runnable
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_groq import ChatGroq
from langchain_ollama import ChatOllama
from langchain_openai import ChatOpenAI

from app.core.config import settings
from app.core.logger import logger

# shortcut: static provider order (Groq -> Ollama -> hf -> Gemini); when to upgrade: dynamic latency/health-check routing if free tiers saturate.


def get_groq_llm(model: Optional[str] = None, temperature: float = 0.7) -> Optional[ChatGroq]:
    """Returns ChatGroq if API key is configured, else None."""
    api_key = settings.GROQ_API_KEY
    if not api_key:
        return None
    return ChatGroq(
        model=model or settings.GROQ_MODELS,
        groq_api_key=api_key,
        temperature=temperature,
    )


def get_ollama_llm(model: Optional[str] = None, temperature: float = 0.7) -> ChatOllama:
    """Returns local ChatOllama instance (runs on localhost, no API key required)."""
    return ChatOllama(
        model=model or settings.OLLAMA_MODEL,
        base_url=settings.OLLAMA_BASE_URL,
        temperature=temperature,
        num_gpu=-1, 
        num_thread=2,
    )


def get_gemini_llm(model: Optional[str] = None, temperature: float = 0.7) -> Optional[ChatGoogleGenerativeAI]:
    """Returns ChatGoogleGenerativeAI if API key is configured, else None."""
    api_key = settings.GEMINI_API_KEY
    if not api_key:
        return None
    return ChatGoogleGenerativeAI(
        model=model or settings.GEMINI_MODELS,
        google_api_key=api_key,
        temperature=temperature,
    )

def get_hf_llm(model: Optional[str] = None, temperature: float = 0.7) -> Optional[ChatOpenAI]:
    """Returns ChatOpenAI if API key is configured, else None."""
    return ChatOpenAI(
        base_url=settings.HF_BASE_URL,
        api_key="not-needed",
        model=model or settings.HF_MODELS,
        temperature=temperature,
    )


def get_llm_with_fallback(temperature: float = 0.7) -> Runnable:
    """
    Creates LangChain Runnable with fallback order: Groq -> Ollama -> Gemini.
    Uses LangChain native .with_fallbacks().
    """
    providers = []

    # Priority 1: Groq (ultra fast cloud)
    groq = get_groq_llm(temperature=temperature)
    if groq:
        providers.append(groq)

    # Priority 2: hf (high rate-limit cloud fallback)
    hf= get_hf_llm(temperature=temperature)
    providers.append(hf)

    # Priority 3: Ollama (local zero-cost fallback)
    ollama = get_ollama_llm(temperature=temperature)
    providers.append(ollama)

    # Priority 4: Gemini (high rate-limit cloud fallback)
    gemini = get_gemini_llm(temperature=temperature)
    if gemini:
        providers.append(gemini)

    if not providers:
        raise ValueError("No LLM provider configured.")

    primary = providers[0]
    fallbacks = providers[1:]

    if not fallbacks:
        return primary

    logger.info(f"LLM fallback chain configured: {primary.__class__.__name__} -> {[f.__class__.__name__ for f in fallbacks]}")
    return primary.with_fallbacks(fallbacks=fallbacks)


@lru_cache(maxsize=1)
def get_llm() -> Runnable:
    """Cached singleton for default conversational LLM (temp 0.7)."""
    return get_llm_with_fallback(temperature=0.7)


@lru_cache(maxsize=1)
def get_fast_llm() -> Runnable:
    """Cached low-temperature LLM for routing and slot extraction or intent detection (temp 0.1)."""
    return get_llm_with_fallback(temperature=0.1)


class LLMModels:
    """Class wrapper providing static access to individual models and the fallback chain."""
    get_groq_llm = staticmethod(get_groq_llm)
    get_hf_llm = staticmethod(get_hf_llm)
    get_ollama_llm = staticmethod(get_ollama_llm)
    get_gemini_llm = staticmethod(get_gemini_llm)
    get_llm = staticmethod(get_llm)
    get_fast_llm = staticmethod(get_fast_llm)
