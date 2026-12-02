import asyncio
import logging
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from desk_light import diagnostics, jjz, paths, settings
from desk_light.commands import local_json, ollama_chat_url
from desk_light.rules import Config
from desk_light.runtime import BackgroundLoop
from try_jjz_direct import authorize


class LocalBackendTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_bundled_app_uses_user_data_and_restarts_the_executable(self):
        executable = self.root / "Program Files" / "DeskLight.exe"
        with (
            patch.dict(os.environ, {"LOCALAPPDATA": str(self.root)}, clear=True),
            patch.object(sys, "frozen", True, create=True),
            patch.object(sys, "executable", str(executable)),
        ):
            self.assertEqual(paths.data_directory(), self.root / "DeskLight")
            self.assertEqual(paths.autostart_arguments(), [str(executable), "--minimized"])
            override = self.root / "other profile"
            os.environ["DESKLIGHT_DATA_DIR"] = str(override)
            self.assertEqual(paths.data_directory(), override)
            settings_path = override / "desk-light-settings.json"
            settings.save(Config(), settings_path)
            self.assertEqual(settings.load(settings_path), Config())

    def test_first_time_authorization_still_uses_mihome_cache_and_encrypts_the_key(self):
        cache = self.root / "MiHome-Windows" / "devices_cache.json"
        cache.parent.mkdir()
        cache.write_text('{"devices":[{"model":"jjz.light.wy0a01","did":"synthetic-device"}]}', encoding="utf-8")
        key_file = self.root / "DeskLight" / "jjz-ble-authorization.dpapi"
        api = Mock(session=MagicMock(), api_base_url="https://example.invalid")
        api._request.return_value = {"gatt_ltmk": "00" * 32}
        with (
            patch.dict(os.environ, {"LOCALAPPDATA": str(self.root)}),
            patch("try_jjz_direct.KEYFILE", key_file),
            patch("mijiaAPI.mijiaAPI", return_value=api),
            patch("try_jjz_direct.win32crypt.CryptProtectData", return_value=b"encrypted") as encrypt,
            patch("builtins.print"),
        ):
            self.assertEqual(authorize(), bytes(32))
        api._request.assert_called_once_with("/v2/blemesh/query_dev", {"did": "synthetic-device"}, refresh_token=False)
        encrypt.assert_called_once()
        self.assertEqual(key_file.read_bytes(), b"encrypted")

    def test_first_time_authorization_explains_missing_requirements(self):
        with patch.dict(sys.modules, {"mijiaAPI": None}):
            with self.assertRaisesRegex(RuntimeError, "desk-light-requirements-auth.txt"):
                authorize()
        with patch.dict(os.environ, {"LOCALAPPDATA": str(self.root)}):
            with self.assertRaisesRegex(RuntimeError, "米家 Windows 客户端"):
                authorize()

    def test_recognizer_loads_once_while_recording_and_transcription_waits_for_it(self):
        from desk_light import voice
        loads = []

        def slow_load(**_options):
            loads.append(threading.current_thread().name)
            time.sleep(0.2)
            return Mock()

        listener = voice.VoiceInput()
        with (
            patch.object(voice.VoiceInput, "_model_paths", return_value=(Path("m.onnx"), Path("t.txt"))),
            patch.object(voice.sherpa_onnx.OfflineRecognizer, "from_sense_voice", side_effect=slow_load),
        ):
            workers = [threading.Thread(target=listener.prepare) for _ in range(3)]
            for worker in workers:
                worker.start()
            recognizer = listener.prepare()
            for worker in workers:
                worker.join()
        self.assertEqual(len(loads), 1)
        self.assertIs(listener.recognizer, recognizer)

    def test_window_import_defers_network_client_until_first_request(self):
        probe = "import sys, desk_light.desktop; print('requests' in sys.modules)"
        result = subprocess.run([sys.executable, "-B", "-c", probe], capture_output=True, text=True,
                                cwd=Path(__file__).resolve().parent, timeout=60)
        self.assertEqual(result.stdout.strip(), "False", result.stderr)

    def test_ollama_endpoint_stays_local_and_reports_missing_model(self):
        with patch.dict(os.environ, {"DESKLIGHT_OLLAMA_URL": "http://[::1]:11500/"}):
            self.assertEqual(ollama_chat_url(), "http://[::1]:11500/api/chat")
            session = MagicMock()
            response = session.__enter__.return_value.post.return_value
            response.status_code = 404
            with patch("requests.Session", return_value=session):
                with self.assertRaisesRegex(RuntimeError, "找不到模型"):
                    local_json("test-model", "system", "text", {})
            self.assertEqual(session.__enter__.return_value.post.call_args.args[0], "http://[::1]:11500/api/chat")
        for endpoint in ("http://example.com:11434", "http://user@localhost:11434", "http://localhost:99999"):
            with self.subTest(endpoint=endpoint), patch.dict(os.environ, {"DESKLIGHT_OLLAMA_URL": endpoint}):
                with self.assertRaises(ValueError):
                    ollama_chat_url()

    def test_local_diagnostics_roll_over_and_never_write_error_text(self):
        logger = logging.Logger("test-desk-light-diagnostics")
        with (
            patch.object(diagnostics, "_logger", logger),
            patch.object(diagnostics, "_MAX_BYTES", 150),
            patch.dict(os.environ, {"DESKLIGHT_DISABLE_DIAGNOSTICS": "0"}),
        ):
            diagnostics.start_diagnostics(self.root)
            for handler in logger.handlers:
                self.addCleanup(handler.close)
            for _ in range(12):
                diagnostics.record("bluetooth_failed", ValueError("private input and address"))
        logs = sorted((self.root / "logs").glob("desk-light.log*"))
        self.assertEqual(len(logs), 3)
        for path in logs:
            self.assertLessEqual(path.stat().st_size, 150)
            contents = path.read_text(encoding="utf-8")
            self.assertIn("bluetooth_failed error=ValueError", contents)
            self.assertNotIn("private input", contents)

    def test_diagnostics_prunes_old_files_at_start_and_can_be_disabled(self):
        folder = self.root / "logs"
        folder.mkdir()
        old_log = folder / "desk-light.log.1"
        old_log.write_text("old", encoding="utf-8")
        old_timestamp = time.time() - 15 * 24 * 60 * 60
        os.utime(old_log, (old_timestamp, old_timestamp))
        logger = logging.Logger("test-desk-light-retention")
        with patch.object(diagnostics, "_logger", logger):
            with patch.dict(os.environ, {"DESKLIGHT_DISABLE_DIAGNOSTICS": "1"}):
                diagnostics.start_diagnostics(self.root)
                self.assertEqual(logger.handlers, [])
            with patch.dict(os.environ, {"DESKLIGHT_DISABLE_DIAGNOSTICS": "0"}):
                diagnostics.start_diagnostics(self.root)
                for handler in logger.handlers:
                    self.addCleanup(handler.close)
            self.assertFalse(old_log.exists())

    def test_closing_worker_cancels_pending_coroutines(self):
        worker = BackgroundLoop()
        started, stopped = threading.Event(), threading.Event()

        async def wait():
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        task = worker.submit(wait())
        try:
            self.assertTrue(started.wait(timeout=1))
        finally:
            worker.close()
        self.assertTrue(stopped.is_set())
        self.assertTrue(task.cancelled())

    def test_unfinished_blocking_work_does_not_hold_the_process_open(self):
        program = """
import threading
from desk_light.runtime import BackgroundLoop, run_blocking

def block():
    started.set()
    threading.Event().wait(30)

started = threading.Event()
worker = BackgroundLoop()
task = worker.submit(run_blocking(block))
assert started.wait(timeout=3)
worker.close()
assert task.cancelled()
"""
        completed = subprocess.run(
            [sys.executable, "-B", "-c", program],
            cwd=paths.SOURCE_DIR, capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)


