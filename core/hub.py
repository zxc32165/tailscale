"""
Hub central — agrega estado das plataformas e faz broadcast pros
clientes WS conectados ao dashboard.

Threading model:
  - LightCapture roda em thread propria (sincrono).
  - FastAPI roda em event loop async.
  - Bridge: callbacks do LightCapture chamam Hub.publish_round() (thread
    qualquer); a publicacao usa loop.call_soon_threadsafe() pra agendar
    broadcast no loop async.

Uso:
    hub = Hub()
    hub.register("brabet", "wss://...")
    hub.attach_loop(loop)              # FastAPI lifespan startup

    # Numa thread (LightCapture callback):
    hub.publish_round("brabet", 1.42)

    # No async (websocket handler):
    q = hub.subscribe()
    try:
        while True:
            event = await q.get()
            await ws.send_json(event)
    finally:
        hub.unsubscribe(q)
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections import deque
from typing import Optional

from core.platform_normalize import normalize_platform

# Type-only — LightCapture so e usado em set_capture()
try:
    from src.ws.light_capture import LightCapture  # noqa: F401
except Exception:
    LightCapture = None  # type: ignore[assignment,misc]


# Tamanhos de buffer
HISTORY_PER_PLATFORM = 200      # ultimos N rounds em memoria
SUBSCRIBER_QUEUE_SIZE = 100     # backlog antes de comecar a descartar


# ── Estado por plataforma ────────────────────────────────────────────────

class PlatformState:
    """Estado in-memory de 1 plataforma."""

    def __init__(self, name: str, ws_url: str):
        self.name = name
        self.ws_url = ws_url
        self.history: deque = deque(maxlen=HISTORY_PER_PLATFORM)  # (ts, crash)
        self.total_rounds = 0
        self.last_crash: Optional[float] = None
        self.last_crash_at: float = 0.0
        self.started_at: float = time.time()
        self._capture = None  # LightCapture instance (set externamente)

    def set_capture(self, capture) -> None:
        self._capture = capture

    def record_crash(self, crash: float) -> dict:
        ts = time.time()
        self.history.append((ts, crash))
        self.total_rounds += 1
        self.last_crash = crash
        self.last_crash_at = ts
        return {
            # Emitir nome CANONICO (ex: acebet5 -> acebet) pros clientes
            # falarem todos a mesma lingua. ws_url interno fica no snapshot.
            "platform": normalize_platform(self.name),
            "crash": crash,
            "ts": ts,
        }

    @property
    def frames_intercepted(self) -> int:
        return getattr(self._capture, "frames_intercepted", 0)

    @property
    def is_healthy(self) -> bool:
        if self._capture is None:
            return False
        return bool(getattr(self._capture, "is_healthy", False))

    @property
    def is_running(self) -> bool:
        if self._capture is None:
            return False
        return bool(getattr(self._capture, "is_running", False))

    @property
    def status(self) -> str:
        """init | listening | needs_setup | dead"""
        if not self.is_running:
            return "dead"
        if self.total_rounds > 0:
            return "listening"
        elapsed = time.time() - self.started_at
        if elapsed > 90:
            return "needs_setup"
        return "init"

    def snapshot(self) -> dict:
        return {
            # 'platform' canonico (acebet); 'platform_raw' real (acebet5)
            # pra debug/dashboard mostrar a origem.
            "platform": normalize_platform(self.name),
            "platform_raw": self.name,
            "ws_url": self.ws_url,
            "status": self.status,
            "is_healthy": self.is_healthy,
            "total_rounds": self.total_rounds,
            "frames_intercepted": self.frames_intercepted,
            "last_crash": self.last_crash,
            "last_crash_at": self.last_crash_at,
            "started_at": self.started_at,
            "uptime_s": time.time() - self.started_at,
        }

    def history_list(self, n: int = 50) -> list[dict]:
        items = list(self.history)[-n:]
        return [{"ts": ts, "crash": c} for ts, c in items]


# ── Hub ──────────────────────────────────────────────────────────────────

class Hub:
    """Estado central + pub/sub pra clientes WS."""

    def __init__(self) -> None:
        self.platforms: dict[str, PlatformState] = {}
        self._lock = threading.Lock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._subscribers: set[asyncio.Queue] = set()

    # ── Registro ────────────────────────────────────────────────────

    def register(self, name: str, ws_url: str) -> PlatformState:
        with self._lock:
            state = self.platforms.get(name)
            if state is None:
                state = PlatformState(name, ws_url)
                self.platforms[name] = state
            return state

    def attach_capture(self, name: str, capture) -> None:
        """Liga uma instancia do LightCapture ao estado da plataforma."""
        with self._lock:
            state = self.platforms.get(name)
        if state:
            state.set_capture(capture)

    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """Chamado pelo lifespan startup do FastAPI."""
        self._loop = loop

    # ── Resolucao canonical/raw ────────────────────────────────────

    def _resolve_to_state(self, name: str) -> Optional[PlatformState]:
        """Aceita canonical (acebet) ou raw (acebet5).

        Storage interno usa nome bruto como chave. Caller pode passar
        canonical — buscamos qualquer raw cujo canonical bata.
        Chamar SEMPRE dentro de self._lock.
        """
        # Direto (raw match)
        state = self.platforms.get(name)
        if state is not None:
            return state
        # Canonical: procura entre raws cujo normalize bata
        canonical = normalize_platform(name)
        for raw_name, st in self.platforms.items():
            if normalize_platform(raw_name) == canonical:
                return st
        return None

    # ── Publish ────────────────────────────────────────────────────

    def publish_round(self, platform: str, crash: float) -> None:
        """Chamado de qualquer thread quando um round_end e capturado.

        Aceita platform raw OU canonical — resolve internamente.
        Event broadcastado sai SEMPRE com platform canonico.
        """
        with self._lock:
            state = self._resolve_to_state(platform)
        if state is None:
            return
        event = state.record_crash(crash)
        self._fanout({"type": "round_end", **event})

    def _fanout(self, event: dict) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        # Snapshot dos subscribers fora do loop pra nao segurar lock
        with self._lock:
            subs = list(self._subscribers)
        for q in subs:
            loop.call_soon_threadsafe(self._safe_put, q, event)

    @staticmethod
    def _safe_put(q: asyncio.Queue, event: dict) -> None:
        try:
            q.put_nowait(event)
        except asyncio.QueueFull:
            # Cliente lento — descarta o mais antigo, enfileira o novo
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                pass
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass

    # ── Subscribe (clientes WS) ────────────────────────────────────

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=SUBSCRIBER_QUEUE_SIZE)
        with self._lock:
            self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        with self._lock:
            self._subscribers.discard(q)

    # ── Snapshots pros endpoints REST ──────────────────────────────

    def status_snapshot(self) -> list[dict]:
        with self._lock:
            states = list(self.platforms.values())
        return [s.snapshot() for s in states]

    def history(self, platform: str, n: int = 50) -> list[dict]:
        """Aceita platform canonical (acebet) ou raw (acebet5)."""
        with self._lock:
            state = self._resolve_to_state(platform)
        if state is None:
            return []
        return state.history_list(n)


# Singleton — usado pelo dashboard e pelo server
HUB = Hub()
