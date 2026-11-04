#!/usr/bin/env bash
# Daily SQLite/media backup, with bounded retention after a successful copy.
set -Eeuo pipefail
umask 077
cd /opt/aigc-agent
exec 9>.deploy.lock
flock -w 600 9 || { echo 'Deployment/backup still running; skipped daily backup.' >&2; exit 1; }
out="/opt/aigc-backups/$(date -u +%Y%m%d-%H%M%S)"
mkdir -p "$out"
docker exec aigc-backend python -c "import sqlite3; s=sqlite3.connect('/app/backend/data/tasks.db'); t=sqlite3.connect('/app/backend/data/backup.sqlite'); s.backup(t); t.close(); s.close()"
docker cp aigc-backend:/app/backend/media "$out/media"
# Write the database last so incomplete copies are excluded from retention.
docker cp aigc-backend:/app/backend/data/backup.sqlite "$out/tasks.db"
chmod -R go-rwx "$out"
python3 scripts/production-retention.py --apply
