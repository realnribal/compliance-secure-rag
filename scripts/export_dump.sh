#!/usr/bin/env bash
# Exporte les données pré-ingérées (documents + chunks) pour le Space Hugging Face.
set -euo pipefail
ADMIN_DATABASE_URL="${ADMIN_DATABASE_URL:-postgresql://postgres:postgres@localhost:5432/compliance}"
OUT="$(dirname "$0")/../db/dumps/corpus.dump"
pg_dump "${ADMIN_DATABASE_URL}" --format=custom --data-only --table=documents --table=chunks -f "${OUT}"
echo "Dump écrit : ${OUT}"
