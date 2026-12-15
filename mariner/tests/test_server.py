import hashlib
import io
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest
from typing import Any
from unittest.mock import patch, ANY, Mock

from flask.testing import FlaskClient
from freezegun import freeze_time
from pyfakefs.fake_filesystem import FakeFilesystem
from pyexpect import expect
from pyfakefs.fake_filesystem_unittest import TestCase
from werkzeug.datastructures import FileStorage

from mariner import config
from mariner.config import _get_config
from mariner.exceptions import UnexpectedPrinterResponse
from mariner.file_formats.utils import get_file_format
from mariner.printer import (
    ChiTuPrinter,
    PrinterState,
    PrintStatus,
)
from mariner.server.api import _estimate_print_layer, reset_progress_tracking
from mariner.server.app import app
from mariner.server.utils import (
    read_cached_preview,
    read_cached_sliced_model_file,
    read_sliced_model_file,
)


class ReadCacheTest(unittest.TestCase):
    """Uses real files: the cache is keyed on what the filesystem reports."""

    def setUp(self) -> None:
        self.fixtures = (
            pathlib.Path(__file__).parent.parent.absolute() / "file_formats" / "tests"
        )
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = pathlib.Path(directory.name) / "model.ctb"

    def test_replacing_a_file_under_the_same_name(self) -> None:
        shutil.copy(self.fixtures / "bolts.ctb", self.path)
        expect(read_cached_sliced_model_file(self.path).layer_count).to_equal(110)
        old_preview = read_cached_preview(self.path)

        os.remove(self.path)
        shutil.copy(self.fixtures / "bracket.ctb", self.path)
        expect(read_cached_sliced_model_file(self.path).layer_count).to_equal(220)
        self.assertNotEqual(read_cached_preview(self.path), old_preview)

    def test_an_unchanged_file_is_read_once(self) -> None:
        shutil.copy(self.fixtures / "bolts.ctb", self.path)
        with patch(
            "mariner.server.utils.get_file_format", wraps=get_file_format
        ) as get_file_format_mock:
            read_cached_sliced_model_file(self.path)
            read_cached_sliced_model_file(self.path)
        expect(get_file_format_mock.call_count).to_equal(1)


