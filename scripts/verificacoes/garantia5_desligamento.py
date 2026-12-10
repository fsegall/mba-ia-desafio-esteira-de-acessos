"""Verifica a Garantia 5 (desligamento revoga tudo, sem sobras, resiliente a
falha transitória) contra o serviço `nimbus-sistemas` de verdade, usando
`esteira.sistemas` (código de produção) com o `RetryConfig` real,
provisionando e depois revogando os 4 sistemas em paralelo (`asyncio.gather`,
do mesmo jeito que o nó `parallel_worker` do workflow faria).

Pré-requisito: `nimbus-sistemas` no ar em `http://localhost:8100`.

Roda:

    uv run nimbus-sistemas  # noutro terminal
    uv run python scripts/verificacoes/garantia5_desligamento.py
"""

from __future__ import annotations

import asyncio
import os

os.environ.setdefault("GOOGLE_API_KEY", "chave-fake-so-para-este-script")

import httpx  # noqa: E402

from esteira import sistemas  # noqa: E402
from esteira.config import NIMBUS_SISTEMAS_URL  # noqa: E402
from esteira.workflow import RETRY_SISTEMAS  # noqa: E402


async def _com_retry(fn, *args):
    tentativas_restantes = RETRY_SISTEMAS.max_attempts
    espera = RETRY_SISTEMAS.initial_delay
    while True:
        try:
            return await fn(*args)
        except sistemas.SistemaIndisponivel:
            tentativas_restantes -= 1
            if tentativas_restantes <= 0:
                raise
            await asyncio.sleep(espera)
            fator = RETRY_SISTEMAS.backoff_factor or 2.0
            espera = min(espera * fator, RETRY_SISTEMAS.max_delay)


async def main() -> None:
    email = "verificacao.garantia5@nimbus.dev"

    async with httpx.AsyncClient(base_url=NIMBUS_SISTEMAS_URL) as c:
        await c.post("/admin/reset")
        await c.post("/admin/falhas", json={
            "email": {"modo": "nenhum"}, "github": {"modo": "nenhum"},
            "chat": {"modo": "nenhum"}, "nuvem": {"modo": "nenhum"},
        })

    print("provisionando acessos (sem falha)...")
    await sistemas.criar_conta_email(email)
    await sistemas.adicionar_membro_github("risco", email)
    await sistemas.adicionar_membro_chat("geral", email, "verificacao-g5:chat:geral")
    await sistemas.adicionar_membro_chat("avisos", email, "verificacao-g5:chat:avisos")
    await sistemas.atribuir_papel_nuvem(email, "leitura-basica")
    await sistemas.atribuir_papel_nuvem(email, "risco-leitura")
    await sistemas.atribuir_papel_nuvem(email, "deploy-homolog")

    async with httpx.AsyncClient(base_url=NIMBUS_SISTEMAS_URL) as c:
        estado_antes = (await c.get("/admin/estado", params={"email": email})).json()
    assert estado_antes["email"] is True
    assert estado_antes["times_github"] == ["risco"]
    assert len(estado_antes["canais"]) == 2
    assert len(estado_antes["papeis_nuvem"]) == 3
    print("estado antes do desligamento:", estado_antes)

    print()
    print("ligando falhas transitórias nos 4 sistemas pra revogação...")
    async with httpx.AsyncClient(base_url=NIMBUS_SISTEMAS_URL) as c:
        await c.post("/admin/falhas", json={
            "email": {"modo": "indisponivel", "vezes": 2},
            "github": {"modo": "indisponivel", "vezes": 2},
            "chat": {"modo": "indisponivel", "vezes": 3},
            "nuvem": {"modo": "indisponivel", "vezes": 2},
        })

    print("revogando tudo em paralelo...")
    await asyncio.gather(
        _com_retry(sistemas.remover_conta_email, email),
        _com_retry(sistemas.remover_membro_github, "risco", email),
        _com_retry(sistemas.remover_membro_chat, "geral", email),
        _com_retry(sistemas.remover_membro_chat, "avisos", email),
        _com_retry(sistemas.remover_atribuicoes_nuvem, email, "leitura-basica"),
        _com_retry(sistemas.remover_atribuicoes_nuvem, email, "risco-leitura"),
        _com_retry(sistemas.remover_atribuicoes_nuvem, email, "deploy-homolog"),
    )

    async with httpx.AsyncClient(base_url=NIMBUS_SISTEMAS_URL) as c:
        estado_depois = (await c.get("/admin/estado", params={"email": email})).json()
    print()
    print("estado depois do desligamento:", estado_depois)
    assert estado_depois["email"] is False, estado_depois
    assert estado_depois["times_github"] == [], estado_depois
    assert estado_depois["canais"] == [], estado_depois
    assert estado_depois["papeis_nuvem"] == [], estado_depois

    print()
    print("GARANTIA 5 OK: desligamento revogou tudo, sem sobras, mesmo com falha transitória nos 4 sistemas.")


asyncio.run(main())
