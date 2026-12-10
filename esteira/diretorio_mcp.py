"""Cliente MCP do diretório da Nimbus (``http://localhost:8765/mcp``).

As conferências de time, cargo, nível e colaborador são feitas por código,
não pelo agente de extração: precisam ser determinísticas e alimentar a
trilha de auditoria. Este módulo só fala com o servidor MCP (nunca lê
``dados/diretorio.json`` direto) e devolve dados já decodificados.
"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from .config import NIMBUS_DIRETORIO_MCP_URL


@asynccontextmanager
async def _sessao() -> AsyncIterator[ClientSession]:
    async with streamable_http_client(NIMBUS_DIRETORIO_MCP_URL) as (leitura, escrita, _):
        async with ClientSession(leitura, escrita) as sessao:
            await sessao.initialize()
            yield sessao


def _conteudo(resultado: Any) -> dict[str, Any]:
    """Decodifica o resultado de uma ferramenta MCP como dict."""
    if resultado.structuredContent is not None:
        return resultado.structuredContent
    return json.loads(resultado.content[0].text)


async def listar_times() -> list[dict[str, Any]]:
    async with _sessao() as sessao:
        resultado = await sessao.call_tool("listar_times", {})
    return _conteudo(resultado)["times"]


async def consultar_time(nome_ou_id: str) -> dict[str, Any] | None:
    """Devolve o time (com gestor) ou None se não existe no diretório."""
    async with _sessao() as sessao:
        resultado = await sessao.call_tool("consultar_time", {"nome_ou_id": nome_ou_id})
    dados = _conteudo(resultado)
    return dados if dados.get("encontrado") else None


async def listar_cargos() -> tuple[list[dict[str, Any]], list[str]]:
    """Devolve (cargos, níveis válidos)."""
    async with _sessao() as sessao:
        resultado = await sessao.call_tool("listar_cargos", {})
    dados = _conteudo(resultado)
    return dados["cargos"], dados["niveis"]


async def consultar_colaborador(nome_ou_email: str) -> dict[str, Any] | None:
    """Devolve o colaborador (ativo ou não) ou None se não existe no diretório."""
    async with _sessao() as sessao:
        resultado = await sessao.call_tool("consultar_colaborador", {"nome_ou_email": nome_ou_email})
    dados = _conteudo(resultado)
    return dados if dados.get("encontrado") else None
