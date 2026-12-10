"""Grafo do workflow da esteira de acessos.

Agente de LLM e nós de código convivem no mesmo grafo — no ADK, um `Agent`
já é um `BaseNode`, então `agente_extrator` entra como mais um nó. A lista
de acessos nunca é decidida por um agente: `calcular` é código puro, lendo
`dados/politica.json` via `esteira.politica`.

Forma do grafo::

    START -> extrator -> validar_e_perguntar -> calcular -> {roteamento por tipo}

    admissao:
        calcular -> {preparar_itens_nao_sensiveis -> aplicar_acesso_nao_sensiveis,
                     aprovacao_gestor} -> concluir_admissao

        `aprovacao_gestor` só pausa (RequestInput) se houver acesso sensível
        na política para este time; ao ser retomado com {"aprovado": bool},
        dispara o provisionamento dos sensíveis via `ctx.run_node()` (nó
        dinâmico, não uma aresta estática) ANTES de terminar — assim o
        JoinNode só espera dois predecessores fixos
        (`aplicar_acesso_nao_sensiveis` e `aprovacao_gestor`), nunca um
        terceiro nó condicional que às vezes não dispara.

    desligamento:
        calcular -> preparar_itens_revogacao -> revogar_acesso -> concluir_desligamento

Importante, confirmado rodando workflows de brinquede contra o ADK real
(não só lendo o código-fonte):

- O parâmetro que recebe a saída do nó anterior precisa se chamar
  literalmente ``node_input`` (modo padrão de binding, ``'state'``: qualquer
  outro nome é procurado em ``ctx.state``, não no valor que chegou pela
  aresta).
- Um nó ``parallel_worker=True`` exige uma *lista* como ``node_input`` — daí
  os nós ``preparar_itens_*``, que convertem o dict de `calcular` numa lista
  de itens antes do fan-out.
- O fan-out é paralelo de verdade (testado: N itens com `sleep` de 0.5s
  terminam em ~0.5s, não em ``N * 0.5s``).
- O output final do workflow só traz o que os `JoinNode`s agregam (dict
  `{nome_do_predecessor: output}`); por isso `calcular` guarda o pedido
  estruturado em `ctx.state["pedido"]` — `api.py` lê isso via
  `session.state`, não do output final.

A trilha de auditoria é gravada aqui dentro (em `esteira.armazenamento`),
não reconstruída a partir dos eventos do ADK em `api.py` — a dica do
enunciado avisa que a saída de um agente não chega ao plugin como saída de
nó, então uma trilha montada só de fora pode não ver o pedido extraído.
"""

from __future__ import annotations

import unicodedata
from typing import Any

from google.adk.agents.context import Context
from google.adk.events.event import Event
from google.adk.events.request_input import RequestInput
from google.adk.workflow import START, JoinNode, RetryConfig, Workflow, node

from . import armazenamento, diretorio_mcp, politica, sistemas
from .agente_extrator import agente_extrator
from .modelos import PedidoExtraido

RETRY_SISTEMAS = RetryConfig(
    max_attempts=8,
    initial_delay=0.5,
    max_delay=5.0,
    exceptions=[sistemas.SistemaIndisponivel],
)

NIVEIS_VALIDOS_MENSAGEM = "junior, pleno ou senior"


# --- validação do pedido + ciclo de pergunta ao RH ---------------------


def _normalizar_para_comparar(texto: str) -> str:
    """Casefold + sem acento + hífen tratado como espaço + sem flexão de gênero.

    O agente extrai o texto como foi dito ("engenheira de software", pedido
    sobre uma mulher), mas o diretório só guarda uma forma ("Engenheiro de
    software", id "engenheiro-de-software"). Comparar só por ``id``, ou até
    por ``id``/``nome`` sem tratar o gênero, faria o pedido pausar pedindo um
    dado que já foi dado — por isso cada palavra com mais de 3 letras
    terminada em "o" ou "a" perde essa vogal na comparação.
    """
    decomposto = unicodedata.normalize("NFKD", texto.casefold())
    sem_acento = "".join(c for c in decomposto if not unicodedata.combining(c))
    palavras = sem_acento.replace("-", " ").split()
    sem_genero = [p[:-1] if len(p) > 3 and p[-1] in "oa" else p for p in palavras]
    return " ".join(sem_genero)


