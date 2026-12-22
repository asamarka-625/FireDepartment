"""Типизированные доменные исключения, не зависящие от HTTP-фреймворка."""


class DomainError(Exception):
    """Базовое исключение бизнес-логики."""

    status_code: int = 400

    def __init__(self, detail: str, status_code: int | None = None):
        super().__init__(detail)
        self.detail = detail
        if status_code is not None:
            self.status_code = status_code


class ValidationError(DomainError):
    """Ошибка проверки входных данных или бизнес-правил."""

    status_code = 400


class NotFoundError(DomainError):
    """Запрошенный объект не найден."""

    status_code = 404


class ForbiddenError(DomainError):
    """Недостаточно прав для выполнения операции."""

    status_code = 403


class ConflictError(DomainError):
    """Конфликт состояния (конкурентное редактирование или смена суток)."""

    status_code = 409


class RateLimitError(DomainError):
    """Превышен лимит попыток (например, входа)."""

    status_code = 429
