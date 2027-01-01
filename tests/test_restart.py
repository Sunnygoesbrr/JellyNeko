"""The independent PyInstaller instance must unpack into its own directory."""

import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

from jellyneko.app import App, end_process


class RestartTests(unittest.TestCase):
    @patch("jellyneko.app.subprocess.Popen")
    def test_frozen_restart_resets_pyinstaller_environment(self, popen):
        app = Mock()
        with patch.object(sys, "frozen", True, create=True):
            App.restart(app)
        args, kwargs = popen.call_args
        self.assertEqual(args[0][0], sys.executable)
        self.assertIn("--restart-wait", args[0])
        self.assertEqual(kwargs["env"]["PYINSTALLER_RESET_ENVIRONMENT"], "1")
        app.quit.assert_called_once()

    def test_stuck_thread_cannot_keep_jellyneko_running(self):
        release = threading.Event()
        self.addCleanup(release.set)
        threading.Thread(target=release.wait).start()
        with patch("jellyneko.app.os._exit") as leave, patch("jellyneko.app.logging.shutdown"):
            started = time.monotonic()
            end_process(wait=0.2)
        leave.assert_called_once_with(0)
        self.assertLess(time.monotonic() - started, 3)
