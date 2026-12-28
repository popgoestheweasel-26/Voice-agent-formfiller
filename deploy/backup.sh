#!/usr/bin/env bash
# Nightly backup of saved activities, uploaded files and meeting notes. Keeps 14 days.
# Meeting audio (large) is mirrored once instead of being copied every night.
# Install: sudo cp deploy/backup.sh /usr/local/bin/activity-backup && sudo chmod +x /usr/local/bin/activity-backup
#          echo "30 2 * * * root /usr/local/bin/activity-backup" | sudo tee /etc/cron.d/activity-backup
set -euo pipefail
DATA=/var/lib/activity-assistant
DEST=/var/backups/activity-assistant
STAMP=$(date +%F)
mkdir -p "$DEST"
sqlite3 "$DATA/activity.db" ".backup '$DEST/activity-$STAMP.db'"
tar -czf "$DEST/uploads-$STAMP.tar.gz" -C "$DATA" uploads
if [ -f "$DATA/meetings.db" ]; then
  sqlite3 "$DATA/meetings.db" ".backup '$DEST/meetings-$STAMP.db'"
fi
if [ -d "$DATA/meetings" ]; then
  mkdir -p "$DEST/meeting-audio"
  cp -a --update "$DATA/meetings/." "$DEST/meeting-audio/"
fi
find "$DEST" -maxdepth 1 -type f -mtime +14 -delete
