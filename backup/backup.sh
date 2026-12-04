#!/bin/sh
set -eu
INTERVAL="${BACKUP_INTERVAL_SECONDS:-300}"
KEEP="${BACKUP_KEEP:-12}"
mkdir -p /backups
while true; do
    f="/backups/ticketrush_$(date +%Y%m%d_%H%M%S).dump"
    if PGPASSWORD="$POSTGRES_PASSWORD" pg_dump -h db -U "$POSTGRES_USER" -Fc -f "$f.tmp" "$POSTGRES_DB"; then
        mv "$f.tmp" "$f"
        echo "backup ok: $f"
    else
        rm -f "$f.tmp"
        echo "backup FALHOU" >&2
    fi
    ls -1t /backups/*.dump 2>/dev/null | tail -n +$((KEEP+1)) | xargs -r rm -f
    sleep "$INTERVAL"
done