#!/usr/bin/env bash
# Applique les migrations avec le rôle propriétaire puis définit le mot de passe d'app_user.
set -euo pipefail

ADMIN_DATABASE_URL="${ADMIN_DATABASE_URL:-postgresql://postgres:postgres@localhost:5432/compliance}"
APP_DB_PASSWORD="${APP_DB_PASSWORD:-app_user_dev_password}"

for migration in "$(dirname "$0")"/../db/migrations/*.sql; do
  echo "→ ${migration}"
  psql "${ADMIN_DATABASE_URL}" -v ON_ERROR_STOP=1 -f "${migration}"
done

psql "${ADMIN_DATABASE_URL}" -v ON_ERROR_STOP=1 \
  -c "ALTER ROLE app_user PASSWORD '${APP_DB_PASSWORD}'"
echo "Migrations appliquées."
