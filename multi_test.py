"""
Extrator de multiplicador — todas as plataformas (modo leve, SEM Chrome).

Conecta direto no WS de cada plataforma habilitada (LightCapture) em
threads paralelas. Print unificado [hh:mm:ss] platform | crashx +
persiste em logs/crashes.jsonl.

Uso:
    python multi_test.py                     # todas habilitadas com URL
    python multi_test.py 5                   # so 5 primeiras
    python multi_test.py brabet onebra       # nomes especificos

Requisito: cada plataforma precisa ter URL WS salva em
{PARENT_PROJECT}/data/ws_urls/. Quem nao tem e ignorada (com aviso).

Saida: Ctrl+C.
"""

from __future__ import annotations

import json
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import config  # noqa: E402
from src.ws.light_capture import LightCapture  # noqa: E402


# ── Output thread-safe ───────────────────────────────────────────────────

_print_lock = threading.Lock()
_log_lock = threading.Lock()


def _log(msg: str) -> None:
    with _print_lock:
        print(msg, flush=True)


def _append_crash(platform: str, crash: float) -> None:
    config.ensure_log_dir()
    rec = {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "platform": platform,
        "crash": crash,
    }
    line = json.dumps(rec) + "\n"
    with _log_lock:
        with config.CRASH_LOG.open("a", encoding="utf-8") as f:
            f.write(line)


# ── Wrapper por plataforma ───────────────────────────────────────────────

class PlatformExtractor:
    """1 LightCapture + contadores pra status report."""

    def __init__(self, platform: str, ws_url: str):
        self.platform = platform
        self.ws_url = ws_url
        self.crashes_received = 0
        self.last_crash_value = 0.0
        self.last_crash_time = 0.0
        self.started_at = time.time()
        self.lc = LightCapture(ws_url=ws_url, platform_name=platform)
        self.lc.on("round_end", self._on_round_end)

    def start(self) -> None:
        self.lc.start()

    def stop(self) -> None:
        self.lc.stop()

    @property
    def status(self) -> str:
        """init | listening | needs_setup | dead"""
        if not self.lc.is_running:
            return "dead"
        if self.crashes_received > 0:
            return "listening"
        elapsed = time.time() - self.started_at
        if elapsed > 90:
            # Conectou mas 90s sem round — provavelmente auth/handshake
            return "needs_setup"
        return "init"

    def _on_round_end(self, data: dict) -> None:
        crash = float(data.get("crash", 0.0))
        self.crashes_received += 1
        self.last_crash_value = crash
        self.last_crash_time = time.time()
        ts = datetime.now().strftime("%H:%M:%S")
        _log(f"[{ts}] {self.platform:14} | {crash:.2f}x")
        try:
            _append_crash(self.platform, crash)
        except Exception as e:
            _log(f"[WARN] log {self.platform} falhou: {e}")


# ── Status reporter ──────────────────────────────────────────────────────

def _print_status(extractors: list[PlatformExtractor]) -> None:
    by_status: dict[str, list[PlatformExtractor]] = {}
    for ex in extractors:
        by_status.setdefault(ex.status, []).append(ex)

    total = len(extractors)
    active = len(by_status.get("listening", []))
    needs = len(by_status.get("needs_setup", []))
    dead = len(by_status.get("dead", []))
    initing = total - active - needs - dead

    parts = [f"active={active}/{total}"]
    if needs:
        parts.append(f"needs_setup={needs}")
    if dead:
        parts.append(f"dead={dead}")
    if initing:
        parts.append(f"init={initing}")

    total_crashes = sum(ex.crashes_received for ex in extractors)
    parts.append(f"crashes_total={total_crashes}")

    _log(f"\n[STATUS] {' '.join(parts)}")
    if needs:
        names = [ex.platform for ex in by_status["needs_setup"]]
        _log(f"  precisa setup/auth (90s+ sem round): {', '.join(names)}")
    if dead:
        names = [ex.platform for ex in by_status["dead"]]
        _log(f"  dead: {', '.join(names)}")
    _log("")


# ── Resolucao de plataformas ─────────────────────────────────────────────

def _resolve_platforms(args: list[str]) -> list[tuple[str, str]]:
    enabled = config.list_enabled_platforms()  # [(name, url), ...]

    if not args:
        return enabled

    if len(args) == 1 and args[0].isdigit():
        return enabled[:int(args[0])]

    # Lista de nomes especificos — busca URL mesmo se desabilitada
    out: list[tuple[str, str]] = []
    enabled_map = dict(enabled)
    for name in args:
        if name in enabled_map:
            out.append((name, enabled_map[name]))
            continue
        url = config.load_ws_url_for(name)
        if url:
            out.append((name, url))
            _log(f"[INFO] '{name}' nao esta enabled no config "
                 "mas tem URL — incluindo")
        else:
            _log(f"[WARN] '{name}' nao tem URL WS salva — pulando")
    return out


# ── Main ─────────────────────────────────────────────────────────────────

def main() -> int:
    args = sys.argv[1:]
    platforms = _resolve_platforms(args)
    if not platforms:
        _log("[ERRO] Nenhuma plataforma com URL WS conhecida.")
        missing = config.list_missing_urls()
        if missing:
            _log(f"  Habilitadas sem URL: {', '.join(missing)}")
            _log("  Rode 1 sessao normal com Chrome no projeto pai pra "
                 "essas plataformas pra capturar a URL WS.")
        return 1

    _log(f"\n{'='*60}")
    _log("  JoseObesoDados — extrator multi (sem Chrome)")
    _log(f"  Plataformas: {len(platforms)}")
    _log(f"  Log:         {config.CRASH_LOG}")
    _log(f"{'='*60}\n")
    for i, (name, url) in enumerate(platforms):
        _log(f"  {i+1:2}. {name:14} -> {url}")
    _log("")

    extractors: list[PlatformExtractor] = []
    for name, url in platforms:
        ex = PlatformExtractor(name, url)
        ex.start()
        extractors.append(ex)
        # Stagger leve pra nao abrir N WS instantaneamente
        time.sleep(0.3)

    _log(f"\n[INFO] {len(extractors)} extractors iniciados\n")

    last_status = time.time()
    try:
        while True:
            time.sleep(2)
            now = time.time()
            if now - last_status >= 30:
                _print_status(extractors)
                last_status = now
    except KeyboardInterrupt:
        _log("\n[INFO] Encerrando...")
        for ex in extractors:
            ex.stop()
        time.sleep(1.5)
        _log("[INFO] Resumo final:")
        _print_status(extractors)

    return 0


if __name__ == "__main__":
    sys.exit(main())
