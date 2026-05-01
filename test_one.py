"""
Extrator de multiplicador — 1 plataforma (modo leve, SEM Chrome).

Conecta direto no servidor WS do jogo via LightCapture (~20-50 MB de
RAM, sem browser, sem CDP). Imprime crash de cada round e persiste
em logs/crashes.jsonl.

Uso:
    python test_one.py                # default: brabet
    python test_one.py onebra
    python test_one.py brwinpot

Requisito: a URL WS da plataforma precisa estar salva em
{PARENT_PROJECT}/data/ws_urls/{platform}_*.json. Isso e gerado por uma
sessao normal do projeto pai com Chrome (so precisa ser feito 1x por
plataforma).

Saida: Ctrl+C.
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import config  # noqa: E402
from src.ws.light_capture import LightCapture  # noqa: E402


# ── Persistencia ─────────────────────────────────────────────────────────

def _append_crash(platform: str, crash: float) -> None:
    """Append-only JSONL: 1 linha por round_end."""
    config.ensure_log_dir()
    rec = {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "platform": platform,
        "crash": crash,
    }
    with config.CRASH_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")


# ── Main ─────────────────────────────────────────────────────────────────

def main() -> int:
    platform = sys.argv[1] if len(sys.argv) > 1 else "brabet"

    ws_url = config.load_ws_url_for(platform)
    if not ws_url:
        print(
            f"[ERRO] URL WS de '{platform}' nao encontrada em "
            f"{config.PARENT_PROJECT / 'data' / 'ws_urls'}\n"
            "Rode uma sessao normal com Chrome no projeto pai 1x pra "
            "essa plataforma e tente de novo."
        )
        return 2

    print(f"\n{'='*60}")
    print("  JoseObesoDados — extrator (sem Chrome)")
    print(f"  Plataforma: {platform}")
    print(f"  WS:         {ws_url}")
    print(f"  Log:        {config.CRASH_LOG}")
    print(f"{'='*60}\n")

    lc = LightCapture(ws_url=ws_url, platform_name=platform)

    crashes_received = 0
    started = time.time()

    def on_round_end(data: dict) -> None:
        nonlocal crashes_received
        crash = float(data.get("crash", 0.0))
        crashes_received += 1
        ts = datetime.now().strftime("%H:%M:%S")
        print(f"[{ts}] {platform:14} | {crash:.2f}x", flush=True)
        try:
            _append_crash(platform, crash)
        except Exception as e:
            print(f"[WARN] log falhou: {e}", flush=True)

    lc.on("round_end", on_round_end)
    lc.start()

    if not lc.wait_client(timeout=30):
        print(
            "[ERRO] WS nao conectou em 30s. Servidor pode estar exigindo "
            "auth/cookie ou plataforma usa Centrifugo "
            "(use CentrifugoCapture)."
        )
        lc.stop()
        return 3

    print("[INFO] Conectado. Aguardando rounds... (Ctrl+C pra sair)\n")

    last_status = time.time()
    try:
        while True:
            time.sleep(1)
            now = time.time()
            if now - last_status >= 30:
                elapsed = int(now - started)
                print(
                    f"[STATUS t={elapsed}s] "
                    f"frames={lc.frames_intercepted} "
                    f"rounds={crashes_received} "
                    f"healthy={lc.is_healthy}",
                    flush=True,
                )
                last_status = now
    except KeyboardInterrupt:
        print("\n[INFO] Encerrando...")
    finally:
        lc.stop()

    elapsed = int(time.time() - started)
    print(f"\n[RESUMO] {crashes_received} rounds em {elapsed}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
