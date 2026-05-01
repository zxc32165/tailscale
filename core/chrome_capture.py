"""
ChromeCapture — captura WS via Chrome + CDP (DevTools Protocol).

Substituto de LightCapture pra plataformas que exigem cookie de sessao
(brabet, onebra, brwinpot, jogowin, etc). Mesma interface (on, start,
stop, is_running, is_healthy, frames_intercepted) pra encaixar
direto no Hub.

Como funciona:
  1. Lanca 1 Chrome dedicado por plataforma, com:
     - --remote-debugging-port=PORT (porta unica por plataforma)
     - --user-data-dir=logs/chrome_{platform} (profile persistente)
     - URL do jogo na linha de comando
     - Janela minimizada via STARTUPINFO (Windows)
  2. Aguarda Chrome responder na porta CDP
  3. Encontra a aba do jogo (filtra abas internas do Chrome)
  4. Atacha CDP, habilita Network domain, Page.reload (pra capturar
     o WS desde o inicio — Chrome carrega antes da gente atachar)
  5. Loop em thread daemon: recebe frames CDP, passa pro parser,
     emite callbacks
  6. Auto-reconnect se WS do CDP cair

Limitacoes honestas:
  - RAM: ~150-400 MB por plataforma (pesa)
  - Primeira vez precisa setup manual no site (idade, localizacao etc)
  - Nao usa --headless (Cocos2D dos jogos nao roda em headless)
  - DNS quebrado (gobet666, sixbra246) continua nao resolvendo
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable, Dict, List, Optional

import requests
import websocket


# ── Helpers ──────────────────────────────────────────────────────────────

def find_chrome_path() -> Optional[str]:
    """Acha chrome.exe no Windows, ou google-chrome no Linux."""
    if sys.platform == "win32":
        for env_var in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData"):
            base = os.environ.get(env_var, "")
            if not base:
                continue
            candidate = (
                Path(base)
                / "Google" / "Chrome" / "Application" / "chrome.exe"
            )
            if candidate.exists():
                return str(candidate)
        return shutil.which("chrome") or shutil.which("chrome.exe")

    candidates = [
        Path("/usr/bin/google-chrome"),
        Path("/usr/bin/google-chrome-stable"),
        Path("/usr/bin/chromium-browser"),
        Path("/usr/bin/chromium"),
    ]
    for path in candidates:
        if path.exists():
            return str(path)
    return (
        shutil.which("google-chrome")
        or shutil.which("chromium-browser")
        or shutil.which("chromium")
    )


# ── ChromeCapture ────────────────────────────────────────────────────────

class ChromeCapture:
    """1 Chrome + 1 listener CDP pra 1 plataforma."""

    def __init__(
        self,
        platform_name: str,
        game_url: str,
        cdp_port: int,
        profile_dir: Path,
        chrome_ready_timeout: int = 30,
        game_tab_timeout: int = 60,
    ):
        self.platform_name = platform_name
        self.game_url = game_url
        self.cdp_port = cdp_port
        self.profile_dir = Path(profile_dir)
        self.chrome_ready_timeout = chrome_ready_timeout
        self.game_tab_timeout = game_tab_timeout

        # Parser (carrega lazy pra evitar erro de import na hora errada)
        self._parser = None

        # Callbacks event_type -> [fn]
        self._callbacks: Dict[str, List[Callable]] = {}
        self._cb_lock = threading.Lock()

        # Estado publico (compativel com LightCapture pro Hub)
        self.crash_history: deque = deque(maxlen=500)
        self.last_crash: float = 0.0
        self.frames_intercepted: int = 0
        self.rounds_captured: int = 0
        self._last_frame_time: float = time.time()

        # Internos
        self._running = False
        self._chrome_proc: Optional[subprocess.Popen] = None
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()

    # ── API publica (compativel LightCapture) ──────────────────────

    def on(self, event: str, callback: Callable) -> None:
        with self._cb_lock:
            self._callbacks.setdefault(event, []).append(callback)

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            daemon=True,
            name=f"ChromeCapture-{self.platform_name}",
        )
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        self._stop_event.set()
        proc = self._chrome_proc
        if proc:
            try:
                proc.terminate()
            except Exception:
                pass

    @property
    def is_running(self) -> bool:
        return (
            self._running
            and self._thread is not None
            and self._thread.is_alive()
        )

    @property
    def is_healthy(self) -> bool:
        if not self._running:
            return False
        now = time.time()
        if self.frames_intercepted == 0:
            return (now - self._last_frame_time) < 300
        return (now - self._last_frame_time) < 180

    # ── Internos ───────────────────────────────────────────────────

    def _emit(self, event: str, data: dict) -> None:
        with self._cb_lock:
            cbs = list(self._callbacks.get(event, []))
        for cb in cbs:
            try:
                cb(data)
            except Exception:
                # Callback do usuario nao deve derrubar a thread
                pass

    def _launch_chrome(self) -> None:
        chrome_path = find_chrome_path()
        if not chrome_path:
            raise RuntimeError(
                "Chrome nao encontrado. Instale Google Chrome."
            )

        self.profile_dir.mkdir(parents=True, exist_ok=True)

        args = [
            chrome_path,
            f"--remote-debugging-port={self.cdp_port}",
            "--remote-allow-origins=*",
            f"--user-data-dir={self.profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-session-crashed-bubble",
            "--disable-infobars",

            # Anti-throttling: site precisa continuar mandando WS frames
            # mesmo com a janela minimizada
            "--disable-background-timer-throttling",
            "--disable-backgrounding-occluded-windows",
            "--disable-renderer-backgrounding",

            # ── Low-memory / lean rendering ──────────────────────────
            # Sem audio (jogo nao precisa pra capturar WS)
            "--mute-audio",
            # Sem autoplay de video
            "--autoplay-policy=user-gesture-required",
            # Sem extensions/plugins/PDF reader
            "--disable-extensions",
            "--disable-plugins",
            "--disable-default-apps",
            # Sem sync/login/translate/notificacoes
            "--disable-sync",
            "--disable-background-networking",
            "--disable-component-update",
            "--disable-features=Translate,MediaRouter,"
            "InterestFeedContentSuggestions,OptimizationHints,"
            "AcceptCHFrame",
            # Sem hyperlink auditing
            "--no-pings",
            # Bloqueia imagens — REDUZ ~50-100 MB por aba.
            # ATENCAO: se o site exigir imagem pra inicializar o WS
            # (ex: pixel de tracking), comente essa linha.
            "--blink-settings=imagesEnabled=false",

            self.game_url,
        ]

        # Janela minimizada (Windows). Chrome ainda renderiza viewport
        # normal — site nao detecta como bot.
        startupinfo = None
        if os.name == "nt":
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = 6  # SW_MINIMIZE

        self._chrome_proc = subprocess.Popen(
            args,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            startupinfo=startupinfo,
        )

    def _wait_chrome_ready(self) -> bool:
        """Aguarda Chrome responder em /json/version."""
        deadline = time.time() + self.chrome_ready_timeout
        while time.time() < deadline and not self._stop_event.is_set():
            try:
                r = requests.get(
                    f"http://localhost:{self.cdp_port}/json/version",
                    timeout=2,
                )
                if r.status_code == 200:
                    return True
            except Exception:
                pass
            time.sleep(1)
        return False

    def _find_game_tab(self) -> str:
        """Aguarda aba do jogo carregar e retorna webSocketDebuggerUrl."""
        deadline = time.time() + self.game_tab_timeout
        while time.time() < deadline and not self._stop_event.is_set():
            try:
                r = requests.get(
                    f"http://localhost:{self.cdp_port}/json", timeout=5,
                )
                tabs = r.json()
                for tab in tabs:
                    if tab.get("type") != "page":
                        continue
                    ws_url = tab.get("webSocketDebuggerUrl", "")
                    page_url = tab.get("url", "")
                    if not ws_url:
                        continue
                    # Ignora paginas internas do Chrome
                    if page_url.startswith((
                        "chrome://", "chrome-extension://",
                        "about:", "edge://",
                    )):
                        continue
                    if page_url.startswith(("http://", "https://")):
                        return ws_url
            except Exception:
                pass
            time.sleep(1)
        return ""

    def _minimize_window(self) -> None:
        """Reforca minimizar via Win32 (Chrome restaura durante load)."""
        if os.name != "nt" or not self._chrome_proc:
            return
        try:
            import ctypes
            user32 = ctypes.windll.user32
            SW_MINIMIZE = 6
            target_pid = self._chrome_proc.pid

            def enum_proc(hwnd, _):
                win_pid = ctypes.c_ulong()
                user32.GetWindowThreadProcessId(
                    hwnd, ctypes.byref(win_pid)
                )
                if win_pid.value == target_pid:
                    length = user32.GetWindowTextLengthW(hwnd)
                    if length > 0:
                        user32.ShowWindow(hwnd, SW_MINIMIZE)
                return True

            WNDENUMPROC = ctypes.WINFUNCTYPE(
                ctypes.c_bool,
                ctypes.c_int,
                ctypes.POINTER(ctypes.c_int),
            )
            user32.EnumWindows(WNDENUMPROC(enum_proc), 0)
        except Exception:
            pass

    def _ensure_parser(self) -> None:
        if self._parser is None:
            from src.ws.parsers import get_parser  # noqa: PLC0415
            self._parser = get_parser(self.platform_name)

    def _attach_cdp(self, ws_debug_url: str):
        """Atacha CDP, habilita Network, faz reload."""
        ws = websocket.create_connection(ws_debug_url, timeout=10)

        # Page.enable
        ws.send(json.dumps({"id": 1, "method": "Page.enable"}))
        ws.recv()

        # Network.enable (sem buffer pra nao acumular response bodies)
        ws.send(json.dumps({
            "id": 2,
            "method": "Network.enable",
            "params": {
                "maxTotalBufferSize": 0,
                "maxResourceBufferSize": 0,
                "maxPostDataSize": 0,
            },
        }))
        # Esperar resposta id=2 (pode haver eventos no meio)
        ws.settimeout(10)
        for _ in range(50):
            resp = json.loads(ws.recv())
            if resp.get("id") == 2:
                break

        # Reload pra capturar WS desde o inicio
        ws.send(json.dumps({"id": 3, "method": "Page.reload"}))
        ws.recv()

        return ws

    def _capture_loop(self, cdp_ws) -> None:
        """Loop de captura — parsa frames e emite round_end."""
        cdp_ws.settimeout(0.5)
        last_minimize = time.time()

        while self._running and not self._stop_event.is_set():
            # Reforcar minimizado por uns 5s pos-reload
            now = time.time()
            if now - last_minimize < 5:
                self._minimize_window()
                last_minimize = now

            try:
                raw = cdp_ws.recv()
                data = json.loads(raw)
            except websocket.WebSocketTimeoutException:
                continue
            except websocket.WebSocketConnectionClosedException:
                break
            except Exception:
                continue

            method = data.get("method", "")

            if method in ("Network.webSocketFrameReceived",
                          "Network.webSocketFrameSent"):
                params = data.get("params", {})
                response = params.get("response", {})
                payload = response.get("payloadData", "")
                opcode = response.get("opcode", 1)
                if not payload:
                    continue

                self.frames_intercepted += 1
                self._last_frame_time = time.time()

                try:
                    events = self._parser.parse_frame(payload, opcode)
                except Exception:
                    continue

                for ev in events:
                    self._handle_event(ev)

    def _handle_event(self, ev) -> None:
        t = ev.event_type
        d = ev.data
        if t == "round_end":
            try:
                crash = float(d.get("crash", 0.0))
            except (TypeError, ValueError):
                return
            if crash < 1.0:
                return
            self.last_crash = crash
            self.crash_history.append(crash)
            self.rounds_captured += 1
            self._emit("round_end", d)
        else:
            self._emit(t, d)

    def _run_loop(self) -> None:
        """Thread principal — lifecycle do Chrome + reconexao."""
        try:
            self._ensure_parser()
        except Exception as e:
            print(f"[{self.platform_name}] parser falhou: {e}", flush=True)
            return

        try:
            self._launch_chrome()
        except Exception as e:
            print(f"[{self.platform_name}] launch chrome falhou: {e}",
                  flush=True)
            return

        if not self._wait_chrome_ready():
            print(f"[{self.platform_name}] Chrome nao ficou pronto em "
                  f"{self.chrome_ready_timeout}s", flush=True)
            return

        # Pulsos de minimize nos primeiros 5s
        for _ in range(10):
            if self._stop_event.is_set():
                return
            time.sleep(0.5)
            self._minimize_window()

        # Loop de reconexao
        backoff = 2
        while self._running and not self._stop_event.is_set():
            ws_debug_url = self._find_game_tab()
            if not ws_debug_url:
                print(f"[{self.platform_name}] aba do jogo nao apareceu",
                      flush=True)
                time.sleep(5)
                continue

            try:
                cdp_ws = self._attach_cdp(ws_debug_url)
            except Exception as e:
                print(f"[{self.platform_name}] CDP attach erro: {e}",
                      flush=True)
                time.sleep(backoff)
                backoff = min(backoff * 2, 30)
                continue

            backoff = 2  # Reset apos sucesso

            try:
                self._capture_loop(cdp_ws)
            finally:
                try:
                    cdp_ws.close()
                except Exception:
                    pass

            if self._running and not self._stop_event.is_set():
                print(f"[{self.platform_name}] CDP caiu, reconectando "
                      f"em {backoff}s...", flush=True)
                time.sleep(backoff)

        # Cleanup do Chrome ao sair
        proc = self._chrome_proc
        if proc:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
