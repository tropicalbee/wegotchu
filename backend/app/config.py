"""Application configuration, loaded from the project-local .env file."""

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_MODELS = {
    "mock": "replay",
    "nvidia": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
    "groq": "openai/gpt-oss-120b",
    "gemini": "gemini-3.5-flash-lite",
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
BUSY_FIX = "wegotchu is working on a fix. Try again in a minute."

PROVIDER_KEY_NOTICE = (
    "A real family needs an AI provider key. With LLM_PROVIDER=mock the app only plans for "
    "the made-up example family. Groq and Gemini both have free tiers: set "
    f"LLM_PROVIDER=groq and {PROVIDER_KEY_ENV['groq']}, or LLM_PROVIDER=gemini and "
    f"{PROVIDER_KEY_ENV['gemini']}, in the .env file in the project folder, then restart "
    "the server."
)

COST_REASSIGN = 2.0
COST_MOVE_MOVABLE = 3.0
COST_DROP_DROPPABLE = 4.0
COST_PER_TRAVEL_MIN = 0.1
COST_PER_EXTRA_PERSON = 1.0
FAIRNESS_WEIGHT = 1.5
LEDGER_HALF_LIFE_DAYS = 14
OVERLOAD_WINDOW_DAYS = 28
OVERLOAD_MIN_COVERS = 3
LEDGER_HISTORY_ROWS = 12
PLAN_REMINDER_MINUTES = 60
PLAN_REMINDER_CHECK_S = 60
PLAN_FALLBACK_OPEN_HOURS = 72
UNKNOWN_TRAVEL_MINUTES = 30
QUERY_MAX_LIMIT = 50
QUERY_TIMEOUT_MS = 500
QUERY_QUEUE_WAIT_MS = 1000
EXPLORER_PER_MEMBER = 1
EXPLORER_TOTAL = 2
MAX_EVENT_STREAMS_PER_MEMBER = 6
LLM_REQUEST_TIMEOUT_S = 60
RUN_DEADLINE_S = 300
RUN_CALLS_PER_HOUR = 30
RUN_WINDOW_S = 3600
QUERY_CALLS_PER_MINUTE = 20
CHAT_CALLS_PER_MINUTE = 20
FEED_CALLS_PER_MINUTE = 60
JOIN_CALLS_PER_WINDOW = 10
JOIN_WINDOW_S = 900
RECOVER_CALLS_PER_WINDOW = 10
RECOVER_WINDOW_S = 900
STATUS_CALLS_PER_WINDOW = 120
STATUS_WINDOW_S = 60
INVITE_TTL_HOURS = 24
FEED_WINDOW_S = 60
QUERY_WINDOW_S = 60
CHAT_WINDOW_S = 60
SETUP_CALLS_PER_WINDOW = 10
SETUP_WINDOW_S = 900
GUEST_CALLS_PER_WINDOW = 5
GUEST_WINDOW_S = 3600
GUEST_TTL_HOURS = 24
GUEST_RUNS_PER_HOUR = 10
GUEST_RUN_WINDOW_S = 3600
SANDBOX_IP_WINDOW_S = 3600
SANDBOX_SWEEP_S = 60
TOKEN_LIFETIME_DAYS = 90
TOKEN_ABSOLUTE_DAYS = 365
TOKEN_REFRESH_AFTER_HOURS = 24
TOKEN_LAST_USED_WRITE_HOURS = 1
DEVICE_LINK_TTL_MINUTES = 15
DEVICE_LINK_CALLS_PER_WINDOW = 5
DEVICE_LINK_WINDOW_S = 3600
MAX_FINISHED_RUNS = 50
PUSH_TIMEOUT_S = 10
PUSH_TTL_S = 86_400
MAX_IMPORT_OCCURRENCES = 500
MAX_RRULE_COUNT = 1000
MAX_RRULE_STEPS = 200_000
MAX_CALENDAR_EVENTS = 1000
IMPORT_CALLS_PER_HOUR = 20
IMPORT_WINDOW_S = 3600
MAX_JSON_BODY_BYTES = 65_536
MAX_IMPORTS_DIR_BYTES = 52_428_800
DEFAULT_EVENT_MINUTES = 60
CALENDAR_SYNC_MINUTES = 60
CALENDAR_SYNC_JITTER_S = 300
CALENDAR_FETCH_TIMEOUT_S = 10
CALENDAR_FETCH_MAX_BYTES = 1_048_576
MAX_UPLOAD_BODY_BYTES = CALENDAR_FETCH_MAX_BYTES + 65_536
CALENDAR_FETCH_MAX_REDIRECTS = 3
CALENDAR_SYNC_CALLS_PER_HOUR = 6
CALENDAR_SYNC_WINDOW_S = 3600
MAX_MANUAL_COMMITMENTS = 100
RELEVANT_WINDOW_MINUTES = 120
MAX_PREFERENCES = 10
MAX_LIMITS = 10
MAX_MEMORIES = 5
TITLE_PROMPT_CHARS = 80
MIN_SECRET_CHARS = 3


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
    # One AI call a person is waiting on, tries and waits included; raise it for a slow model.
    llm_interactive_timeout_s: float = Field(default=45, gt=0)
    # guided: the coordinator follows the graph-driven procedure; llm: the model picks each step.
    coordinator: Literal["guided", "llm"] = "guided"
    llm_daily_calls: int = Field(default=400, ge=0)
    relate_snapshot_format: str = "json"
    data_dir: Path = Path("relate-data")
    imports_dir: Path = Path("imports")
    keys_dir: Path | None = None
    port: int = 8000
    bind_host: str = "0.0.0.0"
    trust_proxy: bool = False
    trust_proxy_hops: int = 1
    demo_guests: bool = False
    demo_sandbox: bool = False
    demo_sandbox_max: int = Field(20, ge=1)
    demo_sandbox_ttl_min: int = Field(60, ge=1)
    demo_sandbox_per_ip: int = Field(3, ge=1)
    demo_sandbox_dir: Path | None = None
    demo_live_ai: bool = False
    demo_runs_per_sandbox: int = Field(5, ge=1)
    demo_chats_per_sandbox: int = Field(20, ge=1)
    demo_daily_live_calls: int = Field(400, ge=1)
    start_empty: bool = False
    allow_reset: bool = False
    enable_docs: bool = False
    public_base_url: str = "http://localhost:8000"
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = ""
    frontend_url: str = "http://localhost:5173"
    public_app_url: str = "http://localhost:5173"
    cors_origins: list[str] = ["http://localhost:5173"]

    def resolved_keys_dir(self, data_dir: Path) -> Path:
        return self.keys_dir if self.keys_dir is not None else data_dir / "keys"

    @property
    def effective_model(self) -> str:
        return self.llm_model or DEFAULT_MODELS[self.llm_provider]

    @property
    def needs_provider_key(self) -> bool:
        return self.start_empty and self.llm_provider == "mock"


COORDINATOR_MAX_STEPS = 12

MAX_DECLINE_RETRIES = 2
DECLINE_REASON_MAX_CHARS = 200
