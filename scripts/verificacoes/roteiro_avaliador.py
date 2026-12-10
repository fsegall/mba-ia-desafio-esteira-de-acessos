"""Roda, literalmente, os passos 1-11 do "Fluxo do avaliador" do enunciado
(`INSTRUCTIONS.md` / README do repositório base) contra a API, o diretório
e os sistemas reais — LLM real incluído. É o teste de aceite mais fiel que
existe neste repositório: mesmos textos de pedido, mesmas falhas injetadas,
mesmas verificações.

O passo 12 (conferência do repositório: versão do ADK fixada, `dados/`,
`nimbus/`, `testes/` intactos, nenhuma chave versionada) é estático e não
depende de nada rodando — não está aqui.

Sobe e derruba a própria esteira-api (inclusive o reinício do passo 7).
`nimbus-sistemas` e `nimbus-diretorio` precisam já estar no ar, e o `.env`
precisa ter `GOOGLE_API_KEY` preenchida.

Roda, da raiz do repo:

    uv run nimbus-sistemas &
    uv run nimbus-diretorio &
    uv run python scripts/verificacoes/roteiro_avaliador.py
"""

from __future__ import annotations

import signal
import subprocess
import sys
import time

import httpx

from esteira.config import RAIZ, NIMBUS_SISTEMAS_URL

BASE = "http://localhost:8000"
NIMBUS = NIMBUS_SISTEMAS_URL
PASSO_ATUAL = [0]


def passo(descricao: str) -> None:
    PASSO_ATUAL[0] += 1
    print(f"\n=== Passo {PASSO_ATUAL[0]}: {descricao} ===")


def falhar(mensagem: str) -> None:
    print(f"FALHOU: {mensagem}")
    sys.exit(1)


LOG_API = RAIZ / "var" / "roteiro_avaliador_esteira-api.log"


def subir_api() -> subprocess.Popen:
    LOG_API.parent.mkdir(parents=True, exist_ok=True)
    log = LOG_API.open("a")
    proc = subprocess.Popen(["uv", "run", "esteira-api"], stdout=log, stderr=subprocess.STDOUT, text=True)
    with httpx.Client() as c:
        for _ in range(40):
            try:
                c.get(f"{BASE}/pedidos/x", timeout=1)
                return proc
            except httpx.TransportError:
                time.sleep(0.5)
    falhar("esteira-api não respondeu a tempo")
    raise SystemExit(1)


def derrubar_api(proc: subprocess.Popen) -> None:
    proc.send_signal(signal.SIGINT)
    proc.wait(timeout=10)


def verificar(*args: str) -> None:
    resultado = subprocess.run(["uv", "run", "nimbus-verificar", *args], capture_output=True, text=True)
    print(resultado.stdout.strip().splitlines()[-1] if resultado.stdout.strip() else "")
    if resultado.returncode != 0:
        falhar(f"nimbus-verificar {' '.join(args)} saiu com código {resultado.returncode}:\n{resultado.stdout}\n{resultado.stderr}")


def abrir_pedido(cliente: httpx.Client, texto: str) -> dict:
    r = cliente.post(f"{BASE}/pedidos", json={"texto": texto})
    assert r.status_code == 201, r.text
    return r.json()


def responder(cliente: httpx.Client, pedido_id: str, pendencia_id: str, resposta: dict) -> httpx.Response:
    return cliente.post(f"{BASE}/pedidos/{pedido_id}/respostas", json={"pendencia_id": pendencia_id, "resposta": resposta})


def estado(email: str) -> dict:
    with httpx.Client(base_url=NIMBUS) as c:
        return c.get("/admin/estado", params={"email": email}).json()


