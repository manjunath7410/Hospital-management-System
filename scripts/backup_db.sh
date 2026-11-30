#!/usr/bin/env bash
set -euo pipefail

# Encrypted PostgreSQL backup script for HMS (Docker or local pg_dump)
BACKUP_DIR="${BACKUP_DIR:-./backups}"
TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
DB_SERVICE="${DB_SERVICE:-db}"
DB_USER="${DB_USER:-hms}"
DB_NAME="${DB_NAME:-hms}"

mkdir -p "${BACKUP_DIR}"
RAW_DUMP="${BACKUP_DIR}/${DB_NAME}_${TIMESTAMP}.dump"

echo "Creating PostgreSQL custom-format dump: ${RAW_DUMP}"
docker compose exec -T "${DB_SERVICE}" pg_dump -U "${DB_USER}" -d "${DB_NAME}" --format=custom --no-owner > "${RAW_DUMP}"

if command -v gpg >/dev/null 2>&1 && [[ -n "${BACKUP_GPG_RECIPIENT:-}" ]]; then
    gpg --batch --yes --encrypt --recipient "${BACKUP_GPG_RECIPIENT}" --output "${RAW_DUMP}.gpg" "${RAW_DUMP}"
    shred -u "${RAW_DUMP}" 2>/dev/null || rm -f "${RAW_DUMP}"
    echo "Encrypted backup written: ${RAW_DUMP}.gpg"
else
    gzip -f "${RAW_DUMP}"
    echo "Compressed backup written: ${RAW_DUMP}.gz (set BACKUP_GPG_RECIPIENT to encrypt)"
fi
