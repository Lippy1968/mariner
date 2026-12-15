"""Printer job history independent of web and SDCP client connections."""

import logging
import shutil
import threading
import time
from pathlib import Path
from typing import Optional, Tuple

from flask import Blueprint, jsonify
from flask import Response as FlaskResponse

from mariner import config
from mariner.printer import ChiTuPrinter, PrinterState, PrintStatus
from mariner.server.providers.sdcp.history import HistoryStore, TaskStatus
from mariner.server.utils import read_cached_sliced_model_file

logger: logging.Logger = logging.getLogger(__name__)
history_api: Blueprint = Blueprint("print_history", __name__, url_prefix="/api")
ACTIVE_STATES: Tuple[PrinterState, ...] = (
    PrinterState.STARTING_PRINT,
    PrinterState.PRINTING,
    PrinterState.PAUSED,
)
IDLE_CONFIRMATIONS: int = 2


class PrintHistoryMonitor:
    """Observe a single shared UART, without issuing motion or print commands."""

    store: HistoryStore
    interval: float
    _idle_samples: int
    _last_checkpoint: float
    _stop: threading.Event

    def __init__(self, store: HistoryStore, interval: float = 5.0) -> None:
        self.store = store
        self.interval = interval
        self._idle_samples = 0
        self._last_checkpoint = 0.0
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(
                target=self._run, daemon=True, name="print-history"
            )
            self._thread.start()

    def _run(self) -> None:
        # Sleep first to leave startup commands and web initialization alone.
        while not self._stop.wait(self.interval):
            try:
                self.poll_once()
            except Exception:
                self._idle_samples = 0
                logger.exception("Print history poll failed")

    def poll_once(self) -> None:
        # The common ChiTuPrinter context lock protects this transaction
        # against web commands and both slicer providers.
        # Skip the background sample when a foreground client owns the UART.
        if not ChiTuPrinter._session_lock.acquire(blocking=False):
            return
        try:
            with ChiTuPrinter() as printer:
                status = printer.get_print_status()
                filename = (
                    printer.get_selected_file() if status.state in ACTIVE_STATES else ""
                )
                self.observe(status, filename)
        finally:
            ChiTuPrinter._session_lock.release()

    def observe(self, status: PrintStatus, filename: str) -> None:
        # CLOSED and keepalive-only responses are not evidence of a print end.
        if status.state == PrinterState.CLOSED or not status.status_confirmed:
            self._idle_samples = 0
            return
        if status.state == PrinterState.IDLE:
            self._idle_samples += 1
            if self._idle_samples >= IDLE_CONFIRMATIONS:
                self._finish_observed_task()
            return
        if status.state not in ACTIVE_STATES or not filename:
            self._idle_samples = 0
            return

        # Never split a job on a transient zero byte position during resume.
        self._idle_samples = 0
        self.store.start_task(filename)

        # Byte offsets are useful as a rough progress estimate; read-ahead
        # alone is not proof of a completed print. Only record stronger
        # completion evidence when both the file position and exposure Z
        # agree with the final layer while printing (not while paused).
        try:
            files = config.get_files_directory().resolve()
            path = (files / filename).resolve()
            if files not in path.parents or not path.is_file():
                return
            model = read_cached_sliced_model_file(path)
            total = model.layer_count or 0
            if total <= 0:
                return
            byte = status.current_byte or 0
            ends = model.end_byte_offset_by_layer
            layer = next(
                (i + 1 for i, end in enumerate(ends) if byte <= end), len(ends)
            )
            position = status.z_pos_mm
            height = model.layer_height_mm
            # The same inter-layer lift can coincide with a final-layer Z,
            # so even this is only evidence, not a positive firmware ack.
            final_observed = bool(
                status.state == PrinterState.PRINTING
                and ends
                and byte >= ends[-1]
                and height > 0
                and position is not None
                and abs(position / height - total) <= 0.1
            )
            now = time.monotonic()
            # Checkpoint progress at most every 30 seconds to reduce SD-card
            # writes. Creation, cancellation and closure persist immediately.
            checkpoint = final_observed or now - self._last_checkpoint >= 30.0
            self.store.update_progress(
                filename,
                min(total, max(1, layer)),
                total,
                completion_observed=final_observed,
                persist=checkpoint,
            )
            if checkpoint:
                self._last_checkpoint = now
        except Exception:
            logger.debug(
                "Print history has no layer metadata for %r", filename, exc_info=True
            )

    def _finish_observed_task(self) -> None:
        record = self.store.open_record()
        if record is None:
            return
        status = (
            TaskStatus.COMPLETED
            if record.extra.get("completion_observed")
            else TaskStatus.STOPPED
        )
        self.store.finish_task(status, infer_completion=False)


_monitor: Optional[PrintHistoryMonitor] = None


def get_history_store() -> Optional[HistoryStore]:
    return _monitor.store if _monitor is not None else None


def start_history_monitor() -> None:
    global _monitor
    if _monitor is not None or not config.get_sdcp_history_enabled():
        return
    path = config.get_sdcp_history_path()
    # Preserve old default cache history if still present, without replacing
    # an existing durable store or deleting the original.
    legacy = Path(config.get_cache_directory()) / "sdcp_history.json"
    if not path.exists() and legacy.is_file() and path != legacy:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(legacy, path)
        except OSError:
            logger.warning("Could not migrate old print history", exc_info=True)
    _monitor = PrintHistoryMonitor(
        HistoryStore(path, limit=config.get_sdcp_history_limit())
    )
    _monitor.start()


def note_cancel_requested() -> None:
    store = get_history_store()
    if store is not None:
        store.mark_cancel_requested()


@history_api.get("/print_history")
def print_history() -> FlaskResponse:
    store = get_history_store()
    records = store.records() if store is not None else []
    jobs = []
    for job in records:
        if not job.finished:
            outcome = "active"
        elif job.extra.get("cancel_requested"):
            outcome = "cancelled"
        elif job.status == TaskStatus.COMPLETED:
            outcome = "likely_completed"
        else:
            outcome = "unknown"
        jobs.append(
            {
                "id": job.task_id,
                "filename": job.filename,
                "started_at": job.begin_time,
                "ended_at": job.end_time or None,
                "outcome": outcome,
                "observed_layers": job.already_print_layer,
                "total_layers": job.total_layer,
            }
        )
    return jsonify({"enabled": store is not None, "jobs": jobs})
