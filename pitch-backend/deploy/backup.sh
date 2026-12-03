#!/bin/sh
# Daily MongoDB backup (runs in the `backup` service of docker-compose.prod.yml).
# Writes /backups/pitch-YYYYmmdd-HHMMSS.archive.gz (= ./backups on the host) and
# deletes archives older than BACKUP_KEEP_DAYS. Copy ./backups off the server
# (see DEPLOY.md) - a backup on the same disk doesn't survive losing the server.
set -eu
: "${MONGO_URI:?MONGO_URI is required}"
KEEP="${BACKUP_KEEP_DAYS:-14}"
HOUR="${BACKUP_HOUR_UTC:-22}"   # 22:00 UTC = 03:00 Pakistan time

backup() {
  file="/backups/pitch-$(date -u +%Y%m%d-%H%M%S).archive.gz"
  if mongodump --uri="$MONGO_URI" --archive="$file.partial" --gzip --quiet; then
    mv "$file.partial" "$file"
    echo "$(date -u +%FT%TZ) backup ok: $file ($(du -h "$file" | cut -f1))"
  else
    rm -f "$file.partial"
    echo "$(date -u +%FT%TZ) BACKUP FAILED" >&2
  fi
  find /backups -name 'pitch-*.archive.gz' -mtime +"$KEEP" -delete
}

if [ "${1:-}" = "--now" ]; then
  backup
  exit 0
fi

while true; do
  now=$(date -u +%s)
  next=$(date -u -d "$(date -u +%F) ${HOUR}:00:00" +%s)
  [ "$next" -le "$now" ] && next=$((next + 86400))
  sleep $((next - now))
  backup
done
