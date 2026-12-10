"""Application configuration, loaded from the project-local .env file."""

from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_MODELS = {
    "mock": "replay",
    "nvidia": "meta/llama-3.3-70b-instruct",
    "groq": "llama-3.3-70b-versatile",
    "gemini": "gemini-2.5-flash",
}

PROVIDER_BASE_URLS = {
    "nvidia": "https://integrate.api.nvidia.com/v1",
    "groq": "https://api.groq.com/openai/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/",
}
PROVIDER_DEFAULT_MODELS = {name: DEFAULT_MODELS[name] for name in PROVIDER_BASE_URLS}
PROVIDER_KEY_ENV = {
    "nvidia": "NVIDIA_API_KEY",
    "groq": "GROQ_API_KEY",
    "gemini": "GEMINI_API_KEY",
}

COST_REASSIGN = 2.0
COST_MOVE_MOVABLE = 3.0
COST_DROP_DROPPABLE = 4.0
COST_PER_TRAVEL_MIN = 0.1
COST_PER_EXTRA_PERSON = 1.0
FAIRNESS_WEIGHT = 1.5
LEDGER_HALF_LIFE_DAYS = 14
OVERLOAD_WINDOW_DAYS = 28
OVERLOAD_MIN_COVERS = 3


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[2] / ".env", extra="ignore"
    )

    llm_provider: Literal["mock", "nvidia", "groq", "gemini"] = "mock"
    nvidia_api_key: str = ""
    groq_api_key: str = ""
    gemini_api_key: str = ""
    llm_model: str = ""
    embeddings: Literal["local", "mock"] = "local"
    llm_max_calls_per_run: int = 40
    relate_snapshot_format: str = "json"
    data_dir: Path = Path("relate-data")
    imports_dir: Path = Path("imports")
    port: int = 8000
    allow_reset: bool = False

    @property
    def effective_model(self) -> str:
        return self.llm_model or DEFAULT_MODELS[self.llm_provider]


COORDINATOR_MAX_STEPS = 12
