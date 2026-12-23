"""A private demo family per visitor (ADR-020), each in its own store directory (ADR-021)."""

import asyncio
import logging
import re
import secrets
import shutil
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .api.deps import SANDBOX_PREFIX, AppState
from .config import SANDBOX_IP_WINDOW_S, Settings
from .llm.budget import DailyBudget, DailyBudgetSpent
from .openstate import close_household, open_household

log = logging.getLogger(__name__)

MARKER = ".wegotchu-sandbox"
_SANDBOX_NAME = re.compile(r"[0-9a-f]{16}")


def _owned_leftover(path: Path) -> bool:
    """True only for a directory this module made: hex name plus a marker holding that name."""
    if path.is_symlink() or not path.is_dir() or not _SANDBOX_NAME.fullmatch(path.name):
        return False
    try:
        return (path / MARKER).read_text(encoding="utf-8").strip() == path.name
    except OSError:
        return False


class SandboxError(Exception):
    status = 400


class SandboxFull(SandboxError):
    status = 503

    def __init__(self):
        super().__init__("demo is full, try again soon")


class SandboxRateLimited(SandboxError):
    status = 429

    def __init__(self):
        super().__init__("too many demos from this address, try again later")


class SandboxEnded(SandboxError):
    status = 401

    def __init__(self):
        super().__init__("this demo has ended")


class QuotaSpent(Exception):
    """A demo used up its runs or its chat messages."""

    status = 429

    def __init__(self, kind: str, limit: int):
        self.kind = kind
        label = "runs" if kind == "run" else "chat messages"
        super().__init__(f"this demo allows {limit} {label}; start a new demo to try more")


class SandboxQuota:
    """What one demo family may still do: a fixed number of runs and chat messages."""

    def __init__(self, runs: int, chats: int):
        self.runs = runs
        self.chats = chats
        self._runs_used = 0
        self._chats_used = 0

    def spend_run(self) -> None:
        if self._runs_used >= self.runs:
            raise QuotaSpent("run", self.runs)
        self._runs_used += 1

    def spend_chat(self) -> None:
        if self._chats_used >= self.chats:
            raise QuotaSpent("chat", self.chats)
        self._chats_used += 1


def _pick_ai(live: Settings, budget: DailyBudget) -> tuple[Settings, str]:
    """Live when the owner allows it, the provider has a key and today's allowance remains."""
    provider = live.llm_provider
    key = getattr(live, f"{provider}_api_key", "") if provider != "mock" else ""
    if live.demo_live_ai and key.strip():
        try:
            budget.ensure_available()
        except DailyBudgetSpent:
            pass
        else:
            return live, "live"
    return live.model_copy(update={"llm_provider": "mock"}), "practice"


def choose_ai(state: AppState) -> tuple[Settings, str | None]:
    """The settings one run or chat uses and, for a demo only, the label to show: live or practice."""
    if state.sandbox is None:
        return state.settings, None
    return _pick_ai(state.live_settings, state.budget)


@dataclass
class _Live:
    state: AppState
    expires_at: datetime


