#!/usr/bin/env bash
set -euo pipefail

# Restore script for HMS PostgreSQL custom dumps into a target database
if [[ $# -lt 2 ]]; then
    echo "Usage: $0 <backup_file (.dump.gz or .dump.gpg)> <target_db_name>"
    exit 1
fi

BACKUP_FILE="$1"
TARGET_DB="$2"
DB_SERVICE="${DB_SERVICE:-db}"
DB_USER="${DB_USER:-hms}"

TMP_DUMP="$(mktemp)"
trap 'rm -f "${TMP_DUMP}"' EXIT

if [[ "${BACKUP_FILE}" == *.gpg ]]; then
    gpg --batch --yes --decrypt "${BACKUP_FILE}" > "${TMP_DUMP}"
elif [[ "${BACKUP_FILE}" == *.gz ]]; then
    gunzip -c "${BACKUP_FILE}" > "${TMP_DUMP}"
else
    cp "${BACKUP_FILE}" "${TMP_DUMP}"
fi

echo "Ensuring target database ${TARGET_DB} exists..."
docker compose exec -T "${DB_SERVICE}" psql -U "${DB_USER}" -d postgres -c "CREATE DATABASE \"${TARGET_DB}\";" || true
docker compose exec -T "${DB_SERVICE}" psql -U "${DB_USER}" -d "${TARGET_DB}" -c "CREATE EXTENSION IF NOT EXISTS btree_gist;"

echo "Restoring dump into ${TARGET_DB}..."
docker compose exec -T "${DB_SERVICE}" pg_restore -U "${DB_USER}" -d "${TARGET_DB}" --clean --if-exists --no-owner < "${TMP_DUMP}"
echo "Restore complete into ${TARGET_DB}."
