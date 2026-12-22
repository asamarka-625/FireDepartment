"""Перенос снимка действующего сервиса с построчной сверкой в одной транзакции."""

import argparse
from pathlib import Path

from sqlalchemy import create_engine, inspect, select, text, update

import app.models  # noqa: F401 — регистрация таблиц для переноса
from app.core.database import Base, engine


def transfer(path: Path, dry_run: bool) -> None:
    if engine.dialect.name != "postgresql":
        raise ValueError("Целевой базой должна быть PostgreSQL")
    source = create_engine(f"sqlite:///file:{path.resolve()}?mode=ro&uri=true")
    pending_links = []
    expected = {}
    try:
        with source.connect() as src, engine.connect() as dst:
            dst.execute(text("SELECT pg_advisory_xact_lock(19600900)"))
            tables = set(inspect(src).get_table_names())
            if (
                not {
                    "daily_reports",
                    "daily_report_vehicles",
                    "vehicles",
                    "units",
                    "users",
                }
                <= tables
            ):
                raise ValueError("Исходный файл не содержит таблиц действующего сервиса")
            if (
                "external_units" in tables
                and dst.scalar(text("SELECT id FROM units LIMIT 1")) is None
                and dst.scalar(text("SELECT id FROM fps_engagements LIMIT 1")) is None
            ):
                dst.execute(text("DELETE FROM external_units"))
            vt_by_id: dict[int, dict] = {}
            for table in Base.metadata.sorted_tables:
                if table.name not in tables:
                    continue
                available = {c["name"] for c in inspect(src).get_columns(table.name)}
                columns = [c for c in table.columns if c.name in available]
                pk = [c for c in table.primary_key.columns if c.name in available]
                rows = [dict(r) for r in src.execute(select(*columns).order_by(*pk)).mappings()]
                expected[table.name] = (columns, pk, rows)
                existing = dst.scalar(select(table.c[pk[0].name]).limit(1))
                if existing is not None or not rows:
                    if table.name == "vehicle_types":
                        vt_by_id = {r["id"]: dict(r) for r in dst.execute(select(table)).mappings()}
                    continue
                source_rows = (
                    sorted(rows, key=lambda r: (0 if r.get("unit_type") == "PSO" else 1, r["id"]))
                    if table.name == "units"
                    else rows
                )
                inserts = []
                for item in source_rows:
                    values = dict(item)
                    if table.name == "vehicle_types":
                        values.update(
                            family_code=item["short_code"].split("-")[0],
                            kind="SPECIAL" if item["category"] in ("SPECIAL", "MAIN") else "OTHER",
                        )
                        vt_by_id[values["id"]] = dict(values)
                    elif table.name == "daily_report_vehicles":
                        raw_vt_id = item.get("vehicle_type_id")
                        vt_row = vt_by_id.get(raw_vt_id) if isinstance(raw_vt_id, int) else None
                        values.setdefault(
                            "family_code",
                            vt_row["family_code"]
                            if vt_row
                            else str(item.get("short_label") or "").split("-")[0],
                        )
                        values.setdefault(
                            "kind",
                            vt_row["kind"]
                            if vt_row
                            else (
                                "SPECIAL"
                                if item.get("category") in ("SPECIAL", "MAIN")
                                else "OTHER"
                            ),
                        )
                        values.setdefault(
                            "is_aerial",
                            bool(vt_row.get("is_aerial")) if vt_row else False,
                        )
                    for c in columns:
                        if (
                            any(f.column.table is table for f in c.foreign_keys)
                            and values[c.name] is not None
                            and not (table.name == "units" and c.name == "parent_id")
                        ):
                            pending_links.append((table, values["id"], c.name, values[c.name]))
                            values[c.name] = None
                    inserts.append(values)
                if table.name == "units":
                    pso_inserts = [v for v in inserts if v.get("unit_type") == "PSO"]
                    psch_inserts = [v for v in inserts if v.get("unit_type") != "PSO"]
                    if pso_inserts:
                        dst.execute(table.insert(), pso_inserts)
                    if psch_inserts:
                        dst.execute(table.insert(), psch_inserts)
                else:
                    dst.execute(table.insert(), inserts)
            for table, ident, name, value in pending_links:
                dst.execute(update(table).where(table.c.id == ident).values({name: value}))
            for name, (cols, pk, rows) in expected.items():
                copy = [dict(r) for r in dst.execute(select(*cols).order_by(*pk)).mappings()]
                if rows != copy:
                    raise ValueError(f"Расхождение таблицы {name}. Перенос отменён.")
                print(f"{name}: сверено {len(rows)}")
                if not dry_run and rows and len(pk) == 1 and pk[0].name == "id":
                    dst.execute(
                        text("SELECT setval(pg_get_serial_sequence(:tbl, 'id'), :last, true)"),
                        {"tbl": name, "last": max(r["id"] for r in rows)},
                    )
            if dry_run:
                dst.rollback()
            else:
                dst.commit()
    finally:
        source.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    transfer(args.source, args.dry_run)