async def _resolver_admissao(atual: PedidoExtraido) -> tuple[PedidoExtraido | None, tuple[str, str] | None]:
    if not atual.pessoa:
        return None, ("pessoa", "Quem é a pessoa admitida?")
    for campo, rotulo in (("time", "time"), ("cargo", "cargo"), ("nivel", "nível")):
        if not getattr(atual, campo):
            return None, (campo, f"Qual é o {rotulo} de {atual.pessoa}?")

    time_info = await diretorio_mcp.consultar_time(atual.time)
    if time_info is None:
        return None, ("time", f'Não encontrei o time "{atual.time}" no diretório da Nimbus. Qual é o time de {atual.pessoa}?')

    cargos, niveis = await diretorio_mcp.listar_cargos()
    alvo_cargo = _normalizar_para_comparar(atual.cargo)
    cargo_info = next(
        (c for c in cargos if alvo_cargo in (_normalizar_para_comparar(c["id"]), _normalizar_para_comparar(c["nome"]))),
        None,
    )
    if cargo_info is None:
        return None, ("cargo", f'Não encontrei o cargo "{atual.cargo}" no diretório da Nimbus. Qual é o cargo de {atual.pessoa}?')

    alvo_nivel = _normalizar_para_comparar(atual.nivel)
    nivel_info = next((n for n in niveis if alvo_nivel == _normalizar_para_comparar(n)), None)
    if nivel_info is None:
        return None, ("nivel", f'"{atual.nivel}" não é um nível válido na Nimbus ({NIVEIS_VALIDOS_MENSAGEM}). Qual é o nível de {atual.pessoa}?')

    # Normaliza pro `id` canônico do diretório: `calcular` faz lookup exato em
    # `politica.json` por essa chave, e o contrato da API também devolve o
    # `id` (ex. "engenheiro-de-software"), não o texto como foi dito.
    resolvido = atual.model_copy(update={"time": time_info["id"], "cargo": cargo_info["id"], "nivel": nivel_info})
    return resolvido, None


async def _resolver_desligamento(atual: PedidoExtraido) -> tuple[PedidoExtraido | None, tuple[str, str] | None]:
    if not atual.pessoa:
        return None, ("pessoa", "Quem é a pessoa a desligar?")
    colaborador = await diretorio_mcp.consultar_colaborador(atual.pessoa)
    if colaborador is None or colaborador.get("situacao") != "ativo":
        return None, ("pessoa", f"Não encontrei {atual.pessoa} como colaborador ativo no diretório da Nimbus. Pode confirmar o nome completo?")
    resolvido = atual.model_copy(
        update={
            "pessoa": colaborador["nome"],
            "time": colaborador["time"],
            "cargo": colaborador["cargo"],
            "nivel": colaborador["nivel"],
        }
    )
    return resolvido, None


async def _resolver(atual: PedidoExtraido) -> tuple[PedidoExtraido | None, tuple[str, str] | None]:
    if atual.tipo == "desligamento":
        return await _resolver_desligamento(atual)
    return await _resolver_admissao(atual)


def _mensagem_para_reextrair(atual: PedidoExtraido, campo: str, resposta_rh: str) -> str:
    base = atual.model_copy(update={campo: None})
    return (
        f"Pedido em andamento: {base.model_dump_json()}\n"
        f'Pergunta feita ao RH sobre o campo "{campo}": resposta recebida: "{resposta_rh}"\n'
        f'Devolva o pedido atualizado, preenchendo o campo "{campo}" com o que a resposta indica.'
    )


