"""Clientes HTTP dos quatro sistemas simulados da Nimbus (``http://localhost:8100``).

Cada sistema trata chamada repetida de um jeito diferente, de propósito (ver
o docstring de ``nimbus/sistemas.py``), e cada função aqui usa exatamente a
estratégia que aquele sistema permite para nunca duplicar:

- **e-mail**: confia no ``409`` da segunda chamada.
- **GitHub**: o ``PUT`` já é idempotente por natureza, nenhuma estratégia extra.
- **chat**: cabeçalho ``Idempotency-Key`` determinístico por (pedido, canal, e-mail).
- **nuvem**: não tem chave de idempotência nenhuma — confere com ``GET`` antes
  de criar, inclusive nas retentativas.

``grava_e_falha`` aplica o efeito mas responde erro mesmo assim; é por isso
que cada estratégia acima precisa valer em toda tentativa, não só na primeira:
uma retentativa depois de um ``grava_e_falha`` tem que ver o efeito já
aplicado e não duplicar.

Toda função levanta ``SistemaIndisponivel`` em ``503``/``504`` para quem
chamar decidir a retentativa — no workflow, isso é um ``RetryConfig`` do ADK,
não um laço escrito à mão aqui.
"""

from __future__ import annotations

import httpx

from .config import NIMBUS_SISTEMAS_URL


class SistemaIndisponivel(Exception):
    """Levantada em 503 (sem efeito) ou 504 (efeito pode ter acontecido)."""


def _cliente() -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=NIMBUS_SISTEMAS_URL, timeout=10.0)


def _verificar_falha_transitoria(resposta: httpx.Response) -> None:
    if resposta.status_code in (503, 504):
        raise SistemaIndisponivel(f"{resposta.request.method} {resposta.request.url} -> {resposta.status_code}")


# E-mail


async def criar_conta_email(email: str) -> None:
    async with _cliente() as cliente:
        resposta = await cliente.post("/email/contas", json={"email": email})
    _verificar_falha_transitoria(resposta)
    if resposta.status_code not in (201, 409):
        resposta.raise_for_status()


async def remover_conta_email(email: str) -> None:
    async with _cliente() as cliente:
        resposta = await cliente.delete(f"/email/contas/{email}")
    _verificar_falha_transitoria(resposta)
    if resposta.status_code not in (204, 404):
        resposta.raise_for_status()


# GitHub


async def adicionar_membro_github(time: str, email: str) -> None:
    async with _cliente() as cliente:
        resposta = await cliente.put(f"/github/times/{time}/membros/{email}")
    _verificar_falha_transitoria(resposta)
    resposta.raise_for_status()


async def remover_membro_github(time: str, email: str) -> None:
    async with _cliente() as cliente:
        resposta = await cliente.delete(f"/github/times/{time}/membros/{email}")
    _verificar_falha_transitoria(resposta)
    if resposta.status_code != 204:
        resposta.raise_for_status()


# Chat


async def adicionar_membro_chat(canal: str, email: str, chave_idempotencia: str) -> None:
    async with _cliente() as cliente:
        resposta = await cliente.post(
            f"/chat/canais/{canal}/membros",
            json={"email": email},
            headers={"Idempotency-Key": chave_idempotencia},
        )
    _verificar_falha_transitoria(resposta)
    if resposta.status_code not in (200, 201):
        resposta.raise_for_status()


async def remover_membro_chat(canal: str, email: str) -> None:
    async with _cliente() as cliente:
        resposta = await cliente.delete(f"/chat/canais/{canal}/membros/{email}")
    _verificar_falha_transitoria(resposta)
    if resposta.status_code != 204:
        resposta.raise_for_status()


# Nuvem


async def atribuir_papel_nuvem(email: str, papel: str) -> None:
    """Sem chave de idempotência: confere com ``GET`` antes de criar."""
    async with _cliente() as cliente:
        resposta = await cliente.get("/nuvem/papeis", params={"email": email})
        resposta.raise_for_status()
        ja_tem = any(atribuicao["papel"] == papel for atribuicao in resposta.json()["atribuicoes"])
        if ja_tem:
            return
        resposta = await cliente.post("/nuvem/papeis", json={"email": email, "papel": papel})
    _verificar_falha_transitoria(resposta)
    if resposta.status_code != 201:
        resposta.raise_for_status()


async def remover_atribuicoes_nuvem(email: str, papel: str) -> None:
    async with _cliente() as cliente:
        resposta = await cliente.get("/nuvem/papeis", params={"email": email})
        resposta.raise_for_status()
        ids = [atribuicao["id"] for atribuicao in resposta.json()["atribuicoes"] if atribuicao["papel"] == papel]
        for id_atribuicao in ids:
            resposta = await cliente.delete(f"/nuvem/papeis/{id_atribuicao}")
            _verificar_falha_transitoria(resposta)
            if resposta.status_code not in (204, 404):
                resposta.raise_for_status()


# Consolidado


async def consolidado(email: str) -> dict:
    async with _cliente() as cliente:
        resposta = await cliente.get("/admin/estado", params={"email": email})
    resposta.raise_for_status()
    return resposta.json()
