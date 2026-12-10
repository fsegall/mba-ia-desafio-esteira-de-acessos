"""Persistência da esteira: pedidos e trilha de auditoria (``var/esteira.db``).

Arquivo SQLite próprio, separado do banco de sessões do ADK (os dois dentro
de ``var/``, fora do Git). Guarda só o que a API precisa para responder o
contrato e a trilha; o estado de execução do workflow em si vive na sessão
do ADK (``DatabaseSessionService``). A coluna ``dados`` é um blob JSON de
formato livre — o workflow ainda vai decidir que chaves guarda ali (ao
menos o `pedido` extraído, a `situacao`, a `pendencia` atual e os `acessos`
criados/revogados; provavelmente também o `invocation_id` da sessão do ADK,
para retomar depois de um reinício).
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any

from .config import ESTEIRA_DB_PATH


def _conexao() -> sqlite3.Connection:
    ESTEIRA_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    # busy_timeout: os 4 sistemas são provisionados em paralelo (Garantia 4) e cada
    # um grava sua própria linha de trilha — sem isso, duas escritas concorrentes
    # fazem uma delas falhar na hora com "database is locked" em vez de esperar.
    conexao = sqlite3.connect(ESTEIRA_DB_PATH, timeout=10)
    conexao.row_factory = sqlite3.Row
    conexao.execute("PRAGMA busy_timeout = 10000")
    return conexao


def inicializar() -> None:
    with _conexao() as conexao:
        conexao.execute(
            "CREATE TABLE IF NOT EXISTS pedidos (pedido_id TEXT PRIMARY KEY, dados TEXT NOT NULL)"
        )
        conexao.execute(
            "CREATE TABLE IF NOT EXISTS trilha ("
            "pedido_id TEXT NOT NULL, momento TEXT NOT NULL, etapa TEXT NOT NULL, detalhe TEXT NOT NULL)"
        )


def _agora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def salvar_pedido(pedido_id: str, dados: dict[str, Any]) -> None:
    """Grava o estado completo do pedido (substitui o que havia)."""
    with _conexao() as conexao:
        conexao.execute(
            "INSERT INTO pedidos (pedido_id, dados) VALUES (?, ?) "
            "ON CONFLICT(pedido_id) DO UPDATE SET dados = excluded.dados",
            (pedido_id, json.dumps(dados, ensure_ascii=False)),
        )


def carregar_pedido(pedido_id: str) -> dict[str, Any] | None:
    with _conexao() as conexao:
        linha = conexao.execute("SELECT dados FROM pedidos WHERE pedido_id = ?", (pedido_id,)).fetchone()
    return json.loads(linha["dados"]) if linha else None


def registrar_trilha(pedido_id: str, etapa: str, detalhe: dict[str, Any]) -> None:
    with _conexao() as conexao:
        conexao.execute(
            "INSERT INTO trilha (pedido_id, momento, etapa, detalhe) VALUES (?, ?, ?, ?)",
            (pedido_id, _agora(), etapa, json.dumps(detalhe, ensure_ascii=False)),
        )


def consultar_trilha(pedido_id: str) -> list[dict[str, Any]]:
    with _conexao() as conexao:
        linhas = conexao.execute(
            "SELECT momento, etapa, detalhe FROM trilha WHERE pedido_id = ? ORDER BY rowid",
            (pedido_id,),
        ).fetchall()
    return [
        {"horario": linha["momento"], "etapa": linha["etapa"], "detalhe": json.loads(linha["detalhe"])}
        for linha in linhas
    ]