@node(rerun_on_resume=True)
async def validar_e_perguntar(node_input: PedidoExtraido, *, ctx: Context):
    """Confere pessoa/time/cargo/nível no diretório (via MCP).

    Pausa com `RequestInput` quando falta um dado ou o dado citado não
    existe; ao ser retomado, reencaminha a resposta do RH pro
    `agente_extrator` (pedindo só o campo em disputa) e valida de novo —
    reusando o mesmo `interrupt_id`, que o ADK documenta suportar num ciclo
    de recusa/retentativa. `ctx.state` guarda o pedido entre tentativas
    porque `node_input` continua sendo sempre a extração original a cada
    nova execução deste nó.
    """
    baseline = ctx.state.get("validacao_pedido")
    atual = PedidoExtraido(**baseline) if baseline is not None else node_input

    resposta_rh = ctx.resume_inputs.get("pergunta_rh")
    if resposta_rh is not None:
        texto_resposta = resposta_rh["texto"]
        campo_em_disputa = ctx.state.get("campo_em_disputa", "")
        armazenamento.registrar_trilha(ctx.session.id, "resposta_rh", {"campo": campo_em_disputa, "resposta": texto_resposta})
        # `ctx.run_node` sem `run_id` explícito usa sempre o mesmo `node_path`
        # (default `run_id='1'`) a cada rerun deste nó — numa segunda recusa
        # seguida de resposta certa, o ADK reidrata (reaproveita) a extração
        # da primeira tentativa em vez de rodar de novo. Por isso cada
        # tentativa de reextração usa um `run_id` próprio.
        tentativa = ctx.state.get("tentativas_pergunta_rh", 0) + 1
        ctx.state["tentativas_pergunta_rh"] = tentativa
        extraido = await ctx.run_node(
            agente_extrator, _mensagem_para_reextrair(atual, campo_em_disputa, texto_resposta), run_id=f"tentativa-{tentativa}"
        )
        atual = extraido if isinstance(extraido, PedidoExtraido) else PedidoExtraido(**extraido)
        ctx.state["validacao_pedido"] = atual.model_dump()

    resolvido, problema = await _resolver(atual)
    if problema is not None:
        campo, mensagem = problema
        ctx.state["campo_em_disputa"] = campo
        ctx.state["validacao_pedido"] = atual.model_dump()
        armazenamento.registrar_trilha(ctx.session.id, "pergunta_rh", {"campo": campo, "mensagem": mensagem})
        yield RequestInput(
            interrupt_id="pergunta_rh",
            message=mensagem,
            response_schema={"type": "object", "properties": {"texto": {"type": "string"}}, "required": ["texto"]},
        )
        return

    assert resolvido is not None
    armazenamento.registrar_trilha(ctx.session.id, "pedido_estruturado", resolvido.model_dump())
    yield resolvido.model_dump()


# --- cálculo dos acessos (Garantia 1) -----------------------------------


@node
async def calcular(node_input: dict[str, Any], *, ctx: Context):
    """Código puro + uma consulta MCP (gestor do time): nunca um LLM.

    Emite `route=node_input["tipo"]` explicitamente — sem isso o
    roteamento `{"admissao": ..., "desligamento": ...}` na aresta seguinte
    não tem como saber qual ramo tomar.

    Guarda o pedido estruturado em `ctx.state["pedido"]`: é dali que
    `api.py` vai lê-lo depois (via `session.state`), já que o output final
    do workflow só traz o que os `JoinNode`s agregam, não os passos
    intermediários.
    """
    pol = politica.carregar_politica()
    acessos = politica.calcular_acessos(pol, node_input["time"], node_input["nivel"])
    nao_sensiveis, sensiveis = politica.separar_sensiveis(pol, acessos)
    ctx.state["pedido"] = {
        "tipo": node_input["tipo"],
        "pessoa": node_input["pessoa"],
        "time": node_input["time"],
        "cargo": node_input.get("cargo"),
        "nivel": node_input.get("nivel"),
    }
    resultado: dict[str, Any] = {
        "tipo": node_input["tipo"],
        "pessoa": node_input["pessoa"],
        "time": node_input["time"],
        "email": politica.montar_email(node_input["pessoa"]),
        "nao_sensiveis": nao_sensiveis,
        "sensiveis": sensiveis,
    }
    if node_input["tipo"] == "admissao":
        time_info = await diretorio_mcp.consultar_time(node_input["time"])
        assert time_info is not None, "validar_e_perguntar já confirmou que o time existe"
        resultado["gestor"] = time_info["gestor"]
    yield Event(output=resultado, route=node_input["tipo"])


