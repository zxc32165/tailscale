"""
Config loader pro JoseObesoDados.

Localiza o projeto pai (Crash_Lab-main*), injeta no sys.path pra que
os imports `from src.ws...` funcionem, e expoe loaders pras URLs WS
descobertas e config de plataformas.

Sem efeito colateral ao importar: chame `setup_sys_path()` antes de
importar qualquer coisa de `src.ws.*`.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Optional

# ── Localizacao ──────────────────────────────────────────────────────────

# Raiz do jose_obeso_dados (o pai do dir core/)
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Pasta onde mora a Area de Trabalho (gemea de Crash_Lab-main*)
DESKTOP_ROOT = PROJECT_ROOT.parent

# Logs locais
LOG_DIR = PROJECT_ROOT / "logs"
CRASH_LOG = LOG_DIR / "crashes.jsonl"

# Plataformas excluidas LOCALMENTE no JoseObesoDados (sem mexer no
# config do projeto pai). Motivo geral: precisam confirmacao manual
# que nao da pra automatizar (idade, geo) ou DNS quebrado.
LOCAL_EXCLUDED: set[str] = {
    "brabet",   # pede confirmacao de idade + localizacao
    "onebra",   # pede confirmacao de idade + localizacao
}


def find_parent_project() -> Path:
    """Localiza a pasta Crash_Lab-main mais provavel.

    Prioriza 'Crash_Lab-main ultimo' (nome dado pelo dev pra versao
    atual). Cai pras outras se nao existir. Erra se nenhuma servir.
    """
    candidates_priority = [
        DESKTOP_ROOT / "Crash_Lab-main ultimo",
        DESKTOP_ROOT / "Crash_Lab-main 12  plataformas",
        DESKTOP_ROOT / "Crash_Lab-main",
    ]
    for cand in candidates_priority:
        light = cand / "src" / "ws" / "light_capture.py"
        parsers = cand / "src" / "ws" / "parsers"
        if light.exists() and parsers.is_dir():
            return cand

    # Ultima tentativa: glob por qualquer Crash_Lab-main*
    for cand in sorted(DESKTOP_ROOT.glob("Crash_Lab-main*")):
        if (cand / "src" / "ws" / "light_capture.py").exists():
            return cand

    raise RuntimeError(
        "Nao achei nenhuma pasta Crash_Lab-main* com src/ws/light_capture.py "
        f"em {DESKTOP_ROOT}. Defina manualmente em core/config.py."
    )


PARENT_PROJECT = find_parent_project()


def setup_sys_path() -> None:
    """Adiciona o projeto pai no sys.path (idempotente)."""
    p = str(PARENT_PROJECT)
    if p not in sys.path:
        sys.path.insert(0, p)


# ── Loaders ──────────────────────────────────────────────────────────────

def load_platforms_config() -> dict:
    """Le config/multi_platforms.json do projeto pai. {name: info_dict}"""
    cfg_path = PARENT_PROJECT / "config" / "multi_platforms.json"
    return json.loads(cfg_path.read_text(encoding="utf-8"))


def load_ws_url_for(platform: str) -> Optional[str]:
    """Busca a URL WS descoberta pra uma plataforma.

    Le data/ws_urls/{platform}_*.json. Aceita formato novo
    ('ws_url') e legado ('url').
    """
    ws_dir = PARENT_PROJECT / "data" / "ws_urls"
    matches = sorted(ws_dir.glob(f"{platform}_*.json"))
    for path in matches:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            url = data.get("ws_url") or data.get("url") or ""
            if url:
                return url
        except Exception:
            continue
    return None


def list_enabled_platforms() -> list[tuple[str, str]]:
    """Plataformas (name, ws_url) que estao enabled E tem URL conhecida.

    Quem nao tem URL salva em data/ws_urls/ e silenciosamente ignorado:
    rode uma sessao normal com Chrome no projeto pai antes pra capturar.
    Filtra LOCAL_EXCLUDED.
    """
    cfg = load_platforms_config()
    out: list[tuple[str, str]] = []
    for name, info in cfg.items():
        if name.startswith("__"):
            continue
        if not isinstance(info, dict):
            continue
        if not info.get("enabled", False):
            continue
        if name in LOCAL_EXCLUDED:
            continue
        url = load_ws_url_for(name)
        if url:
            out.append((name, url))
    return out


def list_missing_urls() -> list[str]:
    """Plataformas habilitadas que NAO tem URL WS salva."""
    cfg = load_platforms_config()
    missing: list[str] = []
    for name, info in cfg.items():
        if name.startswith("__"):
            continue
        if not isinstance(info, dict):
            continue
        if not info.get("enabled", False):
            continue
        if not load_ws_url_for(name):
            missing.append(name)
    return missing


def list_enabled_with_game_url() -> list[tuple[str, str]]:
    """Plataformas (name, game_url) habilitadas no config (HTTP do site).

    Diferente de list_enabled_platforms() que retorna URL WS direta:
    aqui voltamos game_url (https://www...) usado pra abrir Chrome.
    Filtra LOCAL_EXCLUDED.
    """
    cfg = load_platforms_config()
    out: list[tuple[str, str]] = []
    for name, info in cfg.items():
        if name.startswith("__"):
            continue
        if not isinstance(info, dict):
            continue
        if not info.get("enabled", False):
            continue
        if name in LOCAL_EXCLUDED:
            continue
        url = info.get("game_url", "")
        if url:
            out.append((name, url))
    return out


def list_all_available() -> list[tuple[str, str, bool]]:
    """TODAS plataformas (name, game_url, enabled_no_config_pai).

    Filtra apenas LOCAL_EXCLUDED. Usado pra menu de selecao.
    Ordena: habilitadas no config pai primeiro, depois alfabetica.
    """
    cfg = load_platforms_config()
    items: list[tuple[str, str, bool]] = []
    for name, info in cfg.items():
        if name.startswith("__"):
            continue
        if not isinstance(info, dict):
            continue
        if name in LOCAL_EXCLUDED:
            continue
        url = info.get("game_url", "")
        if not url:
            continue
        enabled = bool(info.get("enabled", False))
        items.append((name, url, enabled))
    # Ordena: enabled primeiro (descendente), depois nome
    items.sort(key=lambda t: (not t[2], t[0]))
    return items


def get_game_url(platform: str) -> Optional[str]:
    """Retorna game_url (HTTP) de uma plataforma especifica."""
    cfg = load_platforms_config()
    info = cfg.get(platform)
    if isinstance(info, dict):
        url = info.get("game_url", "")
        if url:
            return url
    return None


def ensure_log_dir() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
