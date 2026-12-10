"""Acessos decididos em código, a partir de ``dados/politica.json``.

Mesma lógica de ``nimbus.estado.calcular_acessos``, mas lida direto do
arquivo: a solução não pode importar nada de ``nimbus/`` (aquele pacote é
o mundo externo, não biblioteca), mesmo que o cálculo seja o mesmo. Este é
o único lugar onde a lista de acessos de alguém é decidida — nenhum agente
participa desta conta.
"""

from __future__ import annotations

import json
import unicodedata
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).resolve().parent.parent
CAMINHO_POLITICA = RAIZ / "dados" / "politica.json"

Acessos = dict[str, Any]


def carregar_politica() -> dict[str, Any]:
    with CAMINHO_POLITICA.open(encoding="utf-8") as arquivo:
        return json.load(arquivo)


def _sem_repetir(itens: list[str]) -> list[str]:
    return list(dict.fromkeys(itens))


def calcular_acessos(politica: dict[str, Any], time: str, nivel: str) -> Acessos:
    """Soma ``todos`` + ``por_time[time]`` + ``por_nivel[nivel]``."""
    todos = politica.get("todos", {})
    do_time = politica.get("por_time", {}).get(time, {})
    do_nivel = politica.get("por_nivel", {}).get(nivel, {})
    camadas = (todos, do_time, do_nivel)
    return {
        "email": any(camada.get("email", False) for camada in camadas),
        "times_github": _sem_repetir([t for c in camadas for t in c.get("times_github", [])]),
        "canais": _sem_repetir([t for c in camadas for t in c.get("canais", [])]),
        "papeis_nuvem": _sem_repetir([t for c in camadas for t in c.get("papeis_nuvem", [])]),
    }


def separar_sensiveis(politica: dict[str, Any], acessos: Acessos) -> tuple[Acessos, Acessos]:
    """Divide os acessos calculados em ``(nao_sensiveis, sensiveis)``.

    Usa o bloco ``sensiveis`` de ``dados/politica.json``. O e-mail nunca é
    sensível (o bloco não tem essa chave).
    """
    marcados = politica.get("sensiveis", {})
    nao_sensiveis: Acessos = {"email": acessos["email"], "times_github": [], "canais": [], "papeis_nuvem": []}
    sensiveis: Acessos = {"email": False, "times_github": [], "canais": [], "papeis_nuvem": []}
    for chave in ("times_github", "canais", "papeis_nuvem"):
        marcados_na_chave = set(marcados.get(chave, []))
        for item in acessos[chave]:
            destino = sensiveis if item in marcados_na_chave else nao_sensiveis
            destino[chave].append(item)
    return nao_sensiveis, sensiveis


def montar_email(nome_completo: str) -> str:
    """Primeiro nome + último sobrenome, minúsculos, sem acento, por ponto, ``@nimbus.dev``."""
    partes = nome_completo.strip().split()
    if not partes:
        raise ValueError("nome vazio")
    primeiro, ultimo = partes[0], partes[-1]

    def normalizar(token: str) -> str:
        decomposto = unicodedata.normalize("NFKD", token.casefold())
        return "".join(c for c in decomposto if not unicodedata.combining(c))

    return f"{normalizar(primeiro)}.{normalizar(ultimo)}@nimbus.dev"
