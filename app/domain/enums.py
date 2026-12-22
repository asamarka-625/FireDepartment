"""Доменные перечисления (StrEnum) и наборы статусов с совместимостью со строками БД."""

from enum import StrEnum


class UnitType(StrEnum):
    """Тип организационного подразделения."""

    PSO = "PSO"
    PSCH = "PSCH"


class UserRole(StrEnum):
    """Роль пользователя в системе."""

    ADMIN = "ADMIN"
    PSO_DISPATCHER = "PSO_DISPATCHER"
    PSCH_DISPATCHER = "PSCH_DISPATCHER"
    VIEWER = "VIEWER"


class VehicleCategory(StrEnum):
    """Категория пожарной и вспомогательной техники."""

    MAIN = "MAIN"
    SPECIAL = "SPECIAL"
    AUXILIARY = "AUXILIARY"
    OTHER = "OTHER"


class VehicleKind(StrEnum):
    """Вид техники в справочнике."""

    SPECIAL = "SPECIAL"
    OTHER = "OTHER"


class VehicleStatus(StrEnum):
    """Оперативный статус единицы техники в строевой записке."""

    INCLUDED = "Включено"
    RESERVE = "Резерв"
    RESERVE_LSO = "Резерв (ЛСО)"
    RESERVE_LSB = "Резерв (ЛСБ)"
    REPAIR = "Ремонт"
    TO_1 = "ТО-1"
    TO_2 = "ТО-2"
    VP = "ВП"
    OFF = "Выключена"


class RedeploymentDirection(StrEnum):
    """Направление передислокации относительно текущей части."""

    NONE = "NONE"
    INCOMING = "INCOMING"
    OUTGOING = "OUTGOING"


class RedeploymentStatus(StrEnum):
    """Статус записи передислокации техники."""

    ACTIVE = "ACTIVE"
    CLOSED = "CLOSED"
    CANCELLED = "CANCELLED"


class FpsAuditAction(StrEnum):
    """Тип действия в журнале аудита привлечения в ФПС."""

    CREATE = "CREATE"
    UPDATE = "UPDATE"
    DELETE = "DELETE"


VEHICLE_STATUSES: list[str] = [s.value for s in VehicleStatus]

ACTIVE_COMBAT_STATUSES: frozenset[str] = frozenset(
    {VehicleStatus.INCLUDED.value, VehicleStatus.VP.value}
)

REDEPLOY_ALLOWED_STATUSES: frozenset[str] = frozenset(
    {
        VehicleStatus.INCLUDED.value,
        VehicleStatus.RESERVE.value,
        VehicleStatus.RESERVE_LSO.value,
        VehicleStatus.RESERVE_LSB.value,
    }
)

RESERVE_STATUSES: frozenset[str] = frozenset(
    {
        VehicleStatus.RESERVE.value,
        VehicleStatus.RESERVE_LSO.value,
        VehicleStatus.RESERVE_LSB.value,
    }
)

RESERVE_PLUS_TO1_STATUSES: frozenset[str] = frozenset(
    {
        VehicleStatus.RESERVE.value,
        VehicleStatus.RESERVE_LSO.value,
        VehicleStatus.RESERVE_LSB.value,
        VehicleStatus.TO_1.value,
    }
)

CLEAR_COMMENT_TARGET_STATUSES: frozenset[str] = frozenset(
    {
        VehicleStatus.INCLUDED.value,
        VehicleStatus.RESERVE.value,
        VehicleStatus.RESERVE_LSO.value,
        VehicleStatus.RESERVE_LSB.value,
    }
)

FIRE_CATEGORIES: tuple[str, ...] = (
    VehicleCategory.MAIN.value,
    VehicleCategory.SPECIAL.value,
)
