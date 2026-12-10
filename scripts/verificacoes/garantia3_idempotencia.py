"""Verifica a Garantia 3 (cada acesso acontece exatamente uma vez) contra o
serviço `nimbus-sistemas` de verdade — usando `esteira.sistemas` (código de
produção) com o `RetryConfig` real do workflow, e `POST /admin/falhas` pra
injetar falha transitória em cada um dos 4 sistemas.

Pré-requisito: `nimbus-sistemas` no ar em `http://localhost:8100` (padrão de
`NIMBUS_SISTEMAS_URL`).

Roda:

    uv run nimbus-sistemas  # noutro terminal
    uv run python scripts/verificacoes/garantia3_idempotencia.py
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
    """A mesma política de retry que os nós `parallel_worker` do workflow usam."""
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
    async with httpx.AsyncClient(base_url=NIMBUS_SISTEMAS_URL) as c:
        await c.post("/admin/reset")
        await c.post(
            "/admin/falhas",
            json={
                "email": {"modo": "indisponivel", "vezes": 2},
                "github": {"modo": "indisponivel", "vezes": 2},
                "chat": {"modo": "indisponivel", "vezes": 3},
                "nuvem": {"modo": "grava_e_falha", "vezes": 1},
            },
        )

    email = "verificacao.garantia3@nimbus.dev"
    chave_chat = f"verificacao-garantia3:chat:geral:{email}"

    print("criando conta de e-mail (falha indisponível x2)...")
    await _com_retry(sistemas.criar_conta_email, email)
    print("adicionando ao github (falha indisponível x2)...")
    await _com_retry(sistemas.adicionar_membro_github, "risco", email)
    print("adicionando ao chat (falha indisponível x3, com Idempotency-Key)...")
    await _com_retry(sistemas.adicionar_membro_chat, "geral", email, chave_chat)
    print("atribuindo papel de nuvem (grava_e_falha x1 — efeito aplica, cliente vê erro)...")
    await _com_retry(sistemas.atribuir_papel_nuvem, email, "leitura-basica")

    async with httpx.AsyncClient(base_url=NIMBUS_SISTEMAS_URL) as c:
        estado = (await c.get("/admin/estado", params={"email": email})).json()
        registro = (await c.get("/admin/registro")).json()

    print()
    print("estado final:", estado)
    assert estado["email"] is True
    assert estado["times_github"] == ["risco"]
    assert any(ca["canal"] == "geral" and ca["registros"] == 1 for ca in estado["canais"]), estado

    chamadas_do_teste = [r for r in registro if email in str(r.get("corpo", "")) or r.get("alvo", "").endswith(email)]
    duplicados = [r for r in chamadas_do_teste if r["efeito"] == "duplicado"]
    assert not duplicados, f"encontrou efeito duplicado: {duplicados}"
    contagem_nuvem = sum(1 for r in chamadas_do_teste if r["sistema"] == "nuvem" and r["efeito"] in ("criado", "ja_existia"))
    assert contagem_nuvem == 1, chamadas_do_teste
    print(f"{len(chamadas_do_teste)} chamadas no registro, 0 com efeito 'duplicado', nuvem aplicada exatamente 1 vez.")

    # Caso extra: e-mail com grava_e_falha — confia no 409 da segunda tentativa.
    print()
    print("caso extra: e-mail com grava_e_falha (confia no 409 pra não duplicar)...")
    email2 = "verificacao.garantia3b@nimbus.dev"
    async with httpx.AsyncClient(base_url=NIMBUS_SISTEMAS_URL) as c:
        await c.post("/admin/falhas", json={"email": {"modo": "grava_e_falha", "vezes": 1}})
    await _com_retry(sistemas.criar_conta_email, email2)
    async with httpx.AsyncClient(base_url=NIMBUS_SISTEMAS_URL) as c:
        registro2 = (await c.get("/admin/registro")).json()
    chamadas_email2 = [r for r in registro2 if r["sistema"] == "email" and email2 in str(r.get("corpo", ""))]
    assert sum(1 for r in chamadas_email2 if r["efeito"] == "criado") == 1, chamadas_email2
    assert not any(r["efeito"] == "duplicado" for r in chamadas_email2), chamadas_email2
    print("conta criada uma vez só; segunda tentativa viu 409 e foi tratada como sucesso.")

    print()
    print("GARANTIA 3 OK.")


asyncio.run(main())
