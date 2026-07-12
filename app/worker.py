import logging
import time
from threading import Event, Thread

from sqlalchemy import select

from app.config import settings
from app.database import SessionLocal, create_tables
from app.models import JobStatus, ScrapeJob
from app.services.job_processor import process_job


def next_job_id() -> str | None:
    with SessionLocal() as db:
        return db.scalar(
            select(ScrapeJob.id)
            .where(ScrapeJob.status == JobStatus.queued)
            .order_by(ScrapeJob.created_at)
            .limit(1)
        )


def run_worker(once: bool = False, stop_event: Event | None = None) -> None:
    create_tables()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.info("Worker started")
    while True:
        if stop_event is not None and stop_event.is_set():
            logging.info("Worker stopped")
            return
        job_id = next_job_id()
        if job_id:
            process_job(job_id)
        elif once:
            return
        else:
            if stop_event is not None:
                stop_event.wait(settings.worker_poll_seconds)
            else:
                time.sleep(settings.worker_poll_seconds)


def start_worker_thread() -> tuple[Thread, Event]:
    stop_event = Event()
    thread = Thread(
        target=run_worker,
        kwargs={"stop_event": stop_event},
        name="aveti-worker",
        daemon=True,
    )
    thread.start()
    return thread, stop_event


if __name__ == "__main__":
    run_worker()
