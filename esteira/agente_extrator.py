"""Agente que lê o pedido do RH em texto livre e devolve um `PedidoExtraido`.

Só extrai: a conferência contra o diretório é feita por código (via MCP, em
`esteira.diretorio_mcp`) e a lista de acessos é decidida por código (em
`esteira.politica`). Este agente nunca vê a política nem o diretório.
"""

from __future__ import annotations

from google.adk import Agent

from .config import GEMINI_MODEL
from .modelos import PedidoExtraido

INSTRUCAO = """\
Você lê pedidos de admissão ou desligamento escritos em português por alguém
do RH da Nimbus e devolve um pedido estruturado.

- tipo: "admissao" ou "desligamento".
- pessoa: o nome completo da pessoa, como escrito no pedido.
- Na admissão, se o texto mencionar, preencha também time, cargo e nível
  (junior, pleno ou senior). Devolva exatamente o que foi dito, em letras
  minúsculas e sem acento quando possível; nunca invente nem suponha um
  valor que não apareça no texto — deixe o campo vazio nesse caso.
- No desligamento, os campos time, cargo e nível ficam vazios.
- Se a mensagem for a resposta a uma pergunta sobre um único campo que
  faltava (por exemplo "é do time de Dados"), devolva só esse campo
  preenchido; os demais campos, se você já os recebeu em contexto anterior,
  continuam como estavam.
"""

agente_extrator = Agent(
    name="extrator_de_pedido",
    model=GEMINI_MODEL,
    instruction=INSTRUCAO,
    output_schema=PedidoExtraido,
)
