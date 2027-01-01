"""The independent PyInstaller instance must unpack into its own directory."""

import sys
import unittest
from unittest.mock import Mock, patch

from jellyneko.app import App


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