class MarinerServerTest(TestCase):
    ctb_file_contents: bytes
    fork_file_contents: bytes
    client: FlaskClient
    fs: FakeFilesystem
    printer_mock: Any
    printer_patcher: Any

    def setUp(self) -> None:
        path = (
            pathlib.Path(__file__).parent.parent.absolute()
            / "file_formats"
            / "tests"
            / "stairs.ctb"
        )
        with open(path, "rb") as file:
            self.ctb_file_contents = file.read()

        forkpath = (
            pathlib.Path(__file__)
            .parent.parent.absolute()
            .joinpath("file_formats", "tests", "._stairs.ctb")
        )
        with open(forkpath, "rb") as forkfile:
            self.fork_file_contents = forkfile.read()

        _get_config.cache_clear()
        self.setUpPyfakefs(
            additional_skip_names=["importlib.metadata"],
        )
        self.fs.create_file(
            "/mnt/usb_share/foobar.ctb", contents=self.ctb_file_contents
        )
        self.fs.create_file(
            "/mnt/usb_share/._foobar.ctb", contents=self.fork_file_contents
        )

        self.client = app.test_client()
        app.config["WTF_CSRF_ENABLED"] = False

        self.printer_mock = Mock(spec=ChiTuPrinter)
        self.printer_patcher = patch("mariner.server.api.ChiTuPrinter")
        printer_constructor_mock = self.printer_patcher.start()
        printer_constructor_mock.return_value = self.printer_mock
        self.printer_mock.__enter__ = Mock(return_value=self.printer_mock)
        self.printer_mock.__exit__ = Mock(return_value=None)

        # this is so we don't try caching the values returned by this function during
        # tests. this is important because during tests this function returns a Mock,
        # which pickle cannot serialize.
        self._read_ctb_file_patcher = patch(
            "mariner.server.api.read_cached_sliced_model_file",
            side_effect=read_sliced_model_file,
        )
        self._read_ctb_file_patcher.start()
        reset_progress_tracking()

    def tearDown(self) -> None:
        self.printer_patcher.stop()
        reset_progress_tracking()

    @patch("mariner.server.api.subprocess.run")
    def test_host_shutdown(self, run: Mock) -> None:
        response = self.client.post("/api/host/shutdown")
        self.assertEqual(response.status_code, 200)
        run.assert_called_once_with(
            ["shutdown", "-h", "now"], check=True, timeout=10, capture_output=True
        )

    @patch("mariner.server.api.subprocess.run")
    def test_host_reboot_permission_error(self, run: Mock) -> None:
        run.side_effect = subprocess.CalledProcessError(1, ["reboot"])
        response = self.client.post("/api/host/reboot")
        self.assertEqual(response.status_code, 503)
        self.assertFalse(response.get_json()["success"])

    def test_print_status_while_printing(self) -> None:
        self.printer_mock.get_selected_file.return_value = "foobar.ctb"
        self.printer_mock.get_print_status.return_value = PrintStatus(
            state=PrinterState.PRINTING,
            current_byte=256537,
            total_bytes=832745,
        )
        response = self.client.get("/api/print_status")
        expect(response.get_json()).to_equal(
            {
                "state": "PRINTING",
                "selected_file": "foobar.ctb",
                "progress": 32.25,
                "layer_count": 400,
                "current_layer": 130,
                "print_time_secs": 5621,
                "time_left_secs": 3808,
            }
        )

    def test_print_status_when_paused(self) -> None:
        self.printer_mock.get_selected_file.return_value = "foobar.ctb"
        self.printer_mock.get_print_status.return_value = PrintStatus(
            state=PrinterState.PAUSED,
            current_byte=256537,
            total_bytes=832745,
        )
        response = self.client.get("/api/print_status")
        expect(response.get_json()).to_equal(
            {
                "state": "PAUSED",
                "selected_file": "foobar.ctb",
                "progress": 32.25,
                "layer_count": 400,
                "current_layer": 130,
                "print_time_secs": 5621,
                "time_left_secs": 3808,
            }
        )

    def test_print_status_while_starting_print(self) -> None:
        self.printer_mock.get_selected_file.return_value = "foobar.ctb"
        self.printer_mock.get_print_status.return_value = PrintStatus(
            state=PrinterState.STARTING_PRINT,
            current_byte=0,
            total_bytes=832745,
        )
        response = self.client.get("/api/print_status")
        expect(response.get_json()).to_equal(
            {
                "state": "STARTING_PRINT",
                "selected_file": "foobar.ctb",
                "progress": 0.0,
                "layer_count": 400,
                "current_layer": 1,
                "print_time_secs": 5621,
                "time_left_secs": 5621,
            }
        )

    def _poll_layer(
        self,
        z_pos_mm: float,
        state: PrinterState = PrinterState.PRINTING,
        current_byte: int = 256537,
    ) -> int:
        """Poll once and return the layer shown. foobar.ctb: 400 layers of 0.05mm."""
        self.printer_mock.get_selected_file.return_value = "foobar.ctb"
        self.printer_mock.get_print_status.return_value = PrintStatus(
            state=state,
            current_byte=current_byte,
            total_bytes=832745,
            z_pos_mm=z_pos_mm,
        )
        return self.client.get("/api/print_status").get_json()["current_layer"]

    def test_print_status_follows_z(self) -> None:
        with freeze_time("2026-01-01") as clock:
            expect(self._poll_layer(0.50)).to_equal(10)
            clock.tick(5)
            expect(self._poll_layer(0.55)).to_equal(11)
            # Between layers Z is not a whole number of layers: hold.
            clock.tick(5)
            expect(self._poll_layer(3.02)).to_equal(11)
            clock.tick(5)
            expect(self._poll_layer(0.65)).to_equal(13)

    def test_print_status_ignores_a_lift_that_looks_like_a_layer(self) -> None:
        with freeze_time("2026-01-01") as clock:
            expect(self._poll_layer(0.50)).to_equal(10)
            # An 8mm lift from layer 10 stops exactly where layer 170 would be.
            clock.tick(5)
            expect(self._poll_layer(8.50)).to_equal(10)
            clock.tick(5)
            expect(self._poll_layer(0.55)).to_equal(11)

    def test_print_status_ignores_a_lift_on_the_first_poll(self) -> None:
        # The file has only been read up to layer 130, so this can't be 170.
        expect(self._poll_layer(8.50)).to_equal(130)
        expect(self._poll_layer(0.50)).to_equal(10)

    def test_print_status_recovers_from_a_layer_that_was_too_high(self) -> None:
        with freeze_time("2026-01-01") as clock:
            # A 3mm lift from layer 10, within what has been read already.
            expect(self._poll_layer(3.50)).to_equal(70)
            clock.tick(5)
            expect(self._poll_layer(0.55)).to_equal(11)
            clock.tick(5)
            expect(self._poll_layer(0.60)).to_equal(12)

    def test_pause_and_resume_hold_layer_until_plate_returns(self) -> None:
        with freeze_time("2026-01-01") as clock:
            expect(self._poll_layer(0.50)).to_equal(10)
            clock.tick(5)
            expect(self._poll_layer(5.50, PrinterState.PAUSED)).to_equal(10)
            clock.tick(600)
            expect(self._poll_layer(5.50, PrinterState.PAUSED)).to_equal(10)
            clock.tick(600)
            # No pause duration may be counted as printing time.
            expect(self._poll_layer(5.50)).to_equal(10)
            clock.tick(5)
            expect(self._poll_layer(3.55)).to_equal(10)
            clock.tick(5)
            expect(self._poll_layer(0.55)).to_equal(11)
            clock.tick(5)
            expect(self._poll_layer(0.60)).to_equal(12)

    def test_saturn_parked_position_cannot_become_layer_1260(self) -> None:
        # A synthetic 2000-layer model, 0.05mm per layer.
        # Firmware byte read-ahead could allow a 63mm park to look like 1260.
        def poll(z: float, state: PrinterState) -> int:
            return _estimate_print_layer(
                PrintStatus(state=state, total_bytes=1000000, z_pos_mm=z),
                "test.ctb",
                0.05,
                2000,
                1500,
            )[0]

        with freeze_time("2026-01-01") as clock:
            expect(poll(0.50, PrinterState.PRINTING)).to_equal(10)
            clock.tick(5)
            expect(poll(63.0, PrinterState.PAUSED)).to_equal(10)
            clock.tick(600)
            expect(poll(63.0, PrinterState.PRINTING)).to_equal(10)
            clock.tick(45)
            expect(poll(63.0, PrinterState.PRINTING)).to_equal(10)
            clock.tick(5)
            expect(poll(0.55, PrinterState.PRINTING)).to_equal(11)

    def test_pause_without_previous_z_uses_byte_estimate(self) -> None:
        # Attaching to an already paused print cannot yield actual exposure Z.
        expect(self._poll_layer(5.50, PrinterState.PAUSED)).to_equal(130)
        expect(self._poll_layer(8.50, PrinterState.PAUSED)).to_equal(130)

    def test_resume_can_correct_pre_pause_layer_overestimate(self) -> None:
        with freeze_time("2026-01-01") as clock:
            expect(self._poll_layer(3.50)).to_equal(70)
            clock.tick(5)
            expect(self._poll_layer(15.0, PrinterState.PAUSED)).to_equal(70)
            clock.tick(600)
            expect(self._poll_layer(15.0)).to_equal(70)
            clock.tick(5)
            expect(self._poll_layer(0.55)).to_equal(11)

    def test_resume_guard_is_reset_when_print_is_cancelled(self) -> None:
        expect(self._poll_layer(0.50)).to_equal(10)
        expect(self._poll_layer(5.50, PrinterState.PAUSED)).to_equal(10)
        self.printer_mock.get_print_status.return_value = PrintStatus(
            state=PrinterState.IDLE
        )
        self.client.get("/api/print_status")
        expect(self._poll_layer(0.05)).to_equal(1)

    def test_print_status_catches_up_after_a_gap_between_polls(self) -> None:
        with freeze_time("2026-01-01") as clock:
            expect(self._poll_layer(0.50)).to_equal(10)
            clock.tick(600)
            expect(self._poll_layer(5.00)).to_equal(100)

    def test_print_status_ignores_a_lift_past_what_was_read(self) -> None:
        # Readings from a Mars 3: layer 1, then a lift that looks like layer 8.
        with freeze_time("2026-01-01") as clock:
            expect(self._poll_layer(0.05, current_byte=1)).to_equal(1)
            clock.tick(10)
            expect(self._poll_layer(0.403, current_byte=1)).to_equal(1)
            clock.tick(5)
            expect(self._poll_layer(0.10, current_byte=1)).to_equal(2)

    def test_print_status_does_not_hold_a_layer_across_a_long_gap(self) -> None:
        with freeze_time("2026-01-01") as clock:
            expect(self._poll_layer(0.50)).to_equal(10)
            clock.tick(300)
            # Mid-lift, so Z can't tell: the file position says layer 130.
            expect(self._poll_layer(9.02)).to_equal(130)
            clock.tick(5)
            expect(self._poll_layer(6.40)).to_equal(128)

    def test_print_status_starts_over_when_the_same_file_is_reprinted(self) -> None:
        with freeze_time("2026-01-01") as clock:
            expect(self._poll_layer(0.50)).to_equal(10)
            clock.tick(6000)
            expect(self._poll_layer(20.00, current_byte=832745)).to_equal(400)
            self.printer_mock.get_print_status.return_value = PrintStatus(
                state=PrinterState.IDLE
            )
            self.client.get("/api/print_status")
            clock.tick(60)
            expect(self._poll_layer(5.02, current_byte=1)).to_equal(1)
            expect(self._poll_layer(0.05)).to_equal(1)

    def test_print_status_while_idle(self) -> None:
        self.printer_mock.get_selected_file.return_value = "foobar.ctb"
        self.printer_mock.get_print_status.return_value = PrintStatus(
            state=PrinterState.IDLE,
            current_byte=0,
            total_bytes=0,
        )
        response = self.client.get("/api/print_status")
        expect(response.get_json()).to_equal(
            {
                "state": "IDLE",
                "selected_file": "foobar.ctb",
                "progress": 0.0,
            }
        )

    def test_print_status_returns_closed_when_printer_status_unreadable(self) -> None:
        self.printer_mock.get_print_status.side_effect = UnexpectedPrinterResponse("")
        response = self.client.get("/api/print_status")
        expect(response.status_code).to_equal(200)
        expect(response.get_json()).to_equal(
            {
                "state": "CLOSED",
                "selected_file": "",
                "progress": 0.0,
            }
        )

    def test_list_files(self) -> None:
        self.fs.create_dir("/mnt/usb_share/subdir/")
        with freeze_time("2020-03-15"):
            self.fs.create_file("/mnt/usb_share/a.ctb", contents=self.ctb_file_contents)
        with freeze_time("2020-03-17"):
            self.fs.create_file("/mnt/usb_share/b.ctb", contents=self.ctb_file_contents)
        with freeze_time("2020-03-16"):
            self.fs.create_file(
                "/mnt/usb_share/random_file.txt", contents="dummy content"
            )
        with freeze_time("2021-05-14"):
            self.fs.create_file(
                "/mnt/usb_share/README",
                contents=self.ctb_file_contents,
            )
        with freeze_time("2021-05-15"):
            self.fs.create_file(
                "/mnt/usb_share/case.CtB",
                contents=self.ctb_file_contents,
            )

        response = self.client.get("/api/list_files")
        expect(response.get_json()).to_equal(
            {
                "directories": [{"dirname": "subdir"}],
                "files": [
                    {
                        "filename": "._foobar.ctb",
                        "path": "._foobar.ctb",
                        "can_be_printed": False,
                    },
                    {
                        "filename": "foobar.ctb",
                        "path": "foobar.ctb",
                        "print_time_secs": 5621,
                        "can_be_printed": True,
                    },
                    {
                        "filename": "case.CtB",
                        "path": "case.CtB",
                        "print_time_secs": 5621,
                        "can_be_printed": True,
                    },
                    {
                        "filename": "README",
                        "path": "README",
                        "can_be_printed": False,
                    },
                    {
                        "filename": "b.ctb",
                        "path": "b.ctb",
                        "print_time_secs": 5621,
                        "can_be_printed": True,
                    },
                    {
                        "filename": "random_file.txt",
                        "path": "random_file.txt",
                        "can_be_printed": False,
                    },
                    {
                        "filename": "a.ctb",
                        "path": "a.ctb",
                        "print_time_secs": 5621,
                        "can_be_printed": True,
                    },
                ],
            }
        )

    def test_list_files_under_subdirectory(self) -> None:
        self.fs.create_dir("/mnt/usb_share/foo/bar/subdir/")
        self.fs.create_file(
            "/mnt/usb_share/foo/bar/a.ctb", contents=self.ctb_file_contents
        )
        self.fs.create_file(
            "/mnt/usb_share/foo/bar/b.ctb", contents=self.ctb_file_contents
        )

        response = self.client.get("/api/list_files?path=foo/bar/")
        expect(response.get_json()).to_equal(
            {
                "directories": [{"dirname": "subdir"}],
                "files": [
                    {
                        "filename": "b.ctb",
                        "path": "foo/bar/b.ctb",
                        "print_time_secs": 5621,
                        "can_be_printed": True,
                    },
                    {
                        "filename": "a.ctb",
                        "path": "foo/bar/a.ctb",
                        "print_time_secs": 5621,
                        "can_be_printed": True,
                    },
                ],
            }
        )

    def test_list_files_survives_an_unparseable_file(self) -> None:
        # A file with a supported extension that cannot be parsed (truncated,
        # corrupted in transfer, or an unsupported format variant) must not
        # take down the whole listing.
        self.fs.create_file(
            "/mnt/usb_share/corrupt.ctb", contents="not really a ctb file"
        )
        response = self.client.get("/api/list_files")
        expect(response.status_code).to_equal(200)

        files = {f["filename"]: f for f in response.get_json()["files"]}
        expect("corrupt.ctb" in files).to_equal(True)
        expect(files["corrupt.ctb"]["can_be_printed"]).to_equal(False)
        # The healthy file alongside it is still reported normally.
        expect(files["foobar.ctb"]["can_be_printed"]).to_equal(True)

    def test_list_files_from_invalid_directory(self) -> None:
        response = self.client.get("/api/list_files?path=../foo/")
        expect(response.status_code).to_equal(400)

    def test_command_start_printing(self) -> None:
        response = self.client.post(
            "/api/printer/command/start_print?filename=foobar.ctb"
        )
        expect(response.get_json()).to_equal({"success": True})
        self.printer_mock.start_printing.assert_called_once_with("foobar.ctb")

    def test_command_pause_print(self) -> None:
        response = self.client.post("/api/printer/command/pause_print")
        expect(response.get_json()).to_equal({"success": True})
        self.printer_mock.pause_printing.assert_called_once_with()

    def test_command_resume_print(self) -> None:
        response = self.client.post("/api/printer/command/resume_print")
        expect(response.get_json()).to_equal({"success": True})
        self.printer_mock.resume_printing.assert_called_once_with()

    def test_command_cancel_print(self) -> None:
        response = self.client.post("/api/printer/command/cancel_print")
        expect(response.get_json()).to_equal({"success": True})
        self.printer_mock.stop_printing.assert_called_once_with()

    def test_error_handling_while_stopping_print(self) -> None:
        self.printer_mock.stop_printing.side_effect = UnexpectedPrinterResponse(
            "foobar\r\n"
        )
        response = self.client.post("/api/printer/command/cancel_print")
        expect(response.status_code).to_equal(500)
        expect(response.get_json()).to_equal(
            {
                "title": "Unexpected Printer Response",
                "description": "The printer returned an unexpected response: "
                + "'foobar\\r\\n'",
                "traceback": ANY,
            }
        )
        self.printer_mock.stop_printing.assert_called_once_with()

    def test_command_reboot(self) -> None:
        response = self.client.post("/api/printer/command/reboot")
        expect(response.get_json()).to_equal({"success": True})
        self.printer_mock.reboot.assert_called_once_with()

    def test_file_details(self) -> None:
        response = self.client.get("/api/file_details?filename=foobar.ctb")
        expect(response.get_json()).to_equal(
            {
                "filename": "foobar.ctb",
                "path": "foobar.ctb",
                "bed_size_mm": [68.04, 120.96, 150.0],
                "height_mm": 20.0,
                "layer_count": 400,
                "layer_height_mm": 0.05,
                "resolution": [1440, 2560],
                "print_time_secs": 5621,
            }
        )

    def test_file_details_in_subdirectory(self) -> None:
        self.fs.create_file(
            "/mnt/usb_share/functional/stairs.ctb", contents=self.ctb_file_contents
        )

        response = self.client.get("/api/file_details?filename=functional/stairs.ctb")
        expect(response.get_json()).to_equal(
            {
                "filename": "stairs.ctb",
                "path": "functional/stairs.ctb",
                "bed_size_mm": [68.04, 120.96, 150.0],
                "height_mm": 20.0,
                "layer_count": 400,
                "layer_height_mm": 0.05,
                "resolution": [1440, 2560],
                "print_time_secs": 5621,
            }
        )

    def test_file_details_with_invalid_path(self) -> None:
        response = self.client.get("/api/file_details?filename=../../etc/passwd")
        expect(response.status_code).to_equal(400)

    def test_file_preview(self) -> None:
        response = self.client.get("/api/file_preview?filename=foobar.ctb")
        expect(response.content_type).to_equal("image/png")
        expect(hashlib.md5(response.get_data()).hexdigest()).to_equal(
            "ca98c806d42898ba70626e556f714928"
        )

    def test_file_preview_with_invalid_path(self) -> None:
        response = self.client.get("/api/file_preview?filename=../../etc/passwd")
        expect(response.status_code).to_equal(400)

    def test_upload_file_without_a_file(self) -> None:
        response = self.client.post("/api/upload_file")
        expect(response.status_code).to_equal(400)

    def test_upload_file_with_an_empty_filename(self) -> None:
        data = {"file": (io.BytesIO(b"abcdef"), "")}
        response = self.client.post("/api/upload_file", data=data)
        expect(response.status_code).to_equal(400)

    def test_upload_file_with_an_unsupported_file_extension(self) -> None:
        data = {"file": (io.BytesIO(b"abcdef"), "image.jpg")}
        response = self.client.post("/api/upload_file", data=data)
        expect(response.status_code).to_equal(400)

    def test_upload_file(self) -> None:
        data = {"file": (io.BytesIO(b"abcdef"), "myfile.ctb")}
        with patch.object(FileStorage, "save") as save_file_mock:
            response = self.client.post("/api/upload_file", data=data)
        expect(response.status_code).to_equal(200)
        expect(response.get_json()).to_equal({"success": True})
        save_file_mock.assert_called_once_with(
            str(config.get_files_directory() / "myfile.ctb")
        )

    def test_upload_file_with_upper_case_extension(self) -> None:
        data = {"file": (io.BytesIO(b"abcdef"), "myfile.CtB")}
        with patch.object(FileStorage, "save") as save_file_mock:
            response = self.client.post("/api/upload_file", data=data)
        expect(response.status_code).to_equal(200)
        expect(response.get_json()).to_equal({"success": True})
        save_file_mock.assert_called_once_with(
            str(config.get_files_directory() / "myfile.CtB")
        )

    def test_upload_file_with_sanitized_file(self) -> None:
        data = {"file": (io.BytesIO(b"abcdef"), "../../../etc/passwd.ctb")}
        with patch.object(FileStorage, "save") as save_file_mock:
            response = self.client.post("/api/upload_file", data=data)
        expect(response.status_code).to_equal(200)
        expect(response.get_json()).to_equal({"success": True})
        save_file_mock.assert_called_once_with(
            str(config.get_files_directory() / "etc_passwd.ctb")
        )

    def test_upload_file_to_subdirectory(self) -> None:
        self.fs.create_dir("/mnt/usb_share/uploads/")
        data = {"file": (io.BytesIO(b"abcdef"), "myfile.ctb")}
        with patch.object(FileStorage, "save") as save_file_mock:
            response = self.client.post("/api/upload_file?path=uploads", data=data)
        expect(response.status_code).to_equal(200)
        expect(response.get_json()).to_equal({"success": True})
        save_file_mock.assert_called_once_with(
            str(config.get_files_directory() / "uploads" / "myfile.ctb")
        )

    def test_upload_file_with_invalid_parent_path(self) -> None:
        data = {"file": (io.BytesIO(b"abcdef"), "myfile.ctb")}
        response = self.client.post("/api/upload_file?path=../../etc", data=data)
        expect(response.status_code).to_equal(400)

    def test_upload_file_to_missing_directory(self) -> None:
        data = {"file": (io.BytesIO(b"abcdef"), "myfile.ctb")}
        response = self.client.post("/api/upload_file?path=no_such_dir", data=data)
        expect(response.status_code).to_equal(400)

    def test_delete_file(self) -> None:
        expect(os.path.exists(config.get_files_directory() / "mariner.ctb")).to_equal(
            False
        )
        self.fs.create_file(
            "/mnt/usb_share/mariner.ctb", contents=self.ctb_file_contents
        )
        expect(os.path.exists(config.get_files_directory() / "mariner.ctb")).to_equal(
            True
        )

        response = self.client.post("/api/delete_file?filename=mariner.ctb")
        expect(response.status_code).to_equal(200)
        expect(response.get_json()).to_equal({"success": True})
        expect(os.path.exists(config.get_files_directory() / "mariner.ctb")).to_equal(
            False
        )

    def test_delete_file_that_is_not_file(self) -> None:
        with patch("os.remove") as remove_mock:
            response = self.client.post("/api/delete_file?filename=mariner")
        remove_mock.assert_not_called()
        expect(response.status_code).to_equal(400)

    def test_delete_file_with_invalid_path(self) -> None:
        response = self.client.post("/api/delete_file?filename=../../etc/passwd")
        expect(response.status_code).to_equal(400)

    def test_create_directory(self) -> None:
        response = self.client.post("/api/create_directory?path=.&name=my_project")
        expect(response.status_code).to_equal(200)
        expect(response.get_json()).to_equal({"success": True})
        expect(os.path.isdir(config.get_files_directory() / "my_project")).to_equal(
            True
        )

    def test_create_directory_under_subdirectory(self) -> None:
        self.fs.create_dir("/mnt/usb_share/nested/")
        response = self.client.post("/api/create_directory?path=nested&name=sub")
        expect(response.status_code).to_equal(200)
        expect(os.path.isdir(config.get_files_directory() / "nested" / "sub")).to_equal(
            True
        )

    def test_create_directory_duplicate(self) -> None:
        self.fs.create_dir("/mnt/usb_share/exists/")
        response = self.client.post("/api/create_directory?path=.&name=exists")
        expect(response.status_code).to_equal(400)

    def test_create_directory_invalid_parent_path(self) -> None:
        response = self.client.post("/api/create_directory?path=../etc&name=bad")
        expect(response.status_code).to_equal(400)

    def test_create_directory_missing_name(self) -> None:
        response = self.client.post("/api/create_directory?path=.")
        expect(response.status_code).to_equal(400)

    def test_get_index(self) -> None:
        with patch(
            "mariner.server.render_template", return_value=""
        ) as render_template_mock:
            response = self.client.get("/")
            render_template_mock.assert_called_with(
                "index.html",
                supported_extensions=ANY,
            )
        expect(response.status_code).to_equal(200)

    def test_get_spa_client_route_serves_index(self) -> None:
        with patch(
            "mariner.server.render_template", return_value=""
        ) as render_template_mock:
            response = self.client.get("/files")
            render_template_mock.assert_called_with(
                "index.html",
                supported_extensions=ANY,
            )
        expect(response.status_code).to_equal(200)
