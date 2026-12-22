"""ORM-модели сервиса «Строевая записка»."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.models.org import Unit, User

import datetime as dt

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class VehicleType(Base):
    __tablename__ = "vehicle_types"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    short_code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    category: Mapped[str] = mapped_column(
        String(16), nullable=False
    )  # MAIN | SPECIAL | AUXILIARY | OTHER
    show_in_excel_summary: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    has_dispatch_order: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    family_code: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=lambda ctx: ctx.get_current_parameters()["short_code"].split("-")[0],
    )
    kind: Mapped[str] = mapped_column(
        String(8),
        default=lambda ctx: (
            "SPECIAL"
            if ctx.get_current_parameters()["category"] in ("SPECIAL", "MAIN")
            else "OTHER"
        ),
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    __table_args__ = (
        CheckConstraint("kind IN ('SPECIAL','OTHER')"),
        CheckConstraint("category IN ('MAIN','SPECIAL','AUXILIARY','OTHER')"),
        CheckConstraint(
            "(kind = 'SPECIAL' AND category IN ('MAIN','SPECIAL')) "
            "OR (kind = 'OTHER' AND category IN ('AUXILIARY','OTHER') "
            "AND NOT is_aerial AND NOT has_dispatch_order)",
            name="ck_vehicle_types_kind_category",
        ),
    )
    is_aerial: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=100, nullable=False)

    def __str__(self) -> str:
        return self.name


class Vehicle(Base):
    __tablename__ = "vehicles"
    __table_args__ = (
        CheckConstraint(
            "dispatch_order IS NULL OR dispatch_order >= 1",
            name="ck_vehicles_dispatch_order_pos",
        ),
        Index(
            "uq_vehicles_active_dispatch_order",
            "home_unit_id",
            "vehicle_type_id",
            "dispatch_order",
            unique=True,
            postgresql_where=text("dispatch_order IS NOT NULL AND is_active IS TRUE"),
        ),
        Index("ix_vehicles_vp_source", "vp_source_vehicle_id"),
        Index("ix_vehicles_type_id", "vehicle_type_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    home_unit_id: Mapped[int] = mapped_column(ForeignKey("units.id"), nullable=False, index=True)
    vehicle_type_id: Mapped[int] = mapped_column(ForeignKey("vehicle_types.id"), nullable=False)
    full_type_label: Mapped[str] = mapped_column(String(120), nullable=False)
    short_label: Mapped[str] = mapped_column(String(32), nullable=False)
    dispatch_order: Mapped[int | None] = mapped_column(Integer, nullable=True)
    model: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    plate_number: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    # Оперативное состояние
    status: Mapped[str] = mapped_column(String(32), default="Резерв", nullable=False)
    crew_leader: Mapped[str] = mapped_column(String(120), default="-", nullable=False)
    crew_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    gdzs_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    vp_source_vehicle_id: Mapped[int | None] = mapped_column(
        ForeignKey("vehicles.id"), nullable=True
    )
    comment_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    comment_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    repair_expected_end_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)

    # Оснащение и ОТВ
    sizod_air_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    sizod_air_reserve_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    sizod_oxygen_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    sizod_oxygen_reserve_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    gasi_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    motopump_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    suit_l1_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    suit_task_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    suit_tok_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    suit_hydro_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    foam_liters: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    home_unit: Mapped["Unit"] = relationship("Unit", foreign_keys=[home_unit_id])
    vehicle_type: Mapped["VehicleType"] = relationship("VehicleType")
    vp_source_vehicle: Mapped["Vehicle | None"] = relationship("Vehicle", remote_side=[id])

    def __str__(self) -> str:
        return f"{self.short_label} {self.plate_number or self.model}".strip()


class Redeployment(Base):
    __tablename__ = "redeployments"
    __table_args__ = (
        Index(
            "uq_redeployments_active_vehicle",
            "vehicle_id",
            unique=True,
            postgresql_where=text("status = 'ACTIVE'"),
        ),
        CheckConstraint(
            "from_unit_id <> to_unit_id",
            name="ck_redeployments_diff_units",
        ),
        CheckConstraint(
            "end_duty_date IS NULL OR end_duty_date >= start_duty_date",
            name="ck_redeployments_valid_dates",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    vehicle_id: Mapped[int] = mapped_column(ForeignKey("vehicles.id"), nullable=False, index=True)
    from_unit_id: Mapped[int] = mapped_column(ForeignKey("units.id"), nullable=False, index=True)
    to_unit_id: Mapped[int] = mapped_column(ForeignKey("units.id"), nullable=False, index=True)
    start_duty_date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    end_duty_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    assigned_dispatch_order: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), default="ACTIVE", nullable=False
    )  # ACTIVE | CLOSED | CANCELLED
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    closed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, nullable=False)
    closed_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)

    vehicle: Mapped["Vehicle"] = relationship("Vehicle")
    from_unit: Mapped["Unit"] = relationship("Unit", foreign_keys=[from_unit_id])
    to_unit: Mapped["Unit"] = relationship("Unit", foreign_keys=[to_unit_id])
    author: Mapped["User | None"] = relationship("User", foreign_keys=[created_by])
