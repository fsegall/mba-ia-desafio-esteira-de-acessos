"""Modelos compartilhados: o que o agente extrai e o que a API devolve.

As formas aqui seguem o contrato do enunciado ao pé da letra — é por esse
contrato que a correção é feita.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel


class PedidoExtraido(BaseModel):
    """Saída do agente de extração. Nenhum campo aqui decide acesso."""

    tipo: Literal["admissao", "desligamento"]
    pessoa: str
    time: str | None = None
    cargo: str | None = None
    nivel: str | None = None


class Pendencia(BaseModel):
    id: str
    tipo: Literal["dado_faltante", "aprovacao"]
    mensagem: str
    gestor: str | None = None
    acessos_sensiveis: dict[str, Any] | None = None


class Acessos(BaseModel):
    criados: list[dict[str, Any]] = []
    revogados: list[dict[str, Any]] = []


class PedidoResponse(BaseModel):
    pedido_id: str
    situacao: Literal["aguardando_resposta", "concluido", "falhou"]
    pendencia: Pendencia | None = None
    pedido: dict[str, Any] | None = None
    acessos: Acessos = Acessos()


class RespostaPendencia(BaseModel):
    pendencia_id: str
    resposta: dict[str, Any]
