#!/usr/bin/env bash
# Entrypoint Hugging Face Spaces (UID 1000 non-root) :
# 1. Initialise PostgreSQL dans /home/user/pgdata (socket dans /tmp)
# 2. Applique 001_init_rls.sql + crée le mot de passe d'app_user
# 3. Restaure db/dumps/corpus.dump automatiquement s'il est présent
# 4. Démarre FastAPI + UI sur 0.0.0.0:7860 avec DEMO_MODE=true
set -euo pipefail

PGDATA="${PGDATA:-/home/user/pgdata}"
PGBIN="$(dirname "$(find /usr/lib/postgresql -name initdb | head -n1)")"
DUMP="/app/db/dumps/corpus.dump"
APP_DB_PASSWORD="${APP_DB_PASSWORD:-app_user_space_password}"

if [ ! -s "${PGDATA}/PG_VERSION" ]; then
  echo "[space] Initialisation PostgreSQL dans ${PGDATA}"
  "${PGBIN}/initdb" -D "${PGDATA}" --auth=trust --username=postgres --encoding=UTF8 >/dev/null
fi

echo "[space] Démarrage PostgreSQL local (127.0.0.1:5432, socket /tmp)"
"${PGBIN}/pg_ctl" -D "${PGDATA}" \
  -o "-c listen_addresses=127.0.0.1 -p 5432 -c unix_socket_directories=/tmp" \
  -w start

if ! psql -h /tmp -U postgres -lqt | cut -d '|' -f 1 | grep -qw compliance; then
  echo "[space] Création de la base compliance et application de la RLS"
  createdb -h /tmp -U postgres compliance
  psql -h /tmp -U postgres -d compliance -v ON_ERROR_STOP=1 -f /app/db/migrations/001_init_rls.sql
  psql -h /tmp -U postgres -d compliance -v ON_ERROR_STOP=1 \
    -c "ALTER ROLE app_user PASSWORD '${APP_DB_PASSWORD}'"
  if [ -s "${DUMP}" ]; then
    echo "[space] Restauration du corpus pré-ingéré (${DUMP})"
    pg_restore -h /tmp -U postgres -d compliance --data-only --disable-triggers "${DUMP}"
    psql -h /tmp -U postgres -d compliance -c \
      "SELECT access_level, count(DISTINCT document_id) AS docs, count(*) AS chunks FROM chunks GROUP BY access_level ORDER BY access_level;"
  else
    echo "[space] Avertissement : ${DUMP} absent, base vide."
  fi
fi

export DATABASE_URL="postgresql://app_user:${APP_DB_PASSWORD}@127.0.0.1:5432/compliance"
export DEMO_MODE="${DEMO_MODE:-true}"
export JWT_SECRET="${JWT_SECRET:-$(python3 -c 'import secrets; print(secrets.token_hex(32))')}"

echo "[space] Démarrage FastAPI + UI sur 0.0.0.0:${PORT:-7860} (DEMO_MODE=${DEMO_MODE})"
exec python3 -m uvicorn compliance_rag.api.main:app --host 0.0.0.0 --port "${PORT:-7860}"
