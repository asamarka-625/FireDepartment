"""Веб-сервер FastAPI и регистрация маршрутов сервиса «Строевая записка»."""

from contextlib import asynccontextmanager

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core import config
from app.core.database import SessionLocal, get_db, startup_lock
from app.domain.exceptions import DomainError
from app.routers import auth, dashboard, exports, fps, psch, pso, repairs
from app.routers.common import BASE_DIR, logger
from app.services.duty import MSK, ensure_duty_day_initialized

_scheduler: BackgroundScheduler | None = None


def _scheduled_rollover() -> None:
    db = SessionLocal()
    try:
        ensure_duty_day_initialized(db)
        logger.info("Выполнен плановый переход дежурных суток в 09:00 MSK")
    except Exception:
        logger.exception("Ошибка планового перехода дежурных суток")
    finally:
        db.close()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    config.validate_secret_key()
    db = SessionLocal()
    try:
        from app.cli.seed import ensure_external_units_seeded, seed_database

        with startup_lock(db):
            if config.SEED_ON_EMPTY:
                seed_database(db)
            ensure_external_units_seeded(db)
        ensure_duty_day_initialized(db)
    finally:
        db.close()

    global _scheduler
    if config.ENABLE_SCHEDULER:
        _scheduler = BackgroundScheduler(timezone=MSK)
        _scheduler.add_job(
            _scheduled_rollover,
            CronTrigger(hour=9, minute=0, timezone=MSK),
            id="duty_rollover",
            replace_existing=True,
            misfire_grace_time=300,
        )
        _scheduler.start()
    try:
        yield
    finally:
        if _scheduler and _scheduler.running:
            _scheduler.shutdown(wait=False)
        _scheduler = None


app = FastAPI(title="Строевая записка", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


@app.exception_handler(DomainError)
async def domain_error_handler(_request: Request, exc: DomainError) -> JSONResponse:
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    path = request.url.path
    if not path.startswith("/static/") and path != "/health":
        response.headers.setdefault("Cache-Control", "no-store")
    return response


@app.get("/health")
def health(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        return JSONResponse({"status": "error"}, status_code=503)
    if _scheduler is not None and not _scheduler.running:
        return JSONResponse({"status": "error"}, status_code=503)
    return {"status": "ok"}


from app.admin.views import admin_router, install_admin  # noqa: E402

for module in (auth, psch, pso, exports, repairs, fps, dashboard):
    app.include_router(module.router)
app.include_router(admin_router)

install_admin(app, BASE_DIR / "templates")
