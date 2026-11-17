#!/usr/bin/env bash
# Existing installation: Docker backend + host Nginx static frontend.
set -Eeuo pipefail
umask 077
cd "$(dirname "$0")/.."
ROOT="$PWD"
WEBROOT=/www/wwwroot/aigc-agent
STAMP="$(date -u +%Y%m%dT%H%M%SZ)-$$"
BACKUP="/opt/aigc-backups/$STAMP"
NEW_IMAGE="aigc-agent-backend:release-$STAMP"
OLD_CONTAINER="aigc-backend-old-$STAMP"
STOPPED=0
MIGRATING=0
exec 9>.deploy.lock
flock -n 9 || { echo 'Another release is running.' >&2; exit 1; }
test -f .env
test -f docker-compose.production.yml
test -f frontend/dist/index.html
test -d "$WEBROOT"
docker inspect aigc-backend >/dev/null
docker-compose -p aigc-agent -f docker-compose.production.yml config --quiet
docker exec aigc-backend python -c 'from backend.config import Settings; s=Settings.from_env(); assert not s.database_url, "Expected SQLite"; assert str(s.database_path)=="/app/backend/data/tasks.db"; assert str(s.data_dir)=="/app/backend/media"'
recover() {
  code=$?
  if (( code != 0 )); then
    if (( STOPPED == 1 && MIGRATING == 0 )); then docker start aigc-backend >/dev/null || true; fi
    echo "Release failed. Backup: $BACKUP. No database restore attempted." >&2
  fi
}
trap recover EXIT
echo 'Building backend image; current service stays online...'
BASE_IMAGE="$(docker inspect -f '{{.Image}}' aigc-backend)"
LOCAL_REQUIREMENTS="$(sed '/^[[:space:]]*$/d;s/\r$//' backend/requirements.txt | sha256sum | cut -d ' ' -f 1)"
REMOTE_REQUIREMENTS="$(docker exec aigc-backend cat /app/backend/requirements.txt | sed '/^[[:space:]]*$/d;s/\r$//' | sha256sum | cut -d ' ' -f 1)"
if [[ "$LOCAL_REQUIREMENTS" == "$REMOTE_REQUIREMENTS" ]]; then
  echo 'Requirements unchanged; reusing installed production dependencies.'
  docker exec aigc-backend python -m pip check
  printf 'FROM %s\nWORKDIR /app\nCOPY backend backend\nRUN mkdir -p /app/backend/data /app/backend/media\n' "$BASE_IMAGE" |
    timeout 1200 docker build -f - -t "$NEW_IMAGE" .
else
  # Reuse the running environment when OSS is the only added requirement.
  OSS_BASE_REQUIREMENTS="$(sed '/^[[:space:]]*$/d;/^oss2[><=]/d;s/\r$//' backend/requirements.txt | sha256sum | cut -d ' ' -f 1)"
  if [[ "$OSS_BASE_REQUIREMENTS" == "$REMOTE_REQUIREMENTS" ]]; then
    echo 'Adding OSS SDK to existing runtime.'
    printf 'FROM %s\nWORKDIR /app\nRUN python -m pip install --timeout 120 "oss2>=2.19,<3"\nCOPY backend backend\nRUN python -m pip check\n' "$BASE_IMAGE" |
      timeout 1200 docker build -f - -t "$NEW_IMAGE" .
  else
    echo 'Requirements changed; installing dependencies (maximum 30 minutes).'
    timeout 1800 docker build -f backend/Dockerfile -t "$NEW_IMAGE" .
  fi
