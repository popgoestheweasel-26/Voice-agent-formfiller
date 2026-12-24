#!/usr/bin/env bash
# Nightly backup of saved activities and uploaded files. Keeps 14 days.
# Install: sudo cp deploy/backup.sh /usr/local/bin/activity-backup && sudo chmod +x /usr/local/bin/activity-backup
#          echo "30 2 * * * root /usr/local/bin/activity-backup" | sudo tee /etc/cron.d/activity-backup
set -euo pipefail
DATA=/var/lib/activity-assistant
DEST=/var/backups/activity-assistant
STAMP=$(date +%F)
mkdir -p "$DEST"
sqlite3 "$DATA/activity.db" ".backup '$DEST/activity-$STAMP.db'"
tar -czf "$DEST/uploads-$STAMP.tar.gz" -C "$DATA" uploads
find "$DEST" -type f -mtime +14 -delete
