"""API da esteira de acessos — contrato do enunciado, em ``http://localhost:8000``.

Cada pedido é uma sessão do ADK: `pedido_id == session_id`. Isso é o que
permite retomar uma pendência sem rastrear `invocation_id` em lugar
nenhum — confirmado lendo `google/adk/workflow/_node_runner_utils.py` e
`google/adk/runners.py`: ao mandar uma `FunctionResponse` cujo `id` casa
com uma `FunctionCall` já salva na sessão persistida, o `Runner` resolve o
`invocation_id` sozinho a partir do histórico (`_resolve_invocation_id_from_fr`).
Por isso basta `DatabaseSessionService` (SQLite) para a pendência
sobreviver a um reinício — nenhum estado em memória do processo é
necessário.

O formato exato de "FunctionResponse com name=adk_request_input" não está
documentado oficialmente; foi confirmado lendo
`google/adk/cli/agent_test_runner.py` do pacote instalado, que é o
"cliente fora do adk web" que a dica do enunciado menciona.
"""

from __future__ import annotations

import uuid
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException
from google.adk.runners import Runner
from google.adk.sessions import DatabaseSessionService
from google.genai import types

from . import armazenamento
from .config import ADK_SESSION_DB_PATH
from .modelos import Acessos, Pendencia, PedidoResponse, RespostaPendencia
from .workflow import montar_workflow

app = FastAPI(title="Esteira de acessos da Nimbus")

NOME_APP = "esteira"
USUARIO_RH = "rh"
NOME_FUNCAO_REQUEST_INPUT = "adk_request_input"

TIPOS_PENDENCIA = {"pergunta_rh": "dado_faltante", "aprovacao_gestor": "aprovacao"}

_session_service: DatabaseSessionService | None = None
_runner: Runner | None = None


def _db_url() -> str:
    ADK_SESSION_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite+aiosqlite:///{ADK_SESSION_DB_PATH}"


@app.on_event("startup")
async def _ao_subir() -> None:
    global _session_service, _runner
    armazenamento.inicializar()
    _session_service = DatabaseSessionService(db_url=_db_url())
    _runner = Runner(node=montar_workflow(), session_service=_session_service, app_name=NOME_APP)


def _pendencia_do_evento(evento: Any) -> dict[str, Any] | None:
    """Extrai a pendência de um evento de interrupção (`RequestInput`), ou None."""
    if not evento.long_running_tool_ids:
        return None
    chamada = evento.content.parts[0].function_call
    interrupt_id = chamada.id
    args = chamada.args or {}
    payload = args.get("payload") or {}
    pendencia = {
        "id": interrupt_id,
        "tipo": TIPOS_PENDENCIA.get(interrupt_id, interrupt_id),
        "mensagem": args.get("message"),
    }
    if "gestor" in payload:
        pendencia["gestor"] = payload["gestor"]["nome"]
    if "acessos_sensiveis" in payload:
        pendencia["acessos_sensiveis"] = payload["acessos_sensiveis"]
    return pendencia


def _acessos_do_resultado(tipo: str, saida_final: dict[str, Any] | None) -> Acessos:
    if not saida_final:
        return Acessos()
    if tipo == "admissao":
        criados = list(saida_final.get("aplicar_acesso_nao_sensiveis", []))
        criados += list(saida_final.get("aprovacao_gestor", {}).get("criados", []))
        return Acessos(criados=criados, revogados=[])
    revogados = list(saida_final.get("revogar_acesso", []))
    return Acessos(criados=[], revogados=revogados)


