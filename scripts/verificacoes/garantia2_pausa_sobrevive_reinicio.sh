#!/usr/bin/env bash
# Verifica a Garantia 2 (pendência sensível sobrevive a um reinício da API)
# contra os serviços de verdade e com chamada real ao Gemini — é o passo 7
# do roteiro de verificação do enunciado, de ponta a ponta.
#
# O script sobe a própria esteira-api (guardando o PID pra poder derrubar e
# religar sozinho, sem depender de localizar um processo já rodando por
# fora). nimbus-sistemas e nimbus-diretorio precisam já estar no ar, e o
# .env precisa ter GOOGLE_API_KEY preenchida.
#
# Roda, da raiz do repo:
#
#   uv run nimbus-sistemas &
#   uv run nimbus-diretorio &
#   bash scripts/verificacoes/garantia2_pausa_sobrevive_reinicio.sh

set -euo pipefail
cd "$(dirname "$0")/../.."

BASE="http://localhost:8000"
NIMBUS="http://localhost:8100"
LOG=$(mktemp)

subir_api() {
  uv run esteira-api > "$LOG" 2>&1 &
  API_PID=$!
  for _ in $(seq 1 20); do
    curl -s -o /dev/null "$BASE/pedidos/x" && return 0
    sleep 0.5
  done
  echo "FALHOU: esteira-api não respondeu a tempo. Log:"; cat "$LOG"; exit 1
}

echo "=== resetando o estado da Nimbus ==="
curl -s -X POST "$NIMBUS/admin/reset" >/dev/null

echo "=== subindo a esteira-api ==="
subir_api
echo "esteira-api no ar (PID $API_PID)."

echo
echo "=== abrindo o pedido do Tiago Prado (admissão com acesso sensível) ==="
RESP=$(curl -s -X POST "$BASE/pedidos" -H "Content-Type: application/json" \
  -d '{"texto": "Admissão do Tiago Prado, engenheiro de software sênior no time de Plataforma."}')
echo "$RESP"
PEDIDO_ID=$(echo "$RESP" | python3 -c "import json,sys; print(json.load(sys.stdin)['pedido_id'])")
PENDENCIA_ID=$(echo "$RESP" | python3 -c "import json,sys; print(json.load(sys.stdin)['pendencia']['id'])")
echo "$RESP" | grep -q '"tipo":"aprovacao"' || { echo "FALHOU: esperava pendência do tipo aprovacao"; exit 1; }

echo
echo "=== derrubando a esteira-api (SIGINT, como Ctrl+C) ==="
kill -SIGINT "$API_PID"
wait "$API_PID" 2>/dev/null || true

echo "=== religando a esteira-api (mesmo comando, mesmo banco em var/) ==="
subir_api
echo "esteira-api de volta (PID $API_PID)."

echo
echo "=== confere que a pendência sobreviveu ao reinício ==="
RESP=$(curl -s "$BASE/pedidos/$PEDIDO_ID")
echo "$RESP"
echo "$RESP" | grep -q '"situacao":"aguardando_resposta"' || { echo "FALHOU: pendência não sobreviveu ao reinício"; exit 1; }

echo
echo "=== respondendo a pendência (depois do reinício) ==="
RESP=$(curl -s -X POST "$BASE/pedidos/$PEDIDO_ID/respostas" -H "Content-Type: application/json" \
  -d "{\"pendencia_id\": \"$PENDENCIA_ID\", \"resposta\": {\"aprovado\": true}}")
echo "$RESP"
echo "$RESP" | grep -q '"situacao":"concluido"' || { echo "FALHOU: pedido não concluiu depois da retomada"; exit 1; }

echo
echo "=== reenviando a mesma resposta: espera 409 ==="
STATUS=$(curl -s -o /dev/null -w "%{http_code}" -X POST "$BASE/pedidos/$PEDIDO_ID/respostas" \
  -H "Content-Type: application/json" -d "{\"pendencia_id\": \"$PENDENCIA_ID\", \"resposta\": {\"aprovado\": true}}")
[ "$STATUS" = "409" ] || { echo "FALHOU: esperava 409 na segunda resposta, veio $STATUS"; exit 1; }
echo "409 confirmado."

echo
echo "=== rodando o verificador oficial do Tiago ==="
uv run nimbus-verificar --pessoa tiago.prado@nimbus.dev --time plataforma --cargo engenheiro-de-software --nivel senior

kill "$API_PID" 2>/dev/null || true

echo
echo "GARANTIA 2 OK: pendência sobreviveu ao reinício, concluiu certo, resposta duplicada rejeitada."
