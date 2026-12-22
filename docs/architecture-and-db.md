# Архитектура, база данных и матрица прав

## Архитектура слоёв (модульный монолит)

Зависимости направлены строго сверху вниз:

```
routers / exports / admin / cli
            │
        services  (оркестрация, транзакции, SQLAlchemy, advisory-блокировки)
            │
         domain   (чистые функции, StrEnum, доменные исключения — без FastAPI/ORM)
            │
     models / schemas
```

- **`app/domain/`** — чистое ядро расчётов (`enums.py`, `exceptions.py`, `duty.py`, `vehicles.py`, `personnel.py`, `equipment.py`, `repairs.py`, `fps.py`). Не импортирует `fastapi`, `sqlalchemy`, `openpyxl`, `docx`.
- **`app/models/`** — ORM-модели SQLAlchemy 2.0 (`org.py`, `fleet.py`, `report.py`, `fps.py`), строго под PostgreSQL 16.
- **`app/schemas/`** — типизированные `dataclass`-схемы (`FleetVehicleRow`, `ReportFormView`, `PsoMetaFormView`).
- **`app/services/`**:
  - `duty.py` — переход суток `09:00` с быстрой проверкой по `DutyRollover` (1 PK-запрос) и пакетной загрузкой прошлых поданных записок через `DISTINCT ON`.
  - `fleet.py` — выборка живого парка / снимков и хэши конкурентного редактирования (`409`).
  - `reports/` — `validation.py`, `conflicts.py`, `submission.py`, `history.py`.
  - `analytics/` — `snapshot.py`, `dashboard.py`, `repairs.py`, `aerial.py`, `tech_history.py`, `fps.py`.
  - `redeployment.py` — передислокации техники (`OUTGOING`/`INCOMING`).
  - `fps/` — пакет контура ФПС (`validation.py`, `crud.py`, `report.py`).
- **`app/exports/`** — пакет `word/` (`styles.py`, `table1_vehicles.py`, `table2_personnel.py`, `table3_equipment.py`, `pso_page.py`, `garrison_page.py`, `builder.py`), `report_excel.py` (3 листа по отдельным функциям), `pps.py` (на базе `xml.etree.ElementTree`), `repair_excel.py`, `fps_excel.py`.
- **`app/cli/`** — `seed.py` (ленивый импорт `seed_data.py` только внутри `seed_database`), `rollover.py`, `import_sqlite.py`, `import_from_v1.py`.
- **`app/routers/`** — тонкие обработчики HTTP-запросов, преобразующие `DomainError` в соответствующие HTTP-ответы.

## Основные таблицы PostgreSQL

| Таблица | Назначение | Ключевые индексы / ограничения |
|---|---|---|
| `units` | Иерархия ПСО → ПСЧ, реквизиты, `pps_name` | `ck_units_unit_type`, `ck_units_parent_by_type` |
| `users`, `user_sessions`, `login_attempts` | Учётные записи, серверные сессии с `password_marker`, rate-limit | `uq_users_username_lower` |
| `vehicle_types`, `vehicles` | Справочник типов и живой парк (вкл. `sizod_*_reserve_count`) | `uq_vehicles_active_dispatch_order`, `ix_vehicles_vp_source`, `ix_vehicles_type_id` |
| `redeployments` | Временные передачи техники (`ACTIVE`/`CLOSED`/`CANCELLED`) | `uq_redeployments_active_vehicle` (partial) |
| `daily_reports` | Суточная строевая записка ПСЧ (вкл. замороженный `unit_pps_name`) | `uq_daily_report_unit_date` |
| `daily_report_vehicles` | Суточный снимок парка (обновляется при повторной подаче и передислокации; неизменяемая история — в `daily_report_revisions`) | `uq_drv_report_vehicle`, `ix_drv_vehicle_id`, `ix_drv_effective_unit_id` |
| `daily_report_revisions` | Журнал всех подач (`snapshot_json`) | `ix_revisions_unit_date` |
| `pso_daily_meta` | Суточные реквизиты ПСО (Раздел № 2) | `uq_pso_meta_date` |
| `report_drafts` | Серверные черновики сеанса перед передислокацией | PK `(user_id, unit_id, duty_date, session_hash)` |
| `duty_rollover_log` | Журнал выполненных переходов суток `09:00` | PK `duty_date` |
| `external_units`, `fps_engagements`, `fps_engagement_audit` | Справочник и журнал привлечения в ФПС (`mileage_km: Numeric(8, 1)`) | `ix_fps_active_date` |

