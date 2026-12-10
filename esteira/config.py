"""Configuração da esteira, lida do ambiente (``.env`` fora do Git)."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parent.parent

load_dotenv(RAIZ / ".env")

GOOGLE_API_KEY = os.environ.get("GOOGLE_API_KEY", "")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.6-flash")

NIMBUS_SISTEMAS_URL = os.environ.get("NIMBUS_SISTEMAS_URL", "http://localhost:8100")
NIMBUS_DIRETORIO_MCP_URL = os.environ.get("NIMBUS_DIRETORIO_MCP_URL", "http://localhost:8765/mcp")

ESTEIRA_DB_PATH = RAIZ / os.environ.get("ESTEIRA_DB_PATH", "var/esteira.db")
# Arquivo próprio para as sessões do ADK (DatabaseSessionService, via aiosqlite):
# tem que ser um arquivo SQLite diferente do de ``armazenamento.py`` (sqlite3 síncrono),
# senão as duas engines escrevendo no mesmo arquivo entram em "database is locked".
ADK_SESSION_DB_PATH = ESTEIRA_DB_PATH.with_name(ESTEIRA_DB_PATH.stem + "_sessoes_adk" + ESTEIRA_DB_PATH.suffix)