class DeviceSelectionTest(unittest.IsolatedAsyncioTestCase):
    async def test_multiple_matching_devices_require_local_selection(self):
        device = SimpleNamespace(address="00:00:00:AA:BB:CC", name=jjz.MODEL)
        other = SimpleNamespace(address="00:00:00:AA:BB:DD", name=jjz.MODEL)
        advertisement = SimpleNamespace(local_name=None)
        with tempfile.TemporaryDirectory() as directory:
            selector = Path(directory) / "jjz-ble-device.txt"
            with (
                patch.object(jjz, "DEVICE_FILE", selector),
                patch.object(jjz.BleakScanner, "discover", new_callable=AsyncMock) as scan,
                patch.object(jjz.BleakScanner, "find_device_by_filter", new_callable=AsyncMock) as find,
            ):
                scan.return_value = {device.address: (device, advertisement), other.address: (other, advertisement)}
                with self.assertRaisesRegex(ValueError, "多盏"):
                    await jjz.find_jjz(timeout=1)
                scan.return_value.pop(other.address)
                self.assertIs(await jjz.find_jjz(timeout=1), device)
                selector.write_text(device.address, encoding="utf-8")
                find.return_value = device
                self.assertIs(await jjz.find_jjz(timeout=1), device)
                predicate = find.await_args.args[0]
                self.assertTrue(predicate(device, advertisement))
                self.assertFalse(predicate(other, advertisement))
