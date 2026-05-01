"""
Launcher — gerencia ciclo de vida de ChromeCapture por plataforma.

Separado do server.py pra que dashboard.py possa pedir "start essa
plataforma" via API sem precisar reciclar o processo todo.

API publica:
    start_capture(platform)        -> True se subiu, False se ja tava
    stop_capture(platform)         -> True se parou, False se nao existia
    is_started(platform)           -> bool
    get_started()                  -> list[str]
    stop_all()                     -> None
    save_last_selection(names)     -> persiste em logs/last_selection.json
    load_last_selection()          -> list[str] ou []
"""

from __future__ import annotations

import json
import threading
from datetime import datetime

from core import config
from core.chrome_capture import ChromeCapture
from core.hub import HUB


CDP_PORT_BASE = 19222
SELECTION_FILE = config.LOG_DIR / "last_selection.json"

_lock = threading.Lock()
_captures: dict[str, ChromeCapture] = {}
_used_ports: set[int] = set()


def _next_cdp_port() -> int:
    """Retorna a proxima porta CDP livre (sob _lock)."""
    port = CDP_PORT_BASE
    while port in _used_ports:
        port += 1
    _used_ports.add(port)
    return port


def _release_port(port: int) -> None:
    _used_ports.discard(port)


def _append_crash(platform: str, crash: float) -> None:
    config.ensure_log_dir()
    rec = {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "platform": platform,
        "crash": crash,
    }
    with config.CRASH_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")


def _make_handler(platform: str):
    def handler(data: dict) -> None:
        try:
            crash = float(data.get("crash", 0.0))
        except (TypeError, ValueError):
            return
        HUB.publish_round(platform, crash)
        try:
            _append_crash(platform, crash)
        except Exception:
            pass
    return handler


def is_started(platform: str) -> bool:
    with _lock:
        return platform in _captures


def get_started() -> list[str]:
    with _lock:
        return list(_captures.keys())


def start_capture(platform: str) -> bool:
    """Sobe ChromeCapture pra essa plataforma. False se ja iniciada."""
    game_url = config.get_game_url(platform)
    if not game_url:
        return False

    with _lock:
        if platform in _captures:
            return False
        cdp_port = _next_cdp_port()

    profile = config.LOG_DIR / f"chrome_{platform}"
    HUB.register(platform, game_url)

    cap = ChromeCapture(
        platform_name=platform,
        game_url=game_url,
        cdp_port=cdp_port,
        profile_dir=profile,
    )
    cap.on("round_end", _make_handler(platform))
    HUB.attach_capture(platform, cap)
    cap.start()

    with _lock:
        _captures[platform] = cap
    return True


def stop_capture(platform: str) -> bool:
    with _lock:
        cap = _captures.pop(platform, None)
    if cap is None:
        return False
    _release_port(cap.cdp_port)
    try:
        cap.stop()
    except Exception:
        pass
    return True


def stop_all() -> None:
    with _lock:
        items = list(_captures.items())
        _captures.clear()
        _used_ports.clear()
    for _, cap in items:
        try:
            cap.stop()
        except Exception:
            pass


# ── Persistencia da ultima selecao ───────────────────────────────────────

def save_last_selection(names: list[str]) -> None:
    config.ensure_log_dir()
    SELECTION_FILE.write_text(
        json.dumps({"names": names}, indent=2),
        encoding="utf-8",
    )


def load_last_selection() -> list[str]:
    try:
        if SELECTION_FILE.exists():
            data = json.loads(SELECTION_FILE.read_text(encoding="utf-8"))
            names = data.get("names")
            if isinstance(names, list):
                return [str(n) for n in names]
    except Exception:
        pass
    return []