class Sandboxes:
    """Create, route to, expire and remove visitor sandboxes.

    Every sandbox is built by `open_household` from the seed in `<root>/<id>`, so it has its
    own household, auth and private stores and shares nothing with the main household.
    """

    def __init__(self, settings: Settings, seed, seed_dir: Path, embedder, root: Path):
        self.settings = settings
        self.seed = seed
        self.seed_dir = seed_dir
        self.embedder = embedder
        self.root = root
        self._live: dict[str, _Live] = {}
        self._building: set[str] = set()
        self._hits: dict[str, list[datetime]] = {}
        self._lock = asyncio.Lock()
        self._swept = False
        # One site-wide count of live calls, kept in memory (it starts again at a restart).
        self.budget = DailyBudget(None, settings.demo_daily_live_calls, lambda: ZoneInfo("UTC"))

    def new_demo_ai(self) -> str:
        """What a demo started now would use: live or practice."""
        return _pick_ai(self.settings, self.budget)[1]

    def live(self) -> int:
        return len(self._live)

    async def create(self, client_ip: str, now: datetime) -> tuple[str, str, str]:
        """Build a sandbox and return (sandbox id, public token, the visitor's person id)."""
        sandbox_id = await self._reserve(client_ip, now)
        directory = self.root / sandbox_id
        state: AppState | None = None
        try:
            directory.mkdir(parents=True)
            (directory / MARKER).write_text(sandbox_id, encoding="utf-8")
            (directory / "imports").mkdir()
            state = await open_household(
                directory,
                self._sandbox_settings(directory),
                self.seed,
                self.seed_dir,
                self.embedder,
                imports_dir=directory / "imports",
                sandbox=sandbox_id,
            )
            state.budget = self.budget
            state.quota = SandboxQuota(
                self.settings.demo_runs_per_sandbox, self.settings.demo_chats_per_sandbox
            )
            state.live_settings = self.settings
            visitor = next(p for p in self.seed.household.people if p.admin and p.has_agent)
            _, inner = await state.auth.mint_token(visitor.id)
        except BaseException:
            try:
                if state is not None:
                    await close_household(state)
            finally:
                self._building.discard(sandbox_id)
                await asyncio.to_thread(self.remove_directory, directory)
            raise
        ttl = timedelta(minutes=self.settings.demo_sandbox_ttl_min)
        self._live[sandbox_id] = _Live(state, now + ttl)
        self._building.discard(sandbox_id)
        return sandbox_id, f"{SANDBOX_PREFIX}{sandbox_id}_{inner}", visitor.id

    def resolve(self, credential: str, now: datetime) -> AppState | None:
        """The live, unexpired sandbox a `wgd_<id>_<inner>` credential names, else None."""
        if not credential.startswith(SANDBOX_PREFIX):
            return None
        entry = self._live.get(credential.removeprefix(SANDBOX_PREFIX).partition("_")[0])
        if entry is None or now >= entry.expires_at:
            return None
        return entry.state

    async def sweep(self, now: datetime) -> None:
        """Close and remove expired sandboxes; the first call also clears crash leftovers."""
        expired = [sid for sid, entry in self._live.items() if now >= entry.expires_at]
        entries = [(sid, self._live.pop(sid)) for sid in expired]
        stale: list[Path] = []
        if not self._swept:
            self._swept = True
            if self.root.is_dir():
                # No await between this listing and the reads of `_live`/`_building`.
                keep = set(self._live) | self._building | set(expired)
                stale = [
                    p for p in self.root.iterdir() if p.name not in keep and _owned_leftover(p)
                ]
        for sid, entry in entries:
            try:
                await close_household(entry.state)
            except Exception as err:  # noqa: BLE001 - keep closing the rest
                # Class name only: an engine message may quote private data.
                log.error("closing an expired demo failed (%s)", type(err).__name__)
            await asyncio.to_thread(self.remove_directory, self.root / sid)
        for path in stale:
            await asyncio.to_thread(self.remove_directory, path)
        window = timedelta(seconds=SANDBOX_IP_WINDOW_S)
        self._hits = {
            ip: kept
            for ip, hits in self._hits.items()
            if (kept := [t for t in hits if now - t < window])
        }

    async def close_all(self) -> None:
        """Close every sandbox; the directories stay for the next start's first sweep."""
        entries, self._live = list(self._live.values()), {}
        for entry in entries:
            try:
                await close_household(entry.state)
            except Exception as err:  # noqa: BLE001 - keep closing the rest
                # Class name only: an engine message may quote private data.
                log.error("closing a demo failed (%s)", type(err).__name__)

    def remove_directory(self, path: Path) -> None:
        """Remove one sandbox directory, only when it sits directly under the root."""
        try:
            if path.is_symlink() or path.resolve().parent != self.root.resolve():
                log.error("refusing to remove %s: not a sandbox directory", path)
                return
            if path.is_dir():
                shutil.rmtree(path)
        except OSError:
            log.exception("removing the demo directory %s failed", path.name)

    async def _reserve(self, client_ip: str, now: datetime) -> str:
        window = timedelta(seconds=SANDBOX_IP_WINDOW_S)
        async with self._lock:
            hits = [t for t in self._hits.get(client_ip, []) if now - t < window]
            if len(hits) >= self.settings.demo_sandbox_per_ip:
                raise SandboxRateLimited
            if len(self._live) + len(self._building) >= self.settings.demo_sandbox_max:
                raise SandboxFull
            self._hits[client_ip] = [*hits, now]
            sandbox_id = secrets.token_hex(8)
            self._building.add(sandbox_id)
            return sandbox_id

    def _sandbox_settings(self, directory: Path) -> Settings:
        return self.settings.model_copy(
            update={
                "data_dir": directory,
                "keys_dir": None,
                "imports_dir": directory / "imports",
                "llm_provider": "mock",
                "google_client_id": "",
                "google_client_secret": "",
                "google_redirect_uri": "",
                "allow_reset": False,
                "demo_guests": False,
                "start_empty": False,
            }
        )
