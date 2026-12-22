#!/bin/sh
# Создаёт проверяемый архив отдельной базы PostgreSQL.
set -eu
cd "$(dirname "$0")/.."
umask 077
mkdir -p backups
tmp=$(mktemp backups/.pg-XXXXXXXX)
trap 'rm -f "$tmp"' EXIT

# Определяем compose-стек: приоритет у боевого проекта (по умолчанию stroyevaya-next),
# если он запущен; иначе используется локальный compose.yml для разработки.
prod_project="${COMPOSE_PROJECT_NAME:-stroyevaya-next}"
pg_user="${POSTGRES_USER:-stroyevaya}"
pg_db="${POSTGRES_DB:-stroyevaya}"

if [ -f compose.prod.yml ] && [ -n "$(docker compose -p "$prod_project" -f compose.yml -f compose.prod.yml ps -q db 2>/dev/null || true)" ]; then
  compose_exec() {
    docker compose -p "$prod_project" -f compose.yml -f compose.prod.yml exec -T db "$@"
  }
else
  compose_exec() {
    docker compose -f compose.yml exec -T db "$@"
  }
fi

compose_exec pg_dump -U "$pg_user" -Fc "$pg_db" > "$tmp"
compose_exec pg_restore -l < "$tmp" > /dev/null
out="backups/stroyevaya-$(date -u +%Y%m%dT%H%M%SZ)-${tmp##*-}.dump"
mv "$tmp" "$out"
keep="${BACKUP_KEEP_LAST:-14}"
ls -1t backups/stroyevaya-*.dump 2>/dev/null | awk -v k="$keep" 'NR > k' | while IFS= read -r old; do
  rm -f "$old"
done
printf '%s\n' "$out"
