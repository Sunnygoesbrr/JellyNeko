"""JellyNeko (=◕ᆽ◕=) – zeigt in Discord, was du gerade in Jellyfin schaust."""

import logging
import sys
import ctypes

from jellyneko.app import App, already_running, end_process
from jellyneko.backup import finish_pending_data_change, migrate_file_names
from jellyneko.config import APP_DIR
from jellyneko.startcheck import find_problem


def _wait_for_previous_process(pid: int) -> None:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if handle:
        try:
            kernel32.WaitForSingleObject(handle, 30_000)
        finally:
            kernel32.CloseHandle(handle)


def main() -> None:
    if "--restart-wait" in sys.argv:
        position = sys.argv.index("--restart-wait")
        if position + 1 < len(sys.argv):
            try:
                _wait_for_previous_process(int(sys.argv[position + 1]))
            except ValueError:
                pass
    if already_running():  # zweiter Start öffnet nur das Statusfenster der laufenden Instanz
        return
    if problem := find_problem(APP_DIR):
        ctypes.windll.user32.MessageBoxW(None, problem, "JellyNeko", 0x30)   # warning sign, OK
        return
    migrate_file_names(APP_DIR)
    pending_error = finish_pending_data_change(APP_DIR)
    app = App(autostarted="--autostart" in sys.argv)
    if pending_error:
        logging.warning("Reset or restore could not finish: %s", pending_error)
    app.run()
    end_process()


if __name__ == "__main__":
    main()
