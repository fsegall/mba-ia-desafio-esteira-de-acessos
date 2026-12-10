# Acesso na medida: a esteira de acessos da Nimbus

Esteira de provisionamento de acessos para a Nimbus: um pedido de admissão ou desligamento em português chega em texto livre, um agente (Gemini, via Google ADK) extrai os dados, e todo o resto — conferência contra o diretório, cálculo de acessos, aprovação do gestor para o que é sensível, e o provisionamento nos quatro sistemas — é código determinístico, nunca o modelo.

Fork de [`devfullcycle/mba-ia-desafio-esteira-de-acessos`](https://github.com/devfullcycle/mba-ia-desafio-esteira-de-acessos); `dados/`, `nimbus/` e `testes/` continuam idênticos ao repositório base.

## Arquitetura

### O pipeline

```
START ──▶ agente_extrator ──▶ validar_e_perguntar ──▶ calcular ──▶ (roteia por tipo)

admissão:
    calcular ──┬──▶ preparar_itens_nao_sensiveis ──▶ aplicar_acesso_nao_sensiveis ──┐
               └──▶ aprovacao_gestor ───────────────────────────────────────────────┼──▶ concluir_admissao
                        (se aprovado, dispara aplicar_acesso_sensivel como nó       │
                         dinâmico — ver "Por que um nó dinâmico" abaixo)            │

desligamento:
    calcular ──▶ preparar_itens_revogacao ──▶ revogar_acesso ──▶ concluir_desligamento
```

Todo nó — agente de LLM ou função de código — é um `BaseNode` do grafo de workflow do ADK (`google.adk.workflow`, série 2). `agente_extrator` é um `Agent` comum; todo o resto é `@node` de código puro. O grafo inteiro está em [`esteira/workflow.py`](esteira/workflow.py), montado em [`montar_workflow()`](esteira/workflow.py#L385).

### Arquivo por responsabilidade

| Arquivo | Responsabilidade |
|---|---|
| [`esteira/agente_extrator.py`](esteira/agente_extrator.py) | Único ponto onde o LLM (Gemini) participa: lê o texto do RH e devolve um `PedidoExtraido`. Nunca vê a política nem o diretório. |
| [`esteira/workflow.py`](esteira/workflow.py) | O grafo, a validação contra o diretório, o cálculo de acessos, o fan-out paralelo e a aprovação do gestor. |
| [`esteira/diretorio_mcp.py`](esteira/diretorio_mcp.py) | Cliente do servidor MCP do diretório (`http://localhost:8765/mcp`) — a única forma de consultar time, cargo, nível e colaborador. |
| [`esteira/politica.py`](esteira/politica.py) | Reimplementação de `nimbus.estado.calcular_acessos`, lendo `dados/politica.json` direto (a solução não pode importar `nimbus/`). Único lugar que decide quem recebe o quê. |
| [`esteira/sistemas.py`](esteira/sistemas.py) | Clientes HTTP dos 4 sistemas simulados, cada um com a estratégia de idempotência que aquele sistema permite. |
| [`esteira/armazenamento.py`](esteira/armazenamento.py) | SQLite próprio (`var/esteira.db`) para o estado do pedido e a trilha de auditoria — separado do banco de sessões do ADK. |
| [`esteira/api.py`](esteira/api.py) | FastAPI + `Runner`/`DatabaseSessionService` do ADK: o contrato exato do enunciado. |
| [`esteira/modelos.py`](esteira/modelos.py) | Formas do contrato (`PedidoExtraido`, `PedidoResponse`, etc.), em Pydantic. |
| [`esteira/config.py`](esteira/config.py) | Variáveis de ambiente, lidas do `.env`. |

### Cada pedido é uma sessão do ADK

`pedido_id == session_id`. Isso é o que permite retomar uma pendência sem rastrear `invocation_id` em lugar nenhum: ao mandar uma `FunctionResponse` cujo `id` casa com uma `FunctionCall` já salva na sessão persistida, o `Runner` resolve o `invocation_id` sozinho a partir do histórico. Por isso basta um `DatabaseSessionService` (SQLite, em `var/esteira_sessoes_adk.db`) para a pendência sobreviver a um reinício do processo — nenhum estado em memória é necessário. Ver [`esteira/api.py`](esteira/api.py#L1-L17) e a função `_rodar` ([`esteira/api.py:91`](esteira/api.py#L91)).

Esse banco de sessões do ADK é um arquivo **separado** de `var/esteira.db` (onde `armazenamento.py` guarda o pedido e a trilha): as duas engines (SQLAlchemy/`aiosqlite` de um lado, `sqlite3` síncrono do outro) escrevendo no mesmo arquivo causavam `database is locked` sob o fan-out paralelo — ver `ADK_SESSION_DB_PATH` em [`esteira/config.py`](esteira/config.py).

### Casando o pedido extraído com o diretório

`agente_extrator` devolve `time`/`cargo`/`nivel` como o RH escreveu — e o português flexiona gênero ("engenheir**a** de software **plena**", quando a pessoa admitida é mulher), enquanto o diretório guarda só uma forma (`id` em slug — "engenheiro-de-software" — e um `nome` sempre no masculino). Comparar direto contra o `id` fazia `_resolver_admissao` ([`esteira/workflow.py:94`](esteira/workflow.py#L94)) pausar pedindo de novo um dado que já tinha sido dado, só por causa da flexão; e no caso de `time`, o risco era pior — sem essa normalização, a chave passada pra `politica.calcular_acessos` podia não casar com `por_time` do jeito nenhum, calculando acesso incompleto *sem erro nenhum*.

A correção fica em [`_normalizar_para_comparar`](esteira/workflow.py#L77): casefold, sem acento, hífen tratado como espaço e, pra cada palavra com mais de 3 letras terminada em "o"/"a", a vogal final cai antes de comparar — "engenheira" e "engenheiro" ficam iguais. `cargo` e `nivel` casam contra essa forma normalizada do `id` *e* do `nome` do diretório; `time`, `cargo` e `nivel` são então canonizados pro `id` exato antes de seguir pro resto do fluxo. Achado rodando o cenário com Gemini de verdade (não apareceria com um dublê que já devolve valores canônicos) — ver [`scripts/verificacoes/roteiro_avaliador.py`](scripts/verificacoes/roteiro_avaliador.py), Passos 2 e 5 (Carla Mendes e Beatriz Nunes, ambas com cargo/nível no feminino).

### Por que um nó dinâmico para `aprovacao_gestor`

`aprovacao_gestor` só dispara o provisionamento dos acessos sensíveis (via `ctx.run_node(aplicar_acesso_sensivel, itens)`, [`esteira/workflow.py:376`](esteira/workflow.py#L376)) de dentro do próprio corpo do nó, em vez de uma aresta estática condicional saindo dele. A alternativa — uma terceira aresta de `aprovacao_gestor` para `concluir_admissao` que só dispara em caso de aprovação — deixaria o `JoinNode` esperando por um predecessor estático que às vezes nunca roda (numa recusa). Em vez de depender de um comportamento não documentado do `JoinNode` nesse caso, `concluir_admissao` tem sempre exatamente dois predecessores estáticos (`aplicar_acesso_nao_sensiveis` e `aprovacao_gestor`), que disparam sempre uma vez por admissão.

### Limitações do ADK encontradas (e como foram contornadas)

- **O parâmetro que recebe a saída do nó anterior precisa se chamar literalmente `node_input`.** O modo padrão de *parameter binding* (`'state'`) procura qualquer outro nome em `ctx.state`, não no valor que chegou pela aresta — um parâmetro chamado `pedido` ou `item`, por exemplo, levanta `WorkflowDataError` em vez de receber o que se esperava. Não documentado; confirmado lendo `_function_node.py::_resolve_parameters` do pacote instalado e validado com workflows de brinquede antes de aplicar em todos os nós.
- **Um nó `parallel_worker=True` exige uma lista como `node_input`.** Por isso existem os nós `preparar_itens_nao_sensiveis`/`preparar_itens_revogacao` ([`esteira/workflow.py:257`](esteira/workflow.py#L257)), que só convertem o dict de `calcular` numa lista de itens antes do fan-out.
- **A saída final do workflow só traz o que os `JoinNode`s agregam** (`{nome_do_predecessor: output}`), não os passos intermediários. Por isso `calcular` guarda o pedido estruturado em `ctx.state["pedido"]` ([`esteira/workflow.py:204`](esteira/workflow.py#L204)) — é dali que `api.py` o lê depois, via `session.state`.
- **Retomar uma pendência fora do `adk web`** não está documentado oficialmente; o formato exato da `FunctionResponse` (`name="adk_request_input"`, `id=interrupt_id`) foi confirmado lendo `google/adk/cli/agent_test_runner.py` do pacote instalado.
- **Nó assíncrono que mistura `yield RequestInput(...)` e um resultado final precisa `yield resultado; return`**, nunca `return resultado` — `return` com valor é erro de sintaxe num gerador assíncrono.
- **`ctx.run_node(filho, entrada)` sem `run_id` explícito reaproveita o resultado da primeira execução em reruns seguintes**, mesmo com `entrada` diferente. Por padrão, `run_id` cai pro literal `'1'` "pra manter os caminhos de nó estáveis entre reruns" (comentário em `_dynamic_node_scheduler.py::run_node_internal` do pacote instalado) — e todo nó `rerun_on_resume=True` reroda do zero a cada retomada (ver "Cada pedido é uma sessão do ADK" acima), então uma segunda chamada ao mesmo nó dinâmico, na mesma retomada, cai no mesmo `node_path` (`pai@1/filho@1`) e o agendador faz *fast-forward* — devolve o resultado já cacheado da primeira tentativa em vez de rodar de novo. Isso quebraria exatamente o passo 4 do roteiro do avaliador (recusar um time, responder com o time certo, e esperar que a reextração rode de novo): numa segunda rejeição-e-correção, `validar_e_perguntar` reaproveitaria a extração da primeira tentativa. Corrigido passando um `run_id` próprio por tentativa ([`esteira/workflow.py:186`](esteira/workflow.py#L186), contador em `ctx.state`) — só não pode ser puramente numérico: `run_id="1"` levanta `ValueError` ("must contain non-numeric characters to prevent collision with auto-generated IDs"). Achado só porque o roteiro completo (passo 4) exercita pela primeira vez a sequência recusa→correção; reproduzível com dublês, não é exclusivo do LLM real.

## Garantias

### Garantia 1 — quem decide acesso é a política

[`esteira/politica.py`](esteira/politica.py) lê `dados/politica.json` direto (sem importar `nimbus/`) e soma `todos` + `por_time[time]` + `por_nivel[nivel]` em [`calcular_acessos`](esteira/politica.py#L32). O nó `calcular` ([`esteira/workflow.py:204`](esteira/workflow.py#L204)) chama essa função — nunca um agente. O LLM só participa antes disso, em `agente_extrator`, e o schema dele (`PedidoExtraido`) não tem campo nenhum de acesso.

Verificado em [`scripts/verificacoes/roteiro_avaliador.py`](scripts/verificacoes/roteiro_avaliador.py) (Passo 2) e por `uv run nimbus-verificar` em todos os passos manuais abaixo.

### Garantia 2 — nada sensível sem o gestor

`aprovacao_gestor` ([`esteira/workflow.py:340`](esteira/workflow.py#L340)) separa os acessos sensíveis via `politica.separar_sensiveis` (chamado em `calcular`) e, se houver algum, pausa com:

```python
yield RequestInput(
    interrupt_id="aprovacao_gestor",
    message=mensagem,
    payload={"gestor": gestor, "acessos_sensiveis": sensiveis},
    response_schema={"type": "object", "properties": {"aprovado": {"type": "boolean"}}},
)
```

Os não sensíveis seguem em paralelo por outro ramo do grafo (`aplicar_acesso_nao_sensiveis`), então a admissão não espera a aprovação para criar o resto. `@node(rerun_on_resume=True)` faz o nó reexecutar do zero a cada retomada, lendo `ctx.resume_inputs["aprovacao_gestor"]` — por isso a pendência sobrevive a um reinício do processo: nada depende de estado em memória, só da sessão persistida (ver "Cada pedido é uma sessão do ADK" acima).

Verificado de ponta a ponta, com Gemini real, derrubando e religando a API no meio, em [`scripts/verificacoes/garantia2_pausa_sobrevive_reinicio.sh`](scripts/verificacoes/garantia2_pausa_sobrevive_reinicio.sh).

### Garantia 3 — cada acesso acontece uma vez só

Cada sistema trata chamada repetida de um jeito (ver docstring de [`esteira/sistemas.py`](esteira/sistemas.py)), e cada função ali usa exatamente a estratégia que aquele sistema permite:

- **e-mail**: confia no `409` da segunda chamada ([`criar_conta_email`](esteira/sistemas.py#L46)).
- **GitHub**: o `PUT` já é idempotente por natureza.
- **chat**: cabeçalho `Idempotency-Key` determinístico por `(sessão, sistema, recurso, e-mail)`, montado nos nós ([`esteira/workflow.py:303`](esteira/workflow.py#L303)).
- **nuvem**: sem chave de idempotência nenhuma — `GET` antes de criar, em toda tentativa, inclusive nas retentativas ([`atribuir_papel_nuvem`](esteira/sistemas.py#L106)).

As retentativas em si são do ADK, não um laço escrito à mão: `RETRY_SISTEMAS = RetryConfig(max_attempts=8, ...)` ([`esteira/workflow.py:64`](esteira/workflow.py#L64)), aplicado aos nós que chamam os sistemas via `@node(parallel_worker=True, retry_config=RETRY_SISTEMAS)`.

Verificado contra o `nimbus-sistemas` de verdade, injetando falha em cada um dos 4 sistemas via `/admin/falhas` (incluindo `grava_e_falha`, o caso em que o efeito já aconteceu mas o cliente vê erro), em [`scripts/verificacoes/garantia3_idempotencia.py`](scripts/verificacoes/garantia3_idempotencia.py) — confirma zero efeito `duplicado` no registro.

### Garantia 4 — os quatro sistemas em paralelo

O nó `aplicar_acesso_nao_sensiveis` é `parallel_worker=True` ([`esteira/workflow.py:303`](esteira/workflow.py#L303)): recebe a lista de itens (de `preparar_itens_nao_sensiveis`) e chama um worker por item, em paralelo de verdade — não é um `for` com `await` sequencial. Confirmado lendo `_parallel_worker.py::_ParallelWorker._run_impl` do pacote instalado e validado com um workflow de brinquede (N itens com `sleep` de 0.5 s terminam em ~0.5 s, não em `N × 0.5 s`).

Verificado nos registros de todos os scripts de verificação: as chamadas aos 4 sistemas aparecem com `inicio`/`fim` sobrepostos em `GET /admin/registro`.

### Garantia 5 — desligamento não deixa sobra

`preparar_itens_revogacao` ([`esteira/workflow.py:263`](esteira/workflow.py#L263)) junta não sensíveis e sensíveis (quem foi desligado não passa por aprovação — já tinha os dois). `revogar_acesso` ([`esteira/workflow.py:319`](esteira/workflow.py#L319)) usa a mesma estratégia de retentativa da Garantia 3; a remoção em si é naturalmente segura de repetir em todos os sistemas (`204`/`404` tratados como sucesso), e [`remover_atribuicoes_nuvem`](esteira/sistemas.py#L120) descobre por `GET` todas as atribuições daquele papel e remove cada uma — não assume que existe só uma.

Verificado com falha transitória simultânea nos 4 sistemas durante a revogação, confirmando estado zerado no fim, em [`scripts/verificacoes/garantia5_desligamento.py`](scripts/verificacoes/garantia5_desligamento.py). O Passo 9 de [`roteiro_avaliador.py`](scripts/verificacoes/roteiro_avaliador.py) confere, além disso, que desligar uma pessoa (Marcos Vieira) não toca nos acessos de outra (Priscila Alencar).

### A trilha de auditoria

Gravada diretamente nos nós do workflow (via `esteira.armazenamento.registrar_trilha`), não reconstruída a partir dos eventos do ADK em `api.py` — a saída de um agente não chega ao plugin como saída de nó, então uma trilha montada só por fora não veria o pedido extraído. Todo ponto relevante grava uma entrada: pergunta ao RH, resposta do RH, pedido estruturado, pergunta de aprovação, decisão do gestor, cada chamada a sistema (criação ou revogação). Fica em `var/esteira.db`, separado do banco de sessões do ADK, e por isso sobrevive a um reinício junto com o resto do estado.

## Como rodar

### Pré-requisitos

- Python 3.12+, [`uv`](https://docs.astral.sh/uv/).
- Uma chave do [Google AI Studio](https://aistudio.google.com/apikey).

### Configuração

```bash
cp .env.example .env
# preencha GOOGLE_API_KEY no .env
uv sync
```

Variáveis do `.env` (ver [`.env.example`](.env.example)): `GOOGLE_API_KEY`, `GEMINI_MODEL` (padrão `gemini-3.6-flash`), `NIMBUS_SISTEMAS_URL`, `NIMBUS_DIRETORIO_MCP_URL`, `ESTEIRA_DB_PATH`.

### Subindo os serviços

Em três terminais, da raiz do repositório:

```bash
uv run nimbus-sistemas      # sistemas simulados em http://localhost:8100
uv run nimbus-diretorio     # diretório da empresa em http://localhost:8765/mcp
uv run esteira-api          # a esteira em http://localhost:8000
```

### Usando a API

```bash
curl -X POST http://localhost:8000/pedidos \
  -H "Content-Type: application/json" \
  -d '{"texto": "Admissão da Carla Mendes, engenheira de software plena no time de Risco."}'
```

O contrato completo (`POST /pedidos`, `POST /pedidos/{id}/respostas`, `GET /pedidos/{id}`, `GET /pedidos/{id}/trilha`) é o do enunciado original — sem alteração.

### Scripts de verificação

Em [`scripts/verificacoes/`](scripts/verificacoes/), fora de `testes/` (que não pode ser alterado):

| Script | O que verifica | Precisa de |
|---|---|---|
| [`fluxo_completo_com_dubles.py`](scripts/verificacoes/fluxo_completo_com_dubles.py) | O encadeamento do workflow (pausa/retomada, roteamento, fan-out, `JoinNode`, nó dinâmico de aprovação) rápido e sem rede. | Nada — substitui o agente extrator e os 4 sistemas por dublês. |
| [`roteiro_avaliador.py`](scripts/verificacoes/roteiro_avaliador.py) | Os passos 1-11 do "Fluxo do avaliador" do enunciado, literalmente, em sequência, contra a API, o diretório e os sistemas reais — LLM real incluído: admissão completa, dado faltante, time inexistente, aprovação sensível (aceita e recusada), pendência sobrevivendo a um reinício real do processo, falha transitória em dois sistemas, dois desligamentos, e a trilha de auditoria. É o script mais abrangente do repositório — cobre (e excede) os cenários que `fluxo_completo_sem_dubles.py` cobria numa versão anterior, por isso ele foi retirado. | `nimbus-sistemas`, `nimbus-diretorio`, `.env` com chave, `uv`. |
| [`garantia2_pausa_sobrevive_reinicio.sh`](scripts/verificacoes/garantia2_pausa_sobrevive_reinicio.sh) | Garantia 2 de ponta a ponta: abre pedido, deriva a API (SIGINT), religa, retoma a pendência, confere o `409` na segunda resposta. | `nimbus-sistemas`, `nimbus-diretorio`, `.env` com chave. |
| [`garantia3_idempotencia.py`](scripts/verificacoes/garantia3_idempotencia.py) | Garantia 3 contra o `nimbus-sistemas` real, com falha injetada nos 4 sistemas. | `nimbus-sistemas`. |
| [`garantia5_desligamento.py`](scripts/verificacoes/garantia5_desligamento.py) | Garantia 5 contra o `nimbus-sistemas` real, revogando sob falha transitória simultânea nos 4 sistemas. | `nimbus-sistemas`. |

Rodam com `uv run python scripts/verificacoes/<nome>.py` (ou `bash` para o `.sh`), da raiz do repositório.
