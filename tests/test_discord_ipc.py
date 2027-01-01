"""Discord-Verbindung: Zeitgrenze bei eingefrorenem Discord, normale Antworten, Fehlermeldungen.

Statt Discord gibt es eine eigene Test-Pipe (\\\\.\\pipe\\jellyneko-test-…), die genauso funktioniert.
"""

import _winapi
import json
import os
import struct
import threading
import time
import unittest
from unittest import mock

from jellyneko import discord_ipc
from jellyneko.discord_ipc import DiscordError, DiscordIPC


def frame(op: int, payload: dict) -> bytes:
    body = json.dumps(payload).encode("utf-8")
    return struct.pack("<II", op, len(body)) + body


class PipeTest(unittest.TestCase):
    def setUp(self) -> None:
        name = rf"\\.\pipe\jellyneko-test-{os.getpid()}-{id(self)}"
        self.server = _winapi.CreateNamedPipe(name, _winapi.PIPE_ACCESS_DUPLEX, _winapi.PIPE_WAIT,
                                              1, 65536, 65536, 0, _winapi.NULL)
        self.ipc = DiscordIPC("1")
        self.ipc._pipe = open(name, "r+b", buffering=0)   # wie connect(), nur zur Test-Pipe
        self.addCleanup(self.ipc.close)
        patch = mock.patch.object(discord_ipc, "READ_TIMEOUT", 0.3)
        patch.start()
        self.addCleanup(patch.stop)

    def tearDown(self) -> None:
        if self.server:
            _winapi.CloseHandle(self.server)

    def reply(self, data: bytes, after: float = 0.0) -> None:
        def send():
            time.sleep(after)
            _winapi.WriteFile(self.server, data)
        threading.Thread(target=send, daemon=True).start()

    def test_eingefrorenes_discord_haelt_nicht_ewig_an(self):
        start = time.monotonic()
        with self.assertRaisesRegex(DiscordError, "not responding"):
            self.ipc._recv()                       # Discord schickt nie etwas
        self.assertLess(time.monotonic() - start, 2)
        self.assertFalse(self.ipc.connected, "Verbindung muss danach zu sein -> nächste Runde verbindet neu")

    def test_normale_antwort(self):
        self.reply(frame(1, {"evt": None, "cmd": "SET_ACTIVITY"}))
        self.assertEqual(self.ipc._recv(), (1, {"evt": None, "cmd": "SET_ACTIVITY"}))

    def test_antwort_kommt_verzoegert_und_in_teilen(self):
        data = frame(1, {"evt": "READY"})
        self.reply(data[:5], after=0.05)
        self.reply(data[5:], after=0.15)
        self.assertEqual(self.ipc._recv(), (1, {"evt": "READY"}))

    def test_discord_beendet(self):
        _winapi.CloseHandle(self.server)
        self.server = None
        start = time.monotonic()
        with self.assertRaisesRegex(DiscordError, "Lost connection to Discord"):
            self.ipc._recv()
        self.assertLess(time.monotonic() - start, 0.2, "geschlossene Pipe sofort erkennen, nicht erst nach der Zeitgrenze")

    def test_fehlermeldung_nur_erste_zeile(self):
        self.reply(frame(1, {"evt": "ERROR", "data": {
            "message": "Request has been terminated\nPossible causes: the network is offline, Origin is not allowed"}}))
        with self.assertRaises(DiscordError) as error:
            self.ipc.set_activity({"details": "Test"})
        self.assertEqual(str(error.exception), "Request has been terminated")


if __name__ == "__main__":
    unittest.main()
