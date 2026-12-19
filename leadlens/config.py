"""Centralized environment configuration; load secrets only at runtime."""
from __future__ import annotations

import os
from dataclasses import dataclass
from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    llm_api_key: str = ""
    llm_base_url: str = "https://api.groq.com/openai/v1"
    llm_model: str = "openai/gpt-oss-120b"
    input_price: float = 0.33
    output_price: float = 0.71
    tavily_api_key: str = ""
    max_pages: int = 9
    max_context_chars: int = 14500
    nav_timeout: float = 20
    render_wait_ms: int = 900
    request_delay: float = 0.8
    api_timeout: float = 60
    max_api_attempts: int = 3
    max_searches: int = 6
    llm_min_interval: float = 20
    recovery_pass: bool = True
    max_discovery_pages: int = 3
    chromium_executable: str = ""
    headed: bool = False

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        return cls(
            llm_api_key=os.getenv("GROQ_API_KEY", "").strip() or os.getenv("LLM_API_KEY", "").strip(),
            llm_base_url=os.getenv("LLM_BASE_URL", "https://api.groq.com/openai/v1").rstrip("/"),
            llm_model=os.getenv("LLM_MODEL", "openai/gpt-oss-120b"),
            input_price=float(os.getenv("LLM_INPUT_USD_PER_MILLION", "0.33")),
            output_price=float(os.getenv("LLM_OUTPUT_USD_PER_MILLION", "0.71")),
            tavily_api_key=os.getenv("TAVILY_API_KEY", "").strip(),
            max_pages=int(os.getenv("MAX_PAGES", "9")),
            max_context_chars=int(os.getenv("MAX_CONTEXT_CHARS", "14500")),
            nav_timeout=float(os.getenv("NAV_TIMEOUT_SECONDS", "20")),
            render_wait_ms=int(os.getenv("RENDER_WAIT_MS", "900")),
            request_delay=float(os.getenv("REQUEST_DELAY_SECONDS", "0.8")),
            api_timeout=float(os.getenv("API_TIMEOUT_SECONDS", "60")),
            max_api_attempts=int(os.getenv("MAX_API_ATTEMPTS", "3")),
            max_searches=int(os.getenv("MAX_SEARCHES_PER_DOMAIN", "6")),
            llm_min_interval=float(os.getenv("LLM_MIN_INTERVAL_SECONDS", "20")),
            recovery_pass=os.getenv("RECOVERY_PASS", "true").strip().lower() in {"1", "true", "yes"},
            max_discovery_pages=int(os.getenv("MAX_DISCOVERY_PAGES", "3")),
            chromium_executable=os.getenv("CHROMIUM_EXECUTABLE", "").strip(),
        )

    def validate(self) -> None:
        if not self.llm_api_key:
            raise ValueError("Set GROQ_API_KEY (or LLM_API_KEY) in .env.")
        if not self.llm_base_url.startswith("https://"):
            raise ValueError("LLM_BASE_URL must use HTTPS.")
        if self.input_price < 0 or self.output_price < 0:
            raise ValueError("Token prices must be non-negative.")
        if not 1 <= self.max_pages <= 20 or not 2000 <= self.max_context_chars <= 100000:
            raise ValueError("MAX_PAGES must be 1–20; MAX_CONTEXT_CHARS must be 2000–100000.")
        if not 1 <= self.max_api_attempts <= 5 or not 0 <= self.max_searches <= 10:
            raise ValueError("MAX_API_ATTEMPTS must be 1–5; MAX_SEARCHES_PER_DOMAIN must be 0–10.")
        if not 1 <= self.nav_timeout <= 120 or not 1 <= self.api_timeout <= 300:
            raise ValueError("Navigation/API timeouts are out of range.")
        if not 0 <= self.llm_min_interval <= 120 or not 0 <= self.max_discovery_pages <= 5:
            raise ValueError("LLM_MIN_INTERVAL_SECONDS or MAX_DISCOVERY_PAGES out of range.")
        if not 0 <= self.render_wait_ms <= 10000 or not 0 <= self.request_delay <= 10:
            raise ValueError("Render wait or request delay is out of range.")