async def _rodar(pedido_id: str, mensagem: types.Content) -> None:
    """Roda (ou retoma) o workflow até ele pausar ou concluir, e salva o resultado."""
    assert _runner is not None and _session_service is not None

    pendencia_bruta: dict[str, Any] | None = None
    saida_final: dict[str, Any] | None = None
    async for evento in _runner.run_async(user_id=USUARIO_RH, session_id=pedido_id, new_message=mensagem):
        pendencia_bruta = _pendencia_do_evento(evento) or pendencia_bruta
        if evento.output is not None:
            saida_final = evento.output

    sessao = await _session_service.get_session(app_name=NOME_APP, user_id=USUARIO_RH, session_id=pedido_id)
    pedido_estruturado = sessao.state.get("pedido") if sessao else None
    tipo = pedido_estruturado["tipo"] if pedido_estruturado else None

    dados = armazenamento.carregar_pedido(pedido_id) or {}
    if pendencia_bruta is not None:
        dados["situacao"] = "aguardando_resposta"
        dados["pendencia"] = pendencia_bruta
    else:
        dados["situacao"] = "concluido"
        dados["pendencia"] = None
        dados["pedido"] = pedido_estruturado
        dados["acessos"] = _acessos_do_resultado(tipo or "admissao", saida_final).model_dump()
    armazenamento.salvar_pedido(pedido_id, dados)


def _resposta_de(pedido_id: str) -> PedidoResponse:
    dados = armazenamento.carregar_pedido(pedido_id)
    if dados is None:
        raise HTTPException(status_code=404, detail="pedido não existe")
    pendencia = dados.get("pendencia")
    return PedidoResponse(
        pedido_id=pedido_id,
        situacao=dados["situacao"],
        pendencia=Pendencia(**pendencia) if pendencia else None,
        pedido=dados.get("pedido"),
        acessos=Acessos(**dados.get("acessos", {})),
    )


@app.post("/pedidos", status_code=201, response_model=PedidoResponse)
async def abrir_pedido(corpo: dict[str, Any]) -> PedidoResponse:
    assert _session_service is not None
    texto = corpo["texto"]
    pedido_id = str(uuid.uuid4())

    await _session_service.create_session(app_name=NOME_APP, user_id=USUARIO_RH, session_id=pedido_id)
    armazenamento.salvar_pedido(pedido_id, {"situacao": "aguardando_resposta", "pendencia": None})
    armazenamento.registrar_trilha(pedido_id, "pedido_aberto", {"texto": texto})

    mensagem = types.Content(role="user", parts=[types.Part(text=texto)])
    await _rodar(pedido_id, mensagem)
    return _resposta_de(pedido_id)


@app.post("/pedidos/{pedido_id}/respostas", response_model=PedidoResponse)
async def responder_pendencia(pedido_id: str, corpo: RespostaPendencia) -> PedidoResponse:
    dados = armazenamento.carregar_pedido(pedido_id)
    if dados is None:
        raise HTTPException(status_code=404, detail="pedido não existe")
    pendencia_atual = dados.get("pendencia")
    if pendencia_atual is None or pendencia_atual.get("id") != corpo.pendencia_id:
        raise HTTPException(status_code=409, detail="não existe pendência com esse id nesse pedido")

    mensagem = types.Content(
        role="user",
        parts=[
            types.Part(
                function_response=types.FunctionResponse(
                    id=corpo.pendencia_id,
                    name=NOME_FUNCAO_REQUEST_INPUT,
                    response=corpo.resposta,
                )
            )
        ],
    )
    await _rodar(pedido_id, mensagem)
    return _resposta_de(pedido_id)


@app.get("/pedidos/{pedido_id}", response_model=PedidoResponse)
async def consultar_pedido(pedido_id: str) -> PedidoResponse:
    return _resposta_de(pedido_id)


@app.get("/pedidos/{pedido_id}/trilha")
async def consultar_trilha(pedido_id: str) -> list[dict[str, Any]]:
    if armazenamento.carregar_pedido(pedido_id) is None:
        raise HTTPException(status_code=404, detail="pedido não existe")
    return armazenamento.consultar_trilha(pedido_id)


def main() -> None:
    print("Esteira de acessos em http://localhost:8000")
    uvicorn.run(app, host="0.0.0.0", port=8000)


if __name__ == "__main__":
    main()