## Жизненный цикл дежурных суток (`09:00` МСК), черновики и конкурентный доступ

1. При старте приложения инициализация справочников и сидов выполняется под сессионной advisory-блокировкой PostgreSQL `startup_lock(db)` (`pg_advisory_lock`/`pg_advisory_unlock`), чтобы параллельные воркеры не конфликтовали даже после промежуточных `commit()`.
2. В `09:00` (планировщик APScheduler при `ENABLE_SCHEDULER=true` или первый запрос новых суток) под эксклюзивной транзакционной advisory-блокировкой `write_lock(db)` выполняется `ensure_duty_day_initialized`.
3. Просроченные активные передислокации закрываются (`CLOSED`), экипаж возвращённой машины сбрасывается в `Резерв 0/0`, ссылки ВП очищаются.
4. Пакетно создаются черновики `DailyReport` для всех активных ПСЧ на основе последней **поданной** записки того же караула (`is_submitted=True`, чтобы пустой неподанный день не затирал состав через 4 дня).
5. Очищаются старые `ReportDraft`, `LoginAttempt` (> 1 суток UTC) и `UserSession` (> 30 суток UTC).
6. **Перенос правок через `09:00`**: если диспетчер отправляет вчерашнюю форму после `09:00`, сервер сравнивает ввод со вчерашней запиской и переносит на экран новых суток **только реально изменённые поля**, не затирая заступивший караул.
7. **Два уровня черновиков ПСЧ**:
   - **Локальный авточерновик (`sessionStorage`, `draft.js`)**: автоматически сохраняет несохранённый ввод формы ПСЧ по ключу `user_id + unit_id + duty_date` при каждом `input`/`change`, очищается только после подтверждённой подачи (`?ok=1`), при выходе из системы (`/logout`) и по кнопке сброса.
   - **Серверный черновик (`ReportDraft`)**: изолирован по `(user_id, unit_id, duty_date, session_hash)` — сохраняется автоматически перед передислокацией/возвратом машины (чтобы правки формы не пропали после редиректа) и очищается при подаче, выходе из системы (`/logout`) или переходе суток.
8. **Собственная техника ПСО**: техника может быть закреплена напрямую за `PSO` (в том числе у ПСО без подчинённых ПСЧ, например «Гараж»). На экране `/pso/{id}` для такой техники отображается отдельный блок учёта техники (без блока ЛС и оснащения) с подачей в `DailyReport(unit_id=pso.id, pso_unit_id=pso.id)` и защитой `409`; данные попадают в дашборд, ремонты, историю и Excel ОМиП, не затрагивая Word, НЦУКС и ФПС.
8. **Защита от перезаписи (`409 Conflict`)**:
   - На экране ПСЧ сравнивается `orig_hash` записки и парка; поле `responsible_officer` участвует в проверке `409`, только если часть уже сохранила своё значение (`report.responsible_officer is not None`), а при наследовании от ПСО фоновая правка ПСО не вызывает ложного конфликта.
   - На экране ПСО (`POST /pso/{id}/meta`) строго сравнивается `meta_orig_hash != cur_hash` (включая пустое значение).

## Матрица прав ролей

| Действие | `PSCH_DISPATCHER` | `PSO_DISPATCHER` | `ADMIN` (ОМиП) | `VIEWER` |
|---|---|---|---|---|
| Просмотр и подача своей ПСЧ | Да (только своя) | Все ПСЧ своего ПСО | Все ПСЧ | Только просмотр |
| Редактирование ПСО (`/pso/{id}/meta`) | Нет | Только своё ПСО | Все ПСО | Нет |
| Передача / возврат техники | Внутри своего ПСО | Внутри своего ПСО | Между любыми ПСО | Нет |
| Журнал ФПС за **текущие** сутки | Своя ПСЧ | ПСЧ своего ПСО | Все ПСЧ | Нет |
| Журнал ФПС за **прошлые** сутки (архив) | Только закрытие незакрытого выезда | ПСЧ своего ПСО | Все ПСЧ | Нет |
| Выгрузки Word / ОМиП / НЦУКС | Своя ПСЧ | Свой ПСО и его ПСЧ | Все уровни (вкл. Гарнизон) | В пределах своего уровня |
| Админка справочников (`/admin/`) | Нет | Нет | Да | Нет |
