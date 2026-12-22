"""ORM-модели сервиса «Строевая записка»."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.models.fleet import Vehicle
    from app.models.org import Unit, User

import datetime as dt
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class ExternalUnit(Base):
    """Справочник сторонних (федеральных) подразделений ФПС."""

    __tablename__ = "external_units"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    district: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    def __str__(self) -> str:
        return self.name


class FpsEngagement(Base):
    """Запись журнала привлечения городской техники с экипажем в ФПС."""

    __tablename__ = "fps_engagements"
    __table_args__ = (Index("ix_fps_active_date", "is_deleted", "duty_date"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    duty_date: Mapped[dt.date] = mapped_column(Date, nullable=False, index=True)
    unit_id: Mapped[int] = mapped_column(ForeignKey("units.id"), nullable=False, index=True)
    pso_unit_id: Mapped[int | None] = mapped_column(
        ForeignKey("units.id"), nullable=True, index=True
    )
    vehicle_id: Mapped[int] = mapped_column(ForeignKey("vehicles.id"), nullable=False, index=True)
    external_unit_id: Mapped[int | None] = mapped_column(
        ForeignKey("external_units.id"), nullable=True, index=True
    )
    external_unit_other: Mapped[str] = mapped_column(String(150), default="", nullable=False)
    crew_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    mileage_km: Mapped[Decimal | None] = mapped_column(Numeric(8, 1), nullable=True)
    started_at: Mapped[dt.datetime] = mapped_column(DateTime, nullable=False)
    ended_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)

    created_by: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, nullable=False)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    updated_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)
    deleted_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    deleted_at: Mapped[dt.datetime | None] = mapped_column(DateTime, nullable=True)

    snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    unit: Mapped["Unit"] = relationship("Unit", foreign_keys=[unit_id])
    pso_unit: Mapped["Unit | None"] = relationship("Unit", foreign_keys=[pso_unit_id])
    vehicle: Mapped["Vehicle"] = relationship("Vehicle", foreign_keys=[vehicle_id])
    external_unit: Mapped["ExternalUnit | None"] = relationship(
        "ExternalUnit", foreign_keys=[external_unit_id]
    )
    creator: Mapped["User"] = relationship("User", foreign_keys=[created_by])
    updater: Mapped["User | None"] = relationship("User", foreign_keys=[updated_by])
    deleter: Mapped["User | None"] = relationship("User", foreign_keys=[deleted_by])
    audit_entries: Mapped[list["FpsEngagementAudit"]] = relationship(
        "FpsEngagementAudit",
        back_populates="engagement",
        cascade="all, delete-orphan",
        order_by="FpsEngagementAudit.id",
    )


class FpsEngagementAudit(Base):
    """История создания, правок и мягкого удаления записей привлечения в ФПС."""

    __tablename__ = "fps_engagement_audit"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    engagement_id: Mapped[int] = mapped_column(
        ForeignKey("fps_engagements.id", ondelete="CASCADE"), nullable=False, index=True
    )
    action: Mapped[str] = mapped_column(String(16), nullable=False)  # CREATE | UPDATE | DELETE
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    changed_at: Mapped[dt.datetime] = mapped_column(DateTime, nullable=False)
    changes: Mapped[dict] = mapped_column(JSON, nullable=False)

    engagement: Mapped["FpsEngagement"] = relationship(
        "FpsEngagement", back_populates="audit_entries"
    )
    user: Mapped["User"] = relationship("User", foreign_keys=[user_id])
