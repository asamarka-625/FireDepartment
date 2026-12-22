# Разработка, тестирование и развёртывание

## Быстрый старт локальной разработки

1. Скопируйте шаблон переменных окружения:
   ```bash
   cp .env.example .env
   ```
2. Запустите локальный стек (`PostgreSQL 16` + `uvicorn` на `127.0.0.1:8000`):
   ```bash
   docker compose up -d --build
   ```
   При `SEED_ON_EMPTY=true` (по умолчанию в `.env.example`) пустая база автоматически заполнится демонстрационным гарнизоном (7 ПСО, 12 ПСЧ, 99 машин).
3. Проверьте доступность:
   ```bash
   curl -sf http://127.0.0.1:8000/health
   ```

## Проверки качества и автотесты

Все проверки выполняются в изолированном контуре `compose.test.yml` (отдельная `PostgreSQL 16` в `tmpfs` без публикации портов, боевой стенд не затрагивается):

```bash
./scripts/test_pg.sh
```

Скрипт последовательно проверяет:
1. Обратимость миграций без `SECRET_KEY`: `alembic upgrade head` → `alembic downgrade -1` → `alembic upgrade head` → `alembic check`.
2. Линтер и стиль кода: `ruff check app tests`.
3. Статическую проверку типов: `mypy app`.
4. Весь набор автотестов: `pytest tests` (модульные `tests/unit/`, интеграционные `tests/integration/`, экспорты и сквозная сверка `tests/exports/`).

Запуск отдельного тестового модуля:
```bash
PYTEST_ARGS="tests/unit/test_domain.py" ./scripts/test_pg.sh
```

Проверка синтаксиса клиентских скриптов:
```bash
for f in app/static/*.js; do node --check "$f"; done
```

## Миграции Alembic

- Создание новой миграции (в dev-окружении с подключённой БД):
  ```bash
  alembic revision --autogenerate -m "описание_изменения"
  ```
- Применение и проверка:
  ```bash
  alembic upgrade head
  alembic check
  ```
- **Правило безопасности для боевой БД**: не используйте `DROP TABLE` и `DROP COLUMN` для архивных/устаревших колонок, чтобы откат `alembic downgrade -1` оставался 100% обратимым без потери исторических данных.

## Выкатка на боевой сервер

Боевой стенд запускается с серверным оверлеем `compose.prod.yml` (внешняя сеть `edge`, метки Traefik, `SEED_ON_EMPTY=false`, `SECURE_COOKIES=true`, порт `127.0.0.1:18729:8000`):

1. Создайте страховочный дамп живой базы:
   ```bash
   ./scripts/backup_pg.sh
   ```
2. Соберите новый образ и примените миграции до перезапуска веб-контейнера:
   ```bash
   docker compose -f compose.yml -f compose.prod.yml build web
   docker compose -f compose.yml -f compose.prod.yml run --rm --no-deps web alembic upgrade head
   docker compose -f compose.yml -f compose.prod.yml run --rm --no-deps web alembic check
   ```
3. Перезапустите контейнер `web` и проверьте `/health`:
   ```bash
   docker compose -f compose.yml -f compose.prod.yml up -d web
   curl -sf http://127.0.0.1:18729/health
   ```

## Резервное копирование и восстановление

- Создание дампа (с автоматической ротацией последних 14 копий, `BACKUP_KEEP_LAST`):
  ```bash
  ./scripts/backup_pg.sh
  ```
  Скрипт автоматически определяет запущенный боевой проект (`COMPOSE_PROJECT_NAME`, по умолчанию `stroyevaya-next` с `compose.yml` + `compose.prod.yml`), а в локальной среде разработки использует `compose.yml`.
- **Многопроцессный запуск**: при запуске нескольких воркеров `uvicorn` задавайте `ENABLE_SCHEDULER=true` только в одном процессе (или запускайте `python -m app.cli.rollover` по cron в `09:00` МСК, отключив встроенный планировщик `ENABLE_SCHEDULER=false`). Стартовая инициализация защищена сессионной advisory-блокировкой `pg_advisory_lock`.
- Проверка восстановления дампа в тестовую БД:
  ```bash
  docker compose -f compose.yml -f compose.prod.yml exec -T db \
    pg_restore -U stroyevaya --single-transaction --exit-on-error -d ИМЯ_БД < backups/файл.dump
  ```

## CLI-утилиты

- Ручной переход дежурных суток: `python -m app.cli.rollover`
- Импорт из SQLite: `python -m app.cli.import_sqlite /путь/к/db.sqlite [--dry-run]`
- Импорт из первой версии (`V1_DATABASE_URL`): `python -m app.cli.import_from_v1 --date ГГГГ-ММ-ДД --admin-id ID [--dry-run]`
