#!/usr/bin/env bash
# Проверка собранного исполняемого файла: стартует, отдаёт интерфейс и завершает демо-прогон.
#   deploy/smoke.sh dist/aieval.exe
set -euo pipefail
BIN="$1"; PORT=8791; J='Content-Type: application/json'
"$BIN" --no-browser --port $PORT --data-dir "${RUNNER_TEMP:-/tmp}/aieval-smoke-$$" &
trap 'kill %1 2>/dev/null || true' EXIT
for i in $(seq 1 60); do curl -sf localhost:$PORT/healthz >/dev/null && break; sleep 1; done
curl -sf localhost:$PORT/healthz
test "$(curl -s -o /dev/null -w '%{http_code}' localhost:$PORT/app)" = 200
PY=$(command -v python3 || command -v python)
field() { "$PY" -c "import json,sys;print(json.load(sys.stdin)$1)"; }
curl -sf -c ck -X POST localhost:$PORT/v1/auth/guest >/dev/null
PID=$(curl -sf -b ck -X POST localhost:$PORT/v1/projects -H "$J" -d '{"pack_id":"core"}' | field '["id"]')
TID=$(curl -sf -b ck -X POST localhost:$PORT/v1/projects/$PID/targets -H "$J" -d '{"kind":"demo_graph"}' | field '["id"]')
RID=$(curl -sf -b ck -X POST localhost:$PORT/v1/projects/$PID/runs -H "$J" -d "{\"target_id\":\"$TID\"}" | field '["id"]')
for i in $(seq 1 30); do
  S=$(curl -sf -b ck localhost:$PORT/v1/runs/$RID | "$PY" -c 'import json,sys;r=json.load(sys.stdin);print(r["status"], (r["summary"] or {}).get("graph_score"))')
  echo "$S"; case "$S" in done*) break;; esac; sleep 1
done
test "$S" = "done 100.0"