# --- montagem dos itens de acesso (dict -> lista, exigido pelo fan-out) --


def _montar_itens(email: str, acessos: dict[str, Any]) -> list[dict[str, Any]]:
    itens: list[dict[str, Any]] = []
    if acessos.get("email"):
        itens.append({"sistema": "email", "recurso": "conta", "email": email})
    for time in acessos.get("times_github", []):
        itens.append({"sistema": "github", "recurso": time, "email": email})
    for canal in acessos.get("canais", []):
        itens.append({"sistema": "chat", "recurso": canal, "email": email})
    for papel in acessos.get("papeis_nuvem", []):
        itens.append({"sistema": "nuvem", "recurso": papel, "email": email})
    return itens


@node
async def preparar_itens_nao_sensiveis(node_input: dict[str, Any]) -> list[dict[str, Any]]:
    return _montar_itens(node_input["email"], node_input["nao_sensiveis"])


@node
async def preparar_itens_revogacao(node_input: dict[str, Any]) -> list[dict[str, Any]]:
    itens = _montar_itens(node_input["email"], node_input["nao_sensiveis"])
    itens += _montar_itens(node_input["email"], node_input["sensiveis"])
    return itens


# --- provisionamento / revogação, um item por vez, em paralelo ----------


async def _despachar_criacao(item: dict[str, Any], chave_idempotencia: str) -> dict[str, Any]:
    sistema, email, recurso = item["sistema"], item["email"], item["recurso"]
    if sistema == "email":
        await sistemas.criar_conta_email(email)
    elif sistema == "github":
        await sistemas.adicionar_membro_github(recurso, email)
    elif sistema == "chat":
        await sistemas.adicionar_membro_chat(recurso, email, chave_idempotencia)
    elif sistema == "nuvem":
        await sistemas.atribuir_papel_nuvem(email, recurso)
    else:
        raise ValueError(f"sistema desconhecido: {sistema}")
    return {"sistema": sistema, "recurso": recurso}


async def _despachar_revogacao(item: dict[str, Any]) -> dict[str, Any]:
    sistema, email, recurso = item["sistema"], item["email"], item["recurso"]
    if sistema == "email":
        await sistemas.remover_conta_email(email)
    elif sistema == "github":
        await sistemas.remover_membro_github(recurso, email)
    elif sistema == "chat":
        await sistemas.remover_membro_chat(recurso, email)
    elif sistema == "nuvem":
        await sistemas.remover_atribuicoes_nuvem(email, recurso)
    else:
        raise ValueError(f"sistema desconhecido: {sistema}")
    return {"sistema": sistema, "recurso": recurso}


@node(parallel_worker=True, retry_config=RETRY_SISTEMAS)
async def aplicar_acesso_nao_sensiveis(node_input: dict[str, Any], *, ctx: Context) -> dict[str, Any]:
    chave = f"{ctx.session.id}:{node_input['sistema']}:{node_input['recurso']}:{node_input['email']}"
    resultado = await _despachar_criacao(node_input, chave)
    armazenamento.registrar_trilha(ctx.session.id, "chamada_sistema", {"acao": "criar", **resultado})
    return resultado


@node(parallel_worker=True, retry_config=RETRY_SISTEMAS)
async def aplicar_acesso_sensivel(node_input: dict[str, Any], *, ctx: Context) -> dict[str, Any]:
    chave = f"{ctx.session.id}:{node_input['sistema']}:{node_input['recurso']}:{node_input['email']}"
    resultado = await _despachar_criacao(node_input, chave)
    armazenamento.registrar_trilha(ctx.session.id, "chamada_sistema", {"acao": "criar", **resultado})
    return resultado


