"""Verifica o fluxo completo da esteira (API + workflow + ADK Runner de
verdade) substituindo só o agente extrator e os clientes dos 4 sistemas por
dublês — assim não precisa de chave Gemini nem dos serviços da Nimbus no ar
pra validar o encadeamento em si: `validar_e_perguntar` pausando e
retomando, roteamento admissão/desligamento, fan-out paralelo, agregação
do `JoinNode`, e o nó dinâmico de `aprovacao_gestor`.

Roda:

    uv run python scripts/verificacoes/fluxo_completo_com_dubles.py

Cobre três cenários:

1. Carla Mendes — pedido completo, sem pendência nenhuma.
2. Rodrigo Salles — falta o time, pausa com `dado_faltante`, responde e conclui.
3. Beatriz Nunes — acesso sensível, pausa com `aprovacao`, aprova e conclui.
"""

from __future__ import annotations

import os

os.environ.setdefault("GOOGLE_API_KEY", "chave-fake-so-para-este-script")
os.environ.setdefault("ESTEIRA_DB_PATH", "var/verificacao_fluxo_completo.db")

from google.adk.workflow import node  # noqa: E402

import esteira.workflow as wf  # noqa: E402

# --- dublê do diretório: só os times/cargos usados pelos cenários abaixo ---

TIMES = {
    "risco": {"id": "risco", "nome": "Risco", "gestor": {"nome": "Otávio Lins", "email": "otavio.lins@nimbus.dev"}},
    "dados": {"id": "dados", "nome": "Dados", "gestor": {"nome": "Caio Ferraz", "email": "caio.ferraz@nimbus.dev"}},
    "plataforma": {"id": "plataforma", "nome": "Plataforma", "gestor": {"nome": "Sofia Arantes", "email": "sofia.arantes@nimbus.dev"}},
}
CARGOS = [{"id": "engenheiro-de-software", "nome": "Engenheiro de software"}, {"id": "analista-de-produto", "nome": "Analista de produto"}]
NIVEIS = ["junior", "pleno", "senior"]


async def _consultar_time_fake(nome_ou_id):
    return TIMES.get(nome_ou_id)


async def _listar_cargos_fake():
    return CARGOS, NIVEIS


async def _consultar_colaborador_fake(nome_ou_email):
    return None


wf.diretorio_mcp.consultar_time = _consultar_time_fake
wf.diretorio_mcp.listar_cargos = _listar_cargos_fake
wf.diretorio_mcp.consultar_colaborador = _consultar_colaborador_fake

# --- dublê dos 4 sistemas: só registra a chamada, sem HTTP de verdade ------

CHAMADAS: list[tuple[str, tuple]] = []


async def _registrar(nome, *args):
    CHAMADAS.append((nome, args))


wf.sistemas.criar_conta_email = lambda email: _registrar("criar_conta_email", email)
wf.sistemas.adicionar_membro_github = lambda t, e: _registrar("adicionar_membro_github", t, e)
wf.sistemas.adicionar_membro_chat = lambda c, e, k: _registrar("adicionar_membro_chat", c, e, k)
wf.sistemas.atribuir_papel_nuvem = lambda e, p: _registrar("atribuir_papel_nuvem", e, p)

# --- dublê do agente extrator: casamento simples de texto, sem Gemini -----


@node
async def extrator_fake(node_input: str):
    texto = node_input
    if "Rodrigo" in texto and "dados" not in texto.lower():
        return {"tipo": "admissao", "pessoa": "Rodrigo Salles", "time": None, "cargo": "analista-de-produto", "nivel": "pleno"}
    if "Rodrigo" in texto:
        return {"tipo": "admissao", "pessoa": "Rodrigo Salles", "time": "dados", "cargo": "analista-de-produto", "nivel": "pleno"}
    if "Carla" in texto:
        return {"tipo": "admissao", "pessoa": "Carla Mendes", "time": "risco", "cargo": "engenheiro-de-software", "nivel": "pleno"}
    if "Beatriz" in texto:
        return {"tipo": "admissao", "pessoa": "Beatriz Nunes", "time": "plataforma", "cargo": "engenheiro-de-software", "nivel": "senior"}
    raise ValueError(f"texto inesperado no dublê: {texto!r}")


extrator_fake.name = "extrator_de_pedido"
wf.agente_extrator = extrator_fake

import esteira.api as api  # noqa: E402

api.montar_workflow = wf.montar_workflow

from fastapi.testclient import TestClient  # noqa: E402

with TestClient(api.app) as cliente:
    print("=== Cenário 1: pedido completo (Carla Mendes, sem pendência) ===")
    r = cliente.post("/pedidos", json={"texto": "Admissão da Carla Mendes, engenheira de software plena no time de Risco."})
    assert r.status_code == 201, r.text
    assert r.json()["situacao"] == "concluido", r.json()
    assert r.json()["pendencia"] is None
    print("OK —", len(r.json()["acessos"]["criados"]), "acessos criados em paralelo.")

    print()
    print("=== Cenário 2: falta o time (Rodrigo Salles) -> pausa -> resposta ===")
    r = cliente.post("/pedidos", json={"texto": "Admissão do Rodrigo Salles como analista de produto pleno."})
    assert r.status_code == 201, r.text
    assert r.json()["situacao"] == "aguardando_resposta", r.json()
    pendencia = r.json()["pendencia"]
    assert pendencia["tipo"] == "dado_faltante", pendencia
    pedido_id = r.json()["pedido_id"]

    r2 = cliente.post(f"/pedidos/{pedido_id}/respostas", json={"pendencia_id": pendencia["id"], "resposta": {"texto": "É do time de Dados"}})
    assert r2.status_code == 200, r2.text
    assert r2.json()["situacao"] == "concluido", r2.json()
    print("OK — reextraiu o time depois da resposta, concluiu com", len(r2.json()["acessos"]["criados"]), "acessos.")

    print()
    print("=== Cenário 3: acesso sensível (Beatriz Nunes) -> pausa de aprovação -> aprovado ===")
    r = cliente.post("/pedidos", json={"texto": "Admissão da Beatriz Nunes, engenheira de software sênior no time de Plataforma."})
    assert r.status_code == 201, r.text
    assert r.json()["situacao"] == "aguardando_resposta", r.json()
    pendencia = r.json()["pendencia"]
    assert pendencia["tipo"] == "aprovacao", pendencia
    assert pendencia["gestor"] == "Sofia Arantes", pendencia
    assert pendencia["acessos_sensiveis"]["times_github"] == ["infraestrutura"], pendencia
    pedido_id = r.json()["pedido_id"]

    r3 = cliente.post(f"/pedidos/{pedido_id}/respostas", json={"pendencia_id": pendencia["id"], "resposta": {"aprovado": True}})
    assert r3.status_code == 200, r3.text
    assert r3.json()["situacao"] == "concluido", r3.json()
    criados = r3.json()["acessos"]["criados"]
    assert {"sistema": "github", "recurso": "infraestrutura"} in criados, criados
    assert {"sistema": "nuvem", "recurso": "deploy-producao"} in criados, criados
    print("OK — nó dinâmico de aprovação disparou e concluiu com", len(criados), "acessos (incluindo os sensíveis).")

    print()
    print(f"{len(CHAMADAS)} chamadas despachadas aos sistemas (dublê) ao longo dos 3 cenários.")
    print()
    print("TODOS OS CENÁRIOS PASSARAM.")
