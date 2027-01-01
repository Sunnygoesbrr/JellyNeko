"""Minimaler Discord-RPC-Client über die lokale Pipe (\\\\.\\pipe\\discord-ipc-N).

Discord-Protokoll: Jede Nachricht = 8 Byte Kopf (Opcode, Länge, little endian) + JSON.
Opcode 0 = Handshake, 1 = normale Nachricht, 2 = Verbindung zu.

Auf eine Antwort wird höchstens READ_TIMEOUT Sekunden gewartet. Ein eingefrorenes Discord würde
sonst die ganze Hauptschleife mit anhalten (die Pipe selbst kennt keine Zeitgrenze).
"""

import ctypes
import json
import msvcrt
import os
import struct
import time
import uuid
from ctypes import wintypes

OP_HANDSHAKE, OP_FRAME, OP_CLOSE = 0, 1, 2
READ_TIMEOUT = 5.0   # Sekunden; Discord antwortet normalerweise in wenigen Millisekunden

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.PeekNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                               ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
_k32.PeekNamedPipe.restype = wintypes.BOOL


class DiscordError(Exception):
    pass


class DiscordIPC:
    def __init__(self, client_id: str) -> None:
        self.client_id = str(client_id)
        self._pipe = None
        self.user: str | None = None  # Discord-Name nach erfolgreichem Verbinden

    @property
    def connected(self) -> bool:
        return self._pipe is not None

    def connect(self) -> None:
        for i in range(10):
            try:
                self._pipe = open(rf"\\.\pipe\discord-ipc-{i}", "r+b", buffering=0)
                break
            except OSError:
                continue
        else:
            raise DiscordError("Discord is not running (no IPC pipe found)")

        try:
            self._send(OP_HANDSHAKE, {"v": 1, "client_id": self.client_id})
            op, data = self._recv()
        except DiscordError:
            self.close()
            raise
        if op == OP_CLOSE or data.get("evt") != "READY":
            self.close()
            raise DiscordError(f"Discord rejected the application ID: {data.get('message', data)}")
        user = (data.get("data") or {}).get("user") or {}
        self.user = user.get("global_name") or user.get("username")

    def set_activity(self, activity: dict | None) -> None:
        """Aktivität setzen. None = Aktivität entfernen."""
        if not self._pipe:
            self.connect()
        self._send(OP_FRAME, {
            "cmd": "SET_ACTIVITY",
            "args": {"pid": os.getpid(), "activity": activity},
            "nonce": str(uuid.uuid4()),
        })
        _, data = self._recv()
        if data.get("evt") == "ERROR":
            # Nur die erste Zeile: Discords Netzwerkfehler (z. B. direkt nach dem Standby) hängen
            # noch einen mehrzeiligen Browser-Hinweis an, der nichts erklärt.
            lines = str((data.get("data") or {}).get("message") or "").strip().splitlines()
            raise DiscordError(lines[0] if lines else "unknown error")

    def close(self) -> None:
        if self._pipe:
            try:
                self._pipe.close()
            except OSError:
                pass
        self._pipe = None

    # ---------- intern ----------

    def _send(self, op: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            self._pipe.write(struct.pack("<II", op, len(body)) + body)
        except (OSError, AttributeError) as exc:
            self.close()
            raise DiscordError(f"Lost connection to Discord: {exc}") from exc

    def _recv(self) -> tuple[int, dict]:
        deadline = time.monotonic() + READ_TIMEOUT   # gilt für die ganze Nachricht (Kopf + Inhalt)
        try:
            header = self._read(8, deadline)
            op, length = struct.unpack("<II", header)
            return op, json.loads(self._read(length, deadline).decode("utf-8"))
        except TimeoutError:   # vor OSError abfangen – TimeoutError ist eine Unterart davon
            self.close()
            raise DiscordError(f"Discord is not responding (for {READ_TIMEOUT:g} s) – retrying shortly") from None
        except (OSError, ValueError, struct.error, AttributeError) as exc:
            self.close()
            raise DiscordError(f"Lost connection to Discord: {exc}") from exc

    def _read(self, size: int, deadline: float) -> bytes:
        data = b""
        while len(data) < size:
            self._wait_for_data(deadline)
            chunk = self._pipe.read(size - len(data))
            if not chunk:
                raise OSError("Pipe closed")
            data += chunk
        return data

    def _wait_for_data(self, deadline: float) -> None:
        """Erst lesen, wenn Discord etwas geschickt hat (read() würde sonst ewig warten)."""
        handle = msvcrt.get_osfhandle(self._pipe.fileno())
        available = wintypes.DWORD()
        while True:
            if not _k32.PeekNamedPipe(handle, None, 0, None, ctypes.byref(available), None):
                raise OSError("Pipe closed")
            if available.value:
                return
            if time.monotonic() >= deadline:
                raise TimeoutError
            time.sleep(0.01)