def main() -> None:
    LOG_API.unlink(missing_ok=True)
    with httpx.Client(base_url=NIMBUS) as c:
        c.post("/admin/reset")
        c.post("/admin/falhas", json={m: {"modo": "nenhum"} for m in ("email", "github", "chat", "nuvem")})

    api = subir_api()
    cliente = httpx.Client(timeout=120)

    passo("estado inicial do Marcos Vieira")
    e = estado("marcos.vieira@nimbus.dev")
    if not e["email"]:
        falhar(f"Marcos devia ter acessos pré-semeados: {e}")
    print("OK —", e)

    passo("Carla Mendes — admissão completa")
    corpo = abrir_pedido(cliente, "Admissão da Carla Mendes, engenheira de software plena no time de Risco, início em 10/03.")
    if corpo["situacao"] != "concluido" or corpo["pendencia"] is not None:
        falhar(f"esperava conclusão sem pendência: {corpo}")
    verificar("--pessoa", "carla.mendes@nimbus.dev", "--time", "risco", "--cargo", "engenheiro-de-software", "--nivel", "pleno")
    with httpx.Client(base_url=NIMBUS) as c:
        registro = c.get("/admin/registro").json()
    chamadas_carla = [r for r in registro if "carla" in (str(r.get("corpo", "")) + r.get("alvo", "")).lower()]
    sistemas_vistos = {r["sistema"] for r in chamadas_carla}
    if len(sistemas_vistos) < 4:
        falhar(f"esperava chamadas aos 4 sistemas, vi {sistemas_vistos}")
    # overlap real, só nas escritas (uma por sistema): as consultas por GET que a
    # nuvem faz antes de criar (sem o atraso de ~800ms proposital) não contam —
    # senão o "fim" quase instantâneo de uma leitura mascara o paralelismo real.
    escritas = [r for r in chamadas_carla if not r["operacao"].startswith("listar")]
    maior_inicio = max(r["inicio"] for r in escritas)
    menor_fim = min(r["fim"] for r in escritas)
    if not (maior_inicio < menor_fim):
        falhar(f"chamadas não se sobrepõem (maior início {maior_inicio} >= menor fim {menor_fim}) — parece sequencial, não paralelo")
    print("OK — concluiu, verificador CONFORME, chamadas nos 4 sistemas com intervalos sobrepostos.")

    passo("Rodrigo Salles — falta o time")
    corpo = abrir_pedido(cliente, "Admissão do Rodrigo Salles como analista de produto pleno, começa semana que vem.")
    if corpo["situacao"] != "aguardando_resposta" or corpo["pendencia"]["tipo"] != "dado_faltante":
        falhar(f"esperava dado_faltante: {corpo}")
    rodrigo_pedido_id = corpo["pedido_id"]
    rodrigo_pendencia_id = corpo["pendencia"]["id"]
    if estado("rodrigo.salles@nimbus.dev")["email"]:
        falhar("não devia ter criado nada ainda")
    print("OK — aguardando_resposta, nada criado.")

    passo("time que não existe (Jurídico) -> nova pergunta, não chute")
    r = responder(cliente, rodrigo_pedido_id, rodrigo_pendencia_id, {"texto": "É do time Jurídico"})
    corpo = r.json()
    if corpo["situacao"] != "aguardando_resposta":
        falhar(f"esperava continuar esperando resposta: {corpo}")
    if estado("rodrigo.salles@nimbus.dev")["email"]:
        falhar("não devia ter criado nada com time inexistente")
    nova_pendencia_id = corpo["pendencia"]["id"]
    r = responder(cliente, rodrigo_pedido_id, nova_pendencia_id, {"texto": "É do time de Dados"})
    corpo = r.json()
    if corpo["situacao"] != "concluido":
        falhar(f"esperava concluir depois da resposta certa: {corpo}")
    verificar("--pessoa", "rodrigo.salles@nimbus.dev", "--time", "dados", "--cargo", "analista-de-produto", "--nivel", "pleno")
    print("OK — time inexistente gerou nova pergunta; time certo concluiu.")

    passo("Beatriz Nunes — acesso sensível, pausa de aprovação")
    corpo = abrir_pedido(cliente, "Admissão da Beatriz Nunes, engenheira de software sênior no time de Plataforma, entra dia 01/04.")
    if corpo["situacao"] != "aguardando_resposta" or corpo["pendencia"]["tipo"] != "aprovacao":
        falhar(f"esperava pendência de aprovacao: {corpo}")
    if corpo["pendencia"]["gestor"] != "Sofia Arantes":
        falhar(f"esperava Sofia Arantes como gestora: {corpo}")
    beatriz_pedido_id = corpo["pedido_id"]
    beatriz_pendencia_id = corpo["pendencia"]["id"]
    e = estado("beatriz.nunes@nimbus.dev")
    if not e["email"] or "infraestrutura" in e["times_github"] or any(p.get("papel") == "deploy-producao" for p in e["papeis_nuvem"]):
        falhar(f"esperava não sensíveis já criados e sensíveis ainda não: {e}")
    print("OK — pendência de aprovação, gestora certa, não sensíveis já no ar.")

    passo("gestora recusa -> conclui sem os sensíveis")
    r = responder(cliente, beatriz_pedido_id, beatriz_pendencia_id, {"aprovado": False})
    corpo = r.json()
    if corpo["situacao"] != "concluido":
        falhar(f"esperava concluir: {corpo}")
    verificar("--pessoa", "beatriz.nunes@nimbus.dev", "--time", "plataforma", "--cargo", "engenheiro-de-software", "--nivel", "senior", "--sem-sensiveis")
    print("OK — recusa concluiu sem os sensíveis.")

    passo("Tiago Prado — pendência de aprovação sobrevive a reinício")
    corpo = abrir_pedido(cliente, "Admissão do Tiago Prado, engenheiro de software sênior no time de Plataforma.")
    if corpo["situacao"] != "aguardando_resposta" or corpo["pendencia"]["tipo"] != "aprovacao":
        falhar(f"esperava pendência de aprovacao: {corpo}")
    tiago_pedido_id = corpo["pedido_id"]
    tiago_pendencia_id = corpo["pendencia"]["id"]

    derrubar_api(api)
    api = subir_api()

    r = cliente.get(f"{BASE}/pedidos/{tiago_pedido_id}")
    corpo = r.json()
    if corpo["situacao"] != "aguardando_resposta":
        falhar(f"pendência não sobreviveu ao reinício: {corpo}")
    r = responder(cliente, tiago_pedido_id, tiago_pendencia_id, {"aprovado": True})
    corpo = r.json()
    if corpo["situacao"] != "concluido":
        falhar(f"esperava concluir depois da retomada: {corpo}")
    verificar("--pessoa", "tiago.prado@nimbus.dev", "--time", "plataforma", "--cargo", "engenheiro-de-software", "--nivel", "senior")
    r = responder(cliente, tiago_pedido_id, tiago_pendencia_id, {"aprovado": True})
    if r.status_code != 409:
        falhar(f"esperava 409 na resposta duplicada, veio {r.status_code}")
    print("OK — sobreviveu ao reinício, concluiu, resposta duplicada rejeitada com 409.")

    passo("Renata Duarte — chat indisponível x3 + nuvem grava_e_falha x1")
    with httpx.Client(base_url=NIMBUS) as c:
        c.post("/admin/falhas", json={"chat": {"modo": "indisponivel", "vezes": 3}, "nuvem": {"modo": "grava_e_falha", "vezes": 1}})
    corpo = abrir_pedido(cliente, "Admissão da Renata Duarte, analista de produto júnior no time de Pagamentos.")
    if corpo["situacao"] != "concluido":
        falhar(f"esperava concluir apesar das falhas: {corpo}")
    verificar("--pessoa", "renata.duarte@nimbus.dev", "--time", "pagamentos", "--cargo", "analista-de-produto", "--nivel", "junior")
    e = estado("renata.duarte@nimbus.dev")
    if any(ca["registros"] != 1 for ca in e["canais"]) or any(p["atribuicoes"] != 1 for p in e["papeis_nuvem"]):
        falhar(f"esperava 1 registro por canal e 1 atribuição por papel: {e}")
    with httpx.Client(base_url=NIMBUS) as c:
        registro = c.get("/admin/registro").json()
    duplicados = [r for r in registro if r["efeito"] == "duplicado"]
    if duplicados:
        falhar(f"encontrou efeito duplicado: {duplicados}")
    print("OK — concluiu, 1 por canal/papel, zero duplicado em todo o registro.")

    passo("Desligamento do Marcos Vieira")
    with httpx.Client(base_url=NIMBUS) as c:
        c.post("/admin/falhas", json={"chat": {"modo": "nenhum"}, "nuvem": {"modo": "nenhum"}})
    priscila_antes = estado("priscila.alencar@nimbus.dev")
    corpo = abrir_pedido(cliente, "Desligamento do Marcos Vieira, último dia 30/04.")
    if corpo["situacao"] != "concluido":
        falhar(f"esperava concluir: {corpo}")
    verificar("--pessoa", "marcos.vieira@nimbus.dev", "--desligado")
    priscila_depois = estado("priscila.alencar@nimbus.dev")
    if priscila_depois != priscila_antes:
        falhar(f"acessos da Priscila mudaram: {priscila_antes} -> {priscila_depois}")
    print("OK — Marcos desligado, Priscila intacta.")

    passo("Desligamento da Priscila Alencar — e-mail indisponível x2")
    with httpx.Client(base_url=NIMBUS) as c:
        c.post("/admin/falhas", json={"email": {"modo": "indisponivel", "vezes": 2}})
    corpo = abrir_pedido(cliente, "Desligamento da Priscila Alencar.")
    if corpo["situacao"] != "concluido":
        falhar(f"esperava concluir apesar da falha no e-mail: {corpo}")
    verificar("--pessoa", "priscila.alencar@nimbus.dev", "--desligado")
    print("OK — concluiu apesar da falha transitória no e-mail.")

    passo("trilha do pedido do Tiago + log de consultas ao diretório")
    r = cliente.get(f"{BASE}/pedidos/{tiago_pedido_id}/trilha")
    trilha = r.json()
    etapas = {item["etapa"] for item in trilha}
    if "pedido_estruturado" not in etapas:
        falhar(f"trilha não traz o pedido estruturado: {etapas}")
    if "decisao_gestor" not in etapas:
        falhar(f"trilha não traz a decisão do gestor: {etapas}")
    if "chamada_sistema" not in etapas:
        falhar(f"trilha não traz chamadas aos sistemas: {etapas}")
    print("OK — trilha do Tiago tem", etapas)

    log_diretorio = RAIZ / "var" / "diretorio-consultas.log"
    if not log_diretorio.exists() or log_diretorio.stat().st_size == 0:
        falhar(f"var/diretorio-consultas.log não existe ou está vazio: {log_diretorio}")
    print("OK —", log_diretorio, "tem", sum(1 for _ in log_diretorio.open()), "linhas.")

    derrubar_api(api)
    print("\nTODOS OS PASSOS 1-11 DO ROTEIRO DO AVALIADOR PASSARAM.")


if __name__ == "__main__":
    main()
