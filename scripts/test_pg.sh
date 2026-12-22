#!/bin/sh
# Каждый запуск получает отдельную сеть и базу в оперативной памяти.
set -eu
cd "$(dirname "$0")/.."
project="stroyevaya-test-$(cat /proc/sys/kernel/random/uuid)"
compose_test() {
    docker compose --env-file /dev/null -p "$project" -f compose.test.yml "$@"
}
trap 'compose_test down --rmi local' EXIT
compose_test up --build --exit-code-from tests tests
