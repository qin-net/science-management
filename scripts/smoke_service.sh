#!/usr/bin/env bash
# Run one optional self-hosted service on the acceptance host, exercise it through the real
# ResearchOS client, then tear it down. One service at a time: the host has ~3 GB free RAM.
#
#   scripts/smoke_service.sh temporal|graphiti|jupyter|mlflow|presenton
#
# Env: REPO (default: repo root), PYTHON (venv python), MIN_FREE_MB (default 900).
# Exit: 0 pass, 2 not configured, 3 health failed, 4 service/protocol error, 5 missing evidence,
#       6 refused to start (not enough RAM), 7 compose failed.
set -uo pipefail

SERVICE="${1:-}"
REPO="${REPO:-$(cd "$(dirname "$0")/.." && pwd)}"
PYTHON="${PYTHON:-python}"
MIN_FREE_MB="${MIN_FREE_MB:-900}"
COMPOSE=(docker compose)

log() { printf '%s %s\n' "$(date +%H:%M:%S)" "$*"; }
free_mb() { awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo; }
wait_tcp() { # host port timeout_s
  local host=$1 port=$2 deadline=$((SECONDS + ${3:-90}))
  while (( SECONDS < deadline )); do
    if (exec 3<>"/dev/tcp/$host/$port") 2>/dev/null; then exec 3>&-; return 0; fi
    sleep 2
  done
  return 1
}
need_ram() {
  local avail; avail=$(free_mb)
  log "MemAvailable=${avail}MiB (need ${1:-$MIN_FREE_MB}MiB)"
  if (( avail < ${1:-$MIN_FREE_MB} )); then log "refusing to start: not enough RAM"; return 6; fi
}
cleanup() { # compose file profile
  "${COMPOSE[@]}" -f "$1" ${2:+--profile "$2"} down -v --remove-orphans >/dev/null 2>&1 || true
  log "torn down $1"
}
finish() { local rc=$1; log "result=$rc"; exit "$rc"; }

case "$SERVICE" in
  temporal)
    need_ram 700 || finish $?
    "${COMPOSE[@]}" -f "$REPO/docker-compose.temporal.yml" up -d || finish 7
    wait_tcp 127.0.0.1 7233 120 || { cleanup "$REPO/docker-compose.temporal.yml"; finish 3; }
    ( cd "$REPO/backend" && TEST_TEMPORAL_HOST=localhost:7233 "$PYTHON" -m pytest -q -p no:cacheprovider tests/test_temporal_workflows.py )
    rc=$?
    cleanup "$REPO/docker-compose.temporal.yml"
    finish "$rc"
    ;;
  graphiti)
    need_ram 1100 || finish $?
    GRAPHITI_NEO4J_PASSWORD=researchos-graphiti \
      "${COMPOSE[@]}" -f "$REPO/docker-compose.graphiti.yml" up -d || finish 7
    wait_tcp 127.0.0.1 7687 180 || { cleanup "$REPO/docker-compose.graphiti.yml"; finish 3; }
    ( cd "$REPO/backend" && \
      GRAPHITI_NEO4J_URI=bolt://127.0.0.1:7687 GRAPHITI_NEO4J_USER=neo4j \
      GRAPHITI_NEO4J_PASSWORD=researchos-graphiti \
      PYTHONPATH="$REPO/.extras" "$PYTHON" -m pytest -q -p no:cacheprovider \
        tests/test_graphiti_temporal.py::test_graphiti_real_neo4j_episode_roundtrip )
    rc=$?
    cleanup "$REPO/docker-compose.graphiti.yml"
    finish "$rc"
    ;;
  jupyter)
    need_ram 500 || finish $?
    TOKEN="${JUPYTER_SERVER_TOKEN:-}"
    if [[ -z "$TOKEN" ]]; then log "JUPYTER_SERVER_TOKEN is required"; finish 2; fi
    JUPYTER_SERVER_TOKEN="$TOKEN" \
      "${COMPOSE[@]}" -f "$REPO/docker-compose.jupyterhub.yml" --profile jupyterhub up -d jupyter-server || finish 7
    wait_tcp 127.0.0.1 8888 120 || { cleanup "$REPO/docker-compose.jupyterhub.yml" jupyterhub; finish 3; }
    ( cd "$REPO" && "$PYTHON" scripts/oss_smoke.py jupyter --url http://127.0.0.1:8888 --token "$TOKEN" )
    rc=$?
    cleanup "$REPO/docker-compose.jupyterhub.yml" jupyterhub
    finish "$rc"
    ;;
  mlflow)
    need_ram 250 || finish $?
    DB="$(mktemp -u /tmp/researchos-mlflow-XXXX).db"
    ART="$(mktemp -d /tmp/researchos-mlflow-art-XXXX)"
    # A full install provides the server; a skinny install needs flask/gunicorn on
    # MLFLOW_SERVER_PYTHONPATH (see specs/oss-deployment-smoke.md).
    PYTHONPATH="${MLFLOW_SERVER_PYTHONPATH:-}" "$PYTHON" -m mlflow server --host 127.0.0.1 --port 5000 \
      --backend-store-uri "sqlite:///$DB" --default-artifact-root "$ART" \
      >/tmp/mlflow-smoke.log 2>&1 &
    MLFLOW_PID=$!
    wait_tcp 127.0.0.1 5000 90 || { kill "$MLFLOW_PID" 2>/dev/null; finish 3; }
    ( cd "$REPO" && "$PYTHON" scripts/oss_smoke.py mlflow --uri http://127.0.0.1:5000 )
    rc=$?
    kill "$MLFLOW_PID" 2>/dev/null; wait "$MLFLOW_PID" 2>/dev/null
    rm -rf "$DB" "$ART"
    log "torn down mlflow"
    finish "$rc"
    ;;
  presenton)
    need_ram 1300 || finish $?
    KEY="${PRESENTON_API_KEY:-}"
    if [[ -z "$KEY" ]]; then log "PRESENTON_API_KEY is required"; finish 2; fi
    PRESENTON_API_KEY="$KEY" \
      "${COMPOSE[@]}" -f "$REPO/docker-compose.presenton.yml" --profile presenton up -d || finish 7
    wait_tcp 127.0.0.1 5000 240 || { cleanup "$REPO/docker-compose.presenton.yml" presenton; finish 3; }
    ( cd "$REPO" && "$PYTHON" scripts/oss_smoke.py health --url http://127.0.0.1:5000 )
    health_rc=$?
    if (( health_rc == 0 )); then
      ( cd "$REPO" && "$PYTHON" scripts/oss_smoke.py presenton --url http://127.0.0.1:5000 --api-key "$KEY" )
      rc=$?
    else
      rc=$health_rc
    fi
    cleanup "$REPO/docker-compose.presenton.yml" presenton
    finish "$rc"
    ;;
  *)
    echo "usage: $0 temporal|graphiti|jupyter|mlflow|presenton" >&2
    exit 2
    ;;
esac