fi
mkdir -p "$BACKUP"
cp .env docker-compose.production.yml "$BACKUP/"
docker inspect -f '{{.Image}}' aigc-backend > "$BACKUP/backend-image.txt"
tar -czf "$BACKUP/frontend.tar.gz" -C "$WEBROOT" .
echo 'Stopping backend and checking that no tasks are active...'
STOPPED=1
docker stop --time 60 aigc-backend >/dev/null
OLD_IMAGE="$(cat "$BACKUP/backend-image.txt")"
# Read-only inspection using the original runtime, no migrations.
docker run --rm -i --volumes-from aigc-backend:ro --entrypoint python "$OLD_IMAGE" - <<'PY'
import sqlite3
with sqlite3.connect('file:/app/backend/data/tasks.db?mode=ro', uri=True) as db:
    if db.execute("SELECT COUNT(*) FROM tasks WHERE status IN ('queued','running','cancelling')").fetchone()[0]:
        raise SystemExit('Active tasks remain. Old backend will restart. Wait for completion and retry.')
PY
mkdir -p "$BACKUP/data" "$BACKUP/media"
docker cp aigc-backend:/app/backend/data/. "$BACKUP/data"
docker cp aigc-backend:/app/backend/media/. "$BACKUP/media"
touch "$BACKUP/.backup-complete"
echo 'Migrating database with the new image...'
MIGRATING=1
docker run --rm --volumes-from aigc-backend --env-file .env -e DATABASE_URL= -e DATABASE_PATH=/app/backend/data/tasks.db -e DATA_DIR=/app/backend/media "$NEW_IMAGE" python -m backend.manage migrate
docker rename aigc-backend "$OLD_CONTAINER"
docker tag "$NEW_IMAGE" aigc-agent-backend:release
docker run -d --name aigc-backend --restart unless-stopped --env-file .env \
  -e DATA_DIR=/app/backend/media -e DATABASE_PATH=/app/backend/data/tasks.db \
  -e FRONTEND_ORIGINS=http://120.27.233.98 \
  -p 127.0.0.1:8000:8000 \
  -v aigc-agent_backend-media:/app/backend/media \
  -v aigc-agent_backend-data:/app/backend/data \
  "$NEW_IMAGE" uvicorn backend.main:app --host 0.0.0.0 --port 8000
healthy=0
for ((i=0; i<45; i++)); do
  if curl --fail --silent --max-time 3 http://127.0.0.1:8000/api/health >/dev/null; then healthy=1; break; fi
  sleep 2
done
(( healthy == 1 )) || { docker logs --tail 60 aigc-backend; exit 1; }
# Keep old hashed assets for open browser tabs; replace index only after assets.
find frontend/dist -mindepth 1 -maxdepth 1 ! -name index.html -exec cp -a {} "$WEBROOT/" \;
cp frontend/dist/index.html "$WEBROOT/.index-$STAMP.html"
chmod 644 "$WEBROOT/.index-$STAMP.html"
mv "$WEBROOT/.index-$STAMP.html" "$WEBROOT/index.html"
curl --fail --silent --max-time 10 -H 'Host: 120.27.233.98' http://127.0.0.1/api/health >/dev/null
curl --fail --silent --max-time 10 -H 'Host: 120.27.233.98' http://127.0.0.1/ >/dev/null
echo "Release succeeded. Backup: $BACKUP; previous container: $OLD_CONTAINER"
# Only clean after the release and both health checks have succeeded.
python3 scripts/production-retention.py --apply || echo 'Warning: backup cleanup failed; service is healthy.' >&2
# Keep three previous release containers/images. Never prune data volumes.
mapfile -t previous < <(docker ps -a --format '{{.Names}}' | grep -E '^aigc-backend-old-[0-9]{8}T[0-9]{6}Z-[0-9]+$' | sort -r)
for old in "${previous[@]:3}"; do
  if [[ "$(docker inspect -f '{{.State.Running}}' "$old")" == false ]]; then
    docker rm "$old" >/dev/null || continue
  fi
done
mapfile -t releases < <(docker image ls aigc-agent-backend --format '{{.Repository}}:{{.Tag}}' | grep -E ':release-[0-9]{8}T[0-9]{6}Z-[0-9]+$' | sort -r)
for image in "${releases[@]:3}"; do
  if [[ -z "$(docker ps -aq --filter "ancestor=$image")" ]]; then
    docker image rm "$image" >/dev/null 2>&1 || true
  fi
done
