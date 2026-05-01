"""
JoseObesoDados — entry point do dashboard web.

Sobe o servidor FastAPI em :9000. Os Chromes NAO sao iniciados aqui
— sao iniciados via UI web em /setup quando voce clica "Iniciar
capturas". Por default abre o browser direto em /setup.

Uso:
    python server.py                       # menu web (default)
    python server.py --port 8080           # porta dashboard custom
    python server.py --no-browser          # nao abre browser
    python server.py --auto brwinpot jogowin   # sobe esses + abre /
"""

from __future__ import annotations

import argparse
import sys
import threading
import time
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import config, launcher  # noqa: E402
from core.dashboard import app  # noqa: E402


def _open_browser_after(url: str, delay: float = 1.5) -> None:
    """Abre browser apos curto delay pra dar tempo do uvicorn subir."""
    def _go() -> None:
        time.sleep(delay)
        try:
            webbrowser.open(url)
        except Exception:
            pass
    threading.Thread(target=_go, daemon=True).start()


def _auto_start(names: list[str]) -> int:
    """Sobe Chromes pra lista de nomes (modo --auto). Retorna count."""
    count = 0
    for name in names:
        url = config.get_game_url(name)
        if not url:
            print(f"[WARN] '{name}' nao tem game_url — pulando")
            continue
        if launcher.start_capture(name):
            print(f"[INFO] start: {name}")
            count += 1
            time.sleep(3.0)  # stagger
        else:
            print(f"[WARN] '{name}' ja rodando ou falhou")
    if count:
        launcher.save_last_selection(launcher.get_started())
    return count


def main() -> int:
    parser = argparse.ArgumentParser(
        description="JoseObesoDados — dashboard (Chrome + CDP)",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9000)
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="nao abrir browser automaticamente",
    )
    parser.add_argument(
        "--auto",
        action="store_true",
        help="auto-iniciar Chromes pros nomes passados (sem ir pra setup)",
    )
    parser.add_argument(
        "names",
        nargs="*",
        help="nomes de plataformas (usado com --auto)",
    )
    args = parser.parse_args()

    # Decide pra onde abrir o browser. Se bind for 0.0.0.0
    # (modo rede), usar localhost na URL local.
    landing = "/" if (args.auto and args.names) else "/setup"
    host_for_browser = (
        "localhost" if args.host in ("0.0.0.0", "::") else args.host
    )
    url = f"http://{host_for_browser}:{args.port}{landing}"

    print(f"\n{'=' * 60}")
    print("  JoseObesoDados — dashboard (Chrome + CDP)")
    print(f"  Setup local:     http://{host_for_browser}:{args.port}/setup")
    print(f"  Dashboard local: http://{host_for_browser}:{args.port}/")
    if args.host == "0.0.0.0":
        print(
            "  Acesso remoto:   http://<seu-ip-tailscale>:"
            f"{args.port}/  (via outras maquinas)"
        )
    print(f"  Log:             {config.CRASH_LOG}")
    print(f"{'=' * 60}\n")

    if args.auto and args.names:
        print(f"[INFO] Auto-iniciando {len(args.names)} plataformas...")
        n = _auto_start(args.names)
        print(f"[INFO] {n} captures iniciadas\n")
    else:
        print("[INFO] Servidor sem Chromes ainda. Abra /setup pra escolher\n")

    if not args.no_browser:
        _open_browser_after(url)

    import uvicorn  # noqa: PLC0415

    try:
        uvicorn.run(
            app,
            host=args.host,
            port=args.port,
            log_level="warning",
        )
    except KeyboardInterrupt:
        pass
    finally:
        print("\n[INFO] Encerrando captures + Chromes...")
        launcher.stop_all()
        time.sleep(2)
        print("[INFO] Bye.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
