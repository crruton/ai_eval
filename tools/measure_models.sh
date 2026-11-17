#!/usr/bin/env bash
# Замер качества извлечения графа и согласия LLM-судьи с человеком (N-15).
#
#   tools/measure_models.sh                         # без ключа: всё через заглушку tools/mock_llm.py
#   ANTHROPIC_API_KEY=sk-ant-… tools/measure_models.sh anthropic
#   OPENAI_API_KEY=sk-… OPENAI_MODEL=<модель> tools/measure_models.sh openai
#
# Отчёты пишутся в каталог OUT (по умолчанию measurements/<дата>): JSON каждого замера и сводка summary.md.
# С заглушкой цифры качества ничего не говорят о модели — проверяется только, что тракт работает.
set -euo pipefail
cd "$(dirname "$0")/.."
PROVIDER="${1:-anthropic}"
OUT="${OUT:-measurements/$(date +%Y-%m-%d-%H%M)}"
PACKS="${PACKS:-}"            # пусто — все пакеты; например PACKS=core,legal
mkdir -p "$OUT"
PY="${PYTHON:-python3}"
[ -x .venv/bin/python ] && PY=.venv/bin/python

case "$PROVIDER" in
  anthropic) KEY="${ANTHROPIC_API_KEY:-}"; MODEL="${ANTHROPIC_MODEL:-}"; BASE="" ;;
  openai)    KEY="${OPENAI_API_KEY:-}";    MODEL="${OPENAI_MODEL:-}";    BASE="" ;;
  *) echo "провайдер: anthropic или openai" >&2; exit 2 ;;
esac

STUB=""
if [ -z "$KEY" ]; then
  PORT="${STUB_PORT:-8790}"
  "$PY" tools/mock_llm.py --port "$PORT" >/dev/null 2>&1 &
  STUB=$!
  trap 'kill $STUB 2>/dev/null || true' EXIT
  sleep 1
  KEY=stub; MODEL="${MODEL:-stub}"
  BASE="http://127.0.0.1:$PORT"; [ "$PROVIDER" = openai ] && BASE="$BASE/v1"
  echo "Ключа нет — замер идёт через заглушку ($BASE). Цифры качества не значимы."
fi
[ "$PROVIDER" = openai ] && [ -z "$MODEL" ] && { echo "задайте OPENAI_MODEL" >&2; exit 2; }

ARGS=(--provider "$PROVIDER" --api-key "$KEY")
[ -n "$MODEL" ] && ARGS+=(--model "$MODEL")
[ -n "$BASE" ] && ARGS+=(--base-url "$BASE")

echo "== извлечение графа"
"$PY" tools/eval_extraction.py "${ARGS[@]}" ${PACKS:+--packs "$PACKS"} --json > "$OUT/extraction.json"
"$PY" tools/eval_extraction.py "${ARGS[@]}" ${PACKS:+--packs "$PACKS"} | tee "$OUT/extraction.txt"
echo "== согласие судьи с человеком"
"$PY" tools/eval_judge.py "${ARGS[@]}" --json > "$OUT/judge.json"
"$PY" tools/eval_judge.py "${ARGS[@]}" | tee "$OUT/judge.txt"

{
  echo "# Замер моделей — $(date '+%Y-%m-%d %H:%M')"
  echo
  echo "Провайдер: $PROVIDER; модель: ${MODEL:-по умолчанию}; ${STUB:+**заглушка — цифры не значимы**}"
  echo
  echo '## Извлечение графа'; echo; echo '```'; cat "$OUT/extraction.txt"; echo '```'
  echo; echo '## Судья'; echo; echo '```'; tail -3 "$OUT/judge.txt"; echo '```'
} > "$OUT/summary.md"
echo "Отчёт: $OUT/summary.md"
