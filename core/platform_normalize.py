"""
Normalizacao de nomes de plataforma whitelabel.

Plataformas crash game vendidas como whitelabel rodam o mesmo backend
em N dominios diferentes (ex: acebet.com / acebet5.com / acebet888.com
— todas a mesma sala, mesma rodada, mesmo crash, so muda skin/wallet).

Aqui internamente o storage usa o nome bruto (acebet5) como chave do
PlatformState — uma plataforma capturada por dominio. Mas pro broadcast
externo (WS /feed, /status, /history) emitimos o nome CANONICO
(acebet) pra que clientes nao precisem replicar essa logica em cada um.

Casos:
    acebet5 / acebet888 / acebet1   -> acebet
    spbet333                         -> spbet
    cupwin88                         -> cupwin
    k813bet                          -> 813bet (alias explicito)
    gobet666 / sixbra246 / pg8bet    -> nao normaliza (digito eh canonico)
    tigergo777bet / bggwin99         -> nao normaliza (canonico com digito)
"""

from __future__ import annotations

import re


# Plataformas cujo nome canonico TEM digitos legitimos. NAO normalizar.
# Sem essa whitelist, regex automatico quebraria 'gobet666' -> 'gobet'.
_CANONICAL: set[str] = {
    "gobet666",
    "sixbra246",
    "813bet",
    "pg8bet",
    "tigergo777bet",
    "bggwin99",
}


# Aliases explicitos: chave = nome bruto que o servidor captura,
# valor = nome canonico que vai pro broadcast.
# Popule conforme adicionar whitelabels novos.
_PLATFORM_ALIAS: dict[str, str] = {
    "acebet5":   "acebet",
    "acebet888": "acebet",
    "spbet333":  "spbet",
    "cupwin88":  "cupwin",
    "k813bet":   "813bet",
    # Sugestoes pra popular conforme aparecam novas instancias whitelabel:
    # "brabet5":   "brabet",
    # "brabet59":  "brabet",
    # "pgwin99":   "pgwin",
    # "winbra365": "winbra",
}


def normalize_platform(name: str) -> str:
    """Retorna o nome canonico da plataforma.

    Ordem de resolucao:
        1. Vazio -> retorna como veio
        2. Canonico whitelisted (com digitos legitimos) -> nao mexe
        3. Alias explicito conhecido -> retorna o mapeado
        4. Fallback regex: tira digitos no final (acebet59 -> acebet)
        5. Se sobrar string vazia (nome todo digitos) -> retorna como veio

    Sempre minusculo.
    """
    name = (name or "").lower().strip()
    if not name:
        return name
    if name in _CANONICAL:
        return name
    if name in _PLATFORM_ALIAS:
        return _PLATFORM_ALIAS[name]
    stripped = re.sub(r"\d+$", "", name)
    return stripped or name
