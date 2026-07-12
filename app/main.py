from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.database import create_tables
from app.routes import api, web
from app.worker import start_worker_thread


@asynccontextmanager
async def lifespan(_: FastAPI):
    create_tables()
    worker_thread = None
    worker_stop_event = None
    if settings.auto_start_worker:
        worker_thread, worker_stop_event = start_worker_thread()
    try:
        yield
    finally:
        if worker_stop_event is not None:
            worker_stop_event.set()
        if worker_thread is not None:
            worker_thread.join(timeout=5)


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description="Database-backed transcript scraper for Khan Academy courses and YouTube playlists.",
    lifespan=lifespan,
)
app.mount("/static", StaticFiles(directory="app/static"), name="static")
app.include_router(api.router)
app.include_router(web.router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
