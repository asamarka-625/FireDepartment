"""ORM-модели сервиса «Строевая записка»."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.models.org import Unit, User

import datetime as dt

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.domain.personnel import attached_total_for_report


class DailyReport(Base):
    __tablename__ = "daily_reports"
    __table_args__ = (UniqueConstraint("unit_id", "duty_date", name="uq_daily_report_unit_date"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    unit_id: Mapped[int] = mapped_column(ForeignKey("units.id"), nullable=False, index=True)
    pso_unit_id: Mapped[int | None] = mapped_column(
        ForeignKey("units.id"), nullable=True, index=True
    )
    duty_date: Mapped[dt.date] = mapped_column(Date, nullable=False, index=True)

    is_submitted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    submitted_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    updated_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    submitted_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    needs_resubmit: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    use_extended_fields: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    report_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    report_time_label: Mapped[str] = mapped_column(String(16), default="09:00", nullable=False)
    guard_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    guard_chief_fio: Mapped[str] = mapped_column(String(150), default="", nullable=False)
    dispatcher_fio: Mapped[str] = mapped_column(String(200), default="", nullable=False)

    staff_authorized: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    staff_listed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    staff_present_regular: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    attached_nk: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    attached_disp: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    attached_ko: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    attached_master_gdzs: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    attached_drivers: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    attached_firefighters: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    nk_status: Mapped[str] = mapped_column(
        String(8), default="1", nullable=False
    )  # "1" | "0" | "КОМ"
    dispatchers_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    ko_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    master_gdzs_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    drivers_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    firefighters_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    use_combat_roles: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    combat_ko_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    combat_drivers_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    combat_firefighters_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )

    absent_vacation: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    absent_sick: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    absent_trip: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    absent_other: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    foam_stock_liters: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    operational_car_until: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    unit_code: Mapped[str] = mapped_column(
        String(64), default="", server_default="", nullable=False
    )
    unit_full_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    unit_short_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    unit_pps_name: Mapped[str] = mapped_column(
        String(300), default="", server_default="", nullable=False
    )
    approver_title: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    approver_fio: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    responsible_officer: Mapped[str | None] = mapped_column(Text, nullable=True)
    chief_title: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    chief_fio: Mapped[str] = mapped_column(String(120), default="", nullable=False)

    unit: Mapped["Unit"] = relationship("Unit", foreign_keys=[unit_id])
    pso_unit: Mapped["Unit | None"] = relationship("Unit", foreign_keys=[pso_unit_id])
    vehicles: Mapped[list["DailyReportVehicle"]] = relationship(
        "DailyReportVehicle", back_populates="report", cascade="all, delete-orphan"
    )

    @property
    def attached_total(self) -> int:
        return attached_total_for_report(self)


class DailyReportVehicle(Base):
    __tablename__ = "daily_report_vehicles"
    __table_args__ = (
        UniqueConstraint("daily_report_id", "vehicle_id", name="uq_drv_report_vehicle"),
        Index("ix_drv_vehicle_id", "vehicle_id"),
        Index("ix_drv_effective_unit_id", "effective_unit_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    daily_report_id: Mapped[int] = mapped_column(
        ForeignKey("daily_reports.id", ondelete="CASCADE"), nullable=False, index=True
    )
    vehicle_id: Mapped[int] = mapped_column(Integer, nullable=False)
    home_unit_id: Mapped[int] = mapped_column(Integer, nullable=False)
    effective_unit_id: Mapped[int] = mapped_column(Integer, nullable=False)
    redeployment_direction: Mapped[str] = mapped_column(
        String(16), default="NONE", nullable=False
    )  # NONE | INCOMING | OUTGOING
    redeployment_peer_code: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    redeployment_start_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)

    vehicle_type_id: Mapped[int] = mapped_column(Integer, nullable=False)
    full_type_label: Mapped[str] = mapped_column(String(120), nullable=False)
    short_label: Mapped[str] = mapped_column(String(32), nullable=False)
    category: Mapped[str] = mapped_column(String(16), nullable=False)
    family_code: Mapped[str] = mapped_column(
        String(32), default="", server_default="", nullable=False
    )
    kind: Mapped[str] = mapped_column(
        String(8), default="SPECIAL", server_default="SPECIAL", nullable=False
    )
    is_aerial: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    show_in_excel_summary: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    has_dispatch_order: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    type_sort_order: Mapped[int] = mapped_column(Integer, default=100, nullable=False)

    dispatch_order: Mapped[int | None] = mapped_column(Integer, nullable=True)
    assigned_dispatch_order: Mapped[int | None] = mapped_column(Integer, nullable=True)
    model: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    plate_number: Mapped[str] = mapped_column(String(64), default="", nullable=False)

    status: Mapped[str] = mapped_column(String(32), nullable=False)
    crew_leader: Mapped[str] = mapped_column(String(120), default="-", nullable=False)
    crew_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    gdzs_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    vp_source_short_label: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    comment_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    comment_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    repair_expected_end_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)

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

    sort_order: Mapped[int] = mapped_column(Integer, default=100, nullable=False)

    report: Mapped["DailyReport"] = relationship("DailyReport", back_populates="vehicles")


class PsoDailyMeta(Base):
    __tablename__ = "pso_daily_meta"
    __table_args__ = (UniqueConstraint("pso_unit_id", "duty_date", name="uq_pso_meta_date"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    pso_unit_id: Mapped[int] = mapped_column(ForeignKey("units.id"), nullable=False, index=True)
    duty_date: Mapped[dt.date] = mapped_column(Date, nullable=False, index=True)
    responsible_officer: Mapped[str] = mapped_column(Text, default="", nullable=False)
    od_pus: Mapped[str] = mapped_column(String(120), default="ОД ПУС", nullable=False)
    otg: Mapped[str] = mapped_column(String(120), default="ОТГ", nullable=False)
    pso_short_name: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    pso_approver_title: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    pso_approver_fio: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    sign_psch_id: Mapped[int | None] = mapped_column(ForeignKey("units.id"), nullable=True)

    pso_unit: Mapped["Unit"] = relationship("Unit", foreign_keys=[pso_unit_id])
    sign_psch: Mapped["Unit | None"] = relationship("Unit", foreign_keys=[sign_psch_id])


class DailyReportRevision(Base):
    """Журнал всех подач строевой записки ПСЧ (снимок состояния экрана в момент каждой подачи)."""

    __tablename__ = "daily_report_revisions"
    __table_args__ = (Index("ix_revisions_unit_date", "unit_id", "duty_date"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    unit_id: Mapped[int] = mapped_column(ForeignKey("units.id"), nullable=False, index=True)
    duty_date: Mapped[dt.date] = mapped_column(Date, nullable=False, index=True)
    submitted_at: Mapped[dt.datetime] = mapped_column(DateTime, nullable=False)
    submitted_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    use_extended_fields: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    combat_vehicles_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    combat_crew_total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    combat_gdzs_total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    revision_kind: Mapped[str] = mapped_column(String(24), default="MANUAL_SUBMIT")
    source_v1_report_id: Mapped[int | None] = mapped_column(Integer, unique=True)
    snapshot_json: Mapped[dict] = mapped_column(JSON, nullable=False)

    author: Mapped["User | None"] = relationship("User", foreign_keys=[submitted_by])


class ReportDraft(Base):
    """Личные неподанные правки диспетчера за дежурные сутки."""

    __tablename__ = "report_drafts"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    unit_id: Mapped[int] = mapped_column(ForeignKey("units.id"), primary_key=True)
    duty_date: Mapped[dt.date] = mapped_column(Date, primary_key=True)
    session_hash: Mapped[str] = mapped_column(String(64), primary_key=True, server_default="")
    fields: Mapped[dict] = mapped_column(JSON, nullable=False)


class DutyRollover(Base):
    __tablename__ = "duty_rollover_log"
    duty_date: Mapped[dt.date] = mapped_column(Date, primary_key=True)
    completed_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    is_incomplete: Mapped[bool] = mapped_column(Boolean, default=False)
