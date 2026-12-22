"""ORM-модели сервиса «Строевая записка»."""

import datetime as dt

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class Unit(Base):
    __tablename__ = "units"
    __table_args__ = (
        CheckConstraint("unit_type IN ('PSO', 'PSCH')", name="ck_units_unit_type"),
        CheckConstraint(
            "(unit_type = 'PSO' AND parent_id IS NULL) "
            "OR (unit_type = 'PSCH' AND parent_id IS NOT NULL)",
            name="ck_units_parent_by_type",
        ),
        CheckConstraint(
            "parent_id IS NULL OR id <> parent_id",
            name="ck_units_no_self_parent",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("units.id"), nullable=True, index=True)
    unit_type: Mapped[str] = mapped_column(String(16), nullable=False)  # PSO | PSCH
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    short_name: Mapped[str] = mapped_column(String(200), nullable=False)
    pps_name: Mapped[str] = mapped_column(
        String(300), default="", server_default="", nullable=False
    )
    approver_title: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    approver_fio: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    chief_title: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    chief_fio: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    default_foam_stock_l: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    head_psch_id: Mapped[int | None] = mapped_column(ForeignKey("units.id"), nullable=True)
    participates_in_report: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    parent: Mapped["Unit | None"] = relationship(
        "Unit", remote_side=[id], foreign_keys=[parent_id], backref="children"
    )
    head_psch: Mapped["Unit | None"] = relationship(
        "Unit", remote_side=[id], foreign_keys=[head_psch_id], post_update=True
    )

    def __str__(self) -> str:
        return self.short_name


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(200), nullable=False)
    full_name: Mapped[str] = mapped_column(String(150), nullable=False)
    role: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # PSCH_DISPATCHER | PSO_DISPATCHER | ADMIN | VIEWER
    unit_id: Mapped[int | None] = mapped_column(ForeignKey("units.id"), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    __table_args__ = (
        Index("uq_users_username_lower", func.lower(username), unique=True),
        CheckConstraint(
            "role IN ('ADMIN', 'PSO_DISPATCHER', 'PSCH_DISPATCHER', 'VIEWER')",
            name="ck_users_role_valid",
        ),
        CheckConstraint(
            "(role = 'ADMIN' AND unit_id IS NULL) "
            "OR (role IN ('PSO_DISPATCHER', 'PSCH_DISPATCHER') AND unit_id IS NOT NULL) "
            "OR (role = 'VIEWER')",
            name="ck_users_role_unit",
        ),
    )

    unit: Mapped["Unit | None"] = relationship("Unit")

    def __str__(self) -> str:
        return f"{self.username} ({self.full_name})"


class GarrisonSettings(Base):
    __tablename__ = "garrison_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(
        String(250),
        default="Территориальный пожарно-спасательный гарнизон Санкт-Петербурга",
        nullable=False,
    )
    approver_title: Mapped[str] = mapped_column(
        String(200), default="Начальник дежурной смены ЦУКС", nullable=False
    )
    approver_fio: Mapped[str] = mapped_column(String(120), default="Кузнецов П.А.", nullable=False)

    def __str__(self) -> str:
        return self.title


class UserSession(Base):
    __tablename__ = "user_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    password_marker: Mapped[str] = mapped_column(String(16))
    csrf_token: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))


class LoginAttempt(Base):
    __tablename__ = "login_attempts"
    id: Mapped[int] = mapped_column(primary_key=True)
    ip: Mapped[str] = mapped_column(String(100), index=True)
    username_norm: Mapped[str] = mapped_column(String(80), index=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), index=True)


class AdminAuditLog(Base):
    __tablename__ = "admin_audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    model_name: Mapped[str] = mapped_column(String(80))
    record_id: Mapped[str] = mapped_column(String(80))
    changes: Mapped[dict] = mapped_column(JSON)
    changed_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True))


class LegacyMap(Base):
    """Соответствие записи первой версии и перенесённой строки."""

    __tablename__ = "legacy_map"
    source_table: Mapped[str] = mapped_column(String(32), primary_key=True)
    source_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    target_id: Mapped[int] = mapped_column(Integer)
    digest: Mapped[str] = mapped_column(String(64))