@node(parallel_worker=True, retry_config=RETRY_SISTEMAS)
async def revogar_acesso(node_input: dict[str, Any], *, ctx: Context) -> dict[str, Any]:
    resultado = await _despachar_revogacao(node_input)
    armazenamento.registrar_trilha(ctx.session.id, "chamada_sistema", {"acao": "revogar", **resultado})
    return resultado


# --- aprovação do gestor (Garantia 2) -----------------------------------


def _descrever_sensiveis(sensiveis: dict[str, Any]) -> str:
    partes = []
    if sensiveis.get("times_github"):
        partes.append("time(s) de GitHub " + ", ".join(sensiveis["times_github"]))
    if sensiveis.get("canais"):
        partes.append("canal(is) " + ", ".join(sensiveis["canais"]))
    if sensiveis.get("papeis_nuvem"):
        partes.append("papel(is) de nuvem " + ", ".join(sensiveis["papeis_nuvem"]))
    return "; ".join(partes)


@node(rerun_on_resume=True)
async def aprovacao_gestor(node_input: dict[str, Any], *, ctx: Context):
    """Pausa pedindo ao gestor aprovação dos acessos sensíveis.

    Sem sensível nenhum, conclui direto sem perguntar nada. Aprovado,
    dispara `aplicar_acesso_sensivel` como nó dinâmico (`ctx.run_node()`)
    para cada item, em paralelo, e só então conclui — por isso
    `concluir_admissao` nunca precisa de uma terceira aresta condicional.
    """
    sensiveis = node_input["sensiveis"]
    tem_sensivel = any(sensiveis.get(chave) for chave in ("times_github", "canais", "papeis_nuvem"))
    if not tem_sensivel:
        yield {"aprovado": None, "criados": []}
        return

    resposta = ctx.resume_inputs.get("aprovacao_gestor")
    if resposta is None:
        gestor = node_input["gestor"]
        mensagem = (
            f"{gestor['nome']} ({gestor['email']}), a admissão de {node_input['pessoa']} inclui acessos sensíveis: "
            f"{_descrever_sensiveis(sensiveis)}. Aprova a criação deles?"
        )
        armazenamento.registrar_trilha(ctx.session.id, "pergunta_aprovacao", {"gestor": gestor, "mensagem": mensagem})
        yield RequestInput(
            interrupt_id="aprovacao_gestor",
            message=mensagem,
            payload={"gestor": gestor, "acessos_sensiveis": sensiveis},
            response_schema={"type": "object", "properties": {"aprovado": {"type": "boolean"}}},
        )
        return

    if not resposta.get("aprovado"):
        armazenamento.registrar_trilha(ctx.session.id, "decisao_gestor", {"aprovado": False})
        yield {"aprovado": False, "criados": []}
        return

    itens = _montar_itens(node_input["email"], sensiveis)
    resultados = await ctx.run_node(aplicar_acesso_sensivel, itens)
    armazenamento.registrar_trilha(ctx.session.id, "decisao_gestor", {"aprovado": True, "criados": resultados})
    yield {"aprovado": True, "criados": resultados}


concluir_admissao = JoinNode(name="concluir_admissao")
concluir_desligamento = JoinNode(name="concluir_desligamento")


def montar_workflow() -> Workflow:
    return Workflow(
        name="esteira",
        edges=[
            (START, agente_extrator, validar_e_perguntar, calcular),
            (
                calcular,
                {
                    "admissao": (preparar_itens_nao_sensiveis, aprovacao_gestor),
                    "desligamento": preparar_itens_revogacao,
                },
            ),
            (preparar_itens_nao_sensiveis, aplicar_acesso_nao_sensiveis),
            (preparar_itens_revogacao, revogar_acesso),
            ((aplicar_acesso_nao_sensiveis, aprovacao_gestor), concluir_admissao),
            (revogar_acesso, concluir_desligamento),
        ],
    )
