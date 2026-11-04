#!/usr/bin/env bash
# Run on the Linux production server from any directory.
set -Eeuo pipefail
umask 077
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
MODE="${1:-sqlite}"
PROJECT="${COMPOSE_PROJECT_NAME:-$(basename "$ROOT")}"
BACKUPS="${DEPLOY_BACKUP_DIR:-$ROOT/backend/backups/production}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)-$$"
COMPOSE=(docker compose --project-name "$PROJECT" --env-file "$ROOT/.env" -f "$ROOT/docker-compose.yml")
case "$MODE" in
  sqlite) ;;
  postgres) COMPOSE+=(-f "$ROOT/docker-compose.postgres.yml") ;;
  *) echo 'Usage: bash scripts/deploy-prod.sh [sqlite|postgres]' >&2; exit 2 ;;
esac
command -v docker >/dev/null
command -v flock >/dev/null
test -f .env || { echo 'Create the production .env first.' >&2; exit 1; }
mkdir -p "$BACKUPS"
exec 9>"$ROOT/.deploy.lock"
flock -n 9 || { echo 'Another deployment is running.' >&2; exit 1; }
docker compose version >/dev/null
"${COMPOSE[@]}" config --quiet
BACKEND="$("${COMPOSE[@]}" ps -a -q backend)"
FRONTEND="$("${COMPOSE[@]}" ps -q frontend)"
PAUSED=0
MIGRATING=0
finish() {
  result=$?
  if (( result != 0 )); then
    if (( PAUSED == 1 && MIGRATING == 0 )); then
      [[ -z "$BACKEND" ]] || docker start "$BACKEND" >/dev/null || true
      [[ -z "$FRONTEND" ]] || docker start "$FRONTEND" >/dev/null || true
    fi
    echo "Deployment failed. Backup directory: $BACKUPS/$STAMP" >&2
    echo 'No database restore was attempted. Inspect: docker compose logs --tail=100 backend frontend' >&2
  fi
}
trap finish EXIT

echo '[1/6] Building images while the current service stays online...'
"${COMPOSE[@]}" build backend frontend
# Reject unsupported external databases/paths before stopping anything.
"${COMPOSE[@]}" run --rm --no-deps -T -e DEPLOY_DATABASE_MODE="$MODE" backend python -c '
import os
from urllib.parse import urlsplit
from backend.config import Settings
s = Settings.from_env()
if str(s.data_dir) != "/app/backend/media" or str(s.database_path) != "/app/backend/data/tasks.db":
    raise SystemExit("Unsupported storage paths; adapt the backup procedure first.")
if os.environ["DEPLOY_DATABASE_MODE"] == "sqlite" and s.database_url:
    raise SystemExit("DATABASE_URL is configured; choose the matching database deployment mode.")
if os.environ["DEPLOY_DATABASE_MODE"] == "postgres":
    u = urlsplit(s.database_url or "")
    if u.hostname != "postgres" or u.path != "/aigc":
        raise SystemExit("This script only backs up the bundled postgres/aigc database.")
'
echo '[2/6] Pausing new requests and checking active tasks...'
PAUSED=1
[[ -z "$FRONTEND" ]] || docker stop --time 30 "$FRONTEND" >/dev/null
if [[ -n "$BACKEND" ]] && [[ "$(docker inspect -f '{{.State.Running}}' "$BACKEND")" == true ]]; then
  # Read directly: do not initialize TaskStore (which would migrate the live DB).
  docker exec -i "$BACKEND" python - <<'PY'
import os, sqlite3
from pathlib import Path
from backend.config import Settings
s = Settings.from_env()
if s.database_url:
    import psycopg
    db = psycopg.connect(s.database_url)
else:
    db = sqlite3.connect(Path(s.database_path).as_uri() + '?mode=ro', uri=True)
with db:
    cur = db.cursor()
    cur.execute("SELECT COUNT(*) FROM tasks WHERE status IN ('queued','running','cancelling')")
    if cur.fetchone()[0]:
        raise SystemExit('Active tasks remain. Wait for completion or cancel them, then publish again.')
PY
fi
[[ -z "$BACKEND" ]] || docker stop --time 60 "$BACKEND" >/dev/null

echo '[3/6] Backing up database, media and production settings...'
mkdir -p "$BACKUPS/$STAMP"
cp .env "$BACKUPS/$STAMP/production.env"
cp docker-compose*.yml "$BACKUPS/$STAMP/"
if [[ -n "$BACKEND" ]]; then
  docker inspect -f '{{.Image}}' "$BACKEND" > "$BACKUPS/$STAMP/backend-image.txt"
  mkdir -p "$BACKUPS/$STAMP/data" "$BACKUPS/$STAMP/media"
  docker cp "$BACKEND:/app/backend/data/." "$BACKUPS/$STAMP/data"
  docker cp "$BACKEND:/app/backend/media/." "$BACKUPS/$STAMP/media"
fi
if [[ "$MODE" == postgres ]]; then
  "${COMPOSE[@]}" up -d --wait postgres
  "${COMPOSE[@]}" exec -T postgres pg_dump -U aigc -d aigc -Fc > "$BACKUPS/$STAMP/database.dump"
  test -s "$BACKUPS/$STAMP/database.dump"
fi

echo '[4/6] Migrating database (one backend process)...'
MIGRATING=1
"${COMPOSE[@]}" run --rm --no-deps backend python -m backend.manage migrate
echo '[5/6] Starting services...'
"${COMPOSE[@]}" up -d --no-build backend frontend
echo '[6/6] Checking backend and frontend API proxy...'
healthy=0
for ((i=0; i<45; i++)); do
  if "${COMPOSE[@]}" exec -T backend python -c "import urllib.request; assert urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3).status == 200" >/dev/null 2>&1 &&
     "${COMPOSE[@]}" exec -T frontend wget -q -O /dev/null http://127.0.0.1/api/health; then
    healthy=1
    break
  fi
  sleep 2
done
(( healthy == 1 )) || { "${COMPOSE[@]}" logs --tail=80 backend frontend; exit 1; }
echo "Deployment succeeded. Backup: $BACKUPS/$STAMP"
echo 'First installation only: initialize an administrator with backend.manage init-admin.'
