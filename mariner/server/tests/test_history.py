import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from mariner.printer import PrinterState, PrintStatus
from mariner.server import flask_app
from mariner.server.history import PrintHistoryMonitor
from mariner.server.providers.sdcp.history import HistoryStore, TaskStatus


class TestPrintHistoryMonitor(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "history.json"
        (self.root / "model.ctb").touch()
        self.store = HistoryStore(self.path)
        self.monitor = PrintHistoryMonitor(self.store)
        path_patch = patch(
            "mariner.server.history.config.get_files_directory",
            return_value=self.root,
        )
        model_patch = patch(
            "mariner.server.history.read_cached_sliced_model_file",
            return_value=Mock(
                layer_count=100,
                layer_height_mm=0.05,
                end_byte_offset_by_layer=list(range(100, 10001, 100)),
            ),
        )
        path_patch.start()
        model_patch.start()
        self.addCleanup(path_patch.stop)
        self.addCleanup(model_patch.stop)

    def observe(
        self,
        state: PrinterState,
        byte: int = 500,
        z: float = 0.25,
        confirmed: bool = True,
    ) -> None:
        self.monitor.observe(PrintStatus(state, byte, 10000, z, confirmed), "model.ctb")

    def finish(self) -> None:
        self.observe(PrinterState.IDLE)
        self.observe(PrinterState.IDLE)

    def test_pause_resume_and_repeat(self) -> None:
        self.observe(PrinterState.PRINTING)
        job_id = self.store.open_task_id()
        self.observe(PrinterState.PAUSED, 10000, 5.0)
        self.observe(PrinterState.STARTING_PRINT, 0)
        self.observe(PrinterState.PRINTING)
        self.assertEqual(self.store.open_task_id(), job_id)
        self.finish()
        self.assertEqual(self.store.records()[0].status, TaskStatus.STOPPED)
        self.observe(PrinterState.PRINTING)
        self.assertNotEqual(self.store.open_task_id(), job_id)
        self.assertEqual(len(self.store.records()), 2)

    def test_transient_disconnect_and_keepalive_do_not_close(self) -> None:
        self.observe(PrinterState.PRINTING)
        job_id = self.store.open_task_id()
        self.observe(PrinterState.IDLE)
        self.observe(PrinterState.CLOSED)
        self.observe(PrinterState.IDLE, confirmed=False)
        self.observe(PrinterState.IDLE)
        self.assertEqual(self.store.open_task_id(), job_id)
        self.observe(PrinterState.IDLE)
        self.assertIsNone(self.store.open_task_id())

    def test_likely_completed_persists_and_api_reports(self) -> None:
        self.observe(PrinterState.PRINTING, 10000, 5.0)
        self.finish()
        reloaded = HistoryStore(self.path)
        with patch("mariner.server.history.get_history_store", return_value=reloaded):
            result = flask_app.test_client().get("/api/print_history")
        self.assertEqual(result.status_code, 200)
        jobs = (result.get_json() or {})["jobs"]
        self.assertEqual(jobs[0]["outcome"], "likely_completed")
        self.assertEqual(jobs[0]["filename"], "model.ctb")
        self.assertGreaterEqual(jobs[0]["ended_at"], jobs[0]["started_at"])

    def test_explicit_cancel_overrides_final_layer_estimate(self) -> None:
        self.observe(PrinterState.PRINTING, 10000, 5.0)
        self.store.mark_cancel_requested()
        self.finish()
        with patch("mariner.server.history.get_history_store", return_value=self.store):
            result = flask_app.test_client().get("/api/print_history")
        self.assertEqual((result.get_json() or {})["jobs"][0]["outcome"], "cancelled")

    def test_disconnected_status_does_not_read_filename(self) -> None:
        with patch("mariner.server.history.ChiTuPrinter") as constructor:
            constructor._session_lock.acquire.return_value = True
            printer = constructor.return_value.__enter__.return_value
            printer.get_print_status.return_value = PrintStatus(PrinterState.CLOSED)
            self.monitor.poll_once()
            printer.get_print_status.assert_called_once()
            printer.get_selected_file.assert_not_called()

    def test_background_poll_skips_busy_uart(self) -> None:
        with patch("mariner.server.history.ChiTuPrinter") as constructor:
            constructor._session_lock.acquire.return_value = False
            self.monitor.poll_once()
            constructor.assert_not_called()
