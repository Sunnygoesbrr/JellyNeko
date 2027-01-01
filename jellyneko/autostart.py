"""Start with Windows: one ordinary shortcut in the user's Startup folder, nothing else.

It is off until the user turns it on. The choice is remembered in preferences.json, so sync() can renew the
shortcut after JellyNeko was moved. Turned off in Task Manager counts as the user's choice and is respected.
Earlier versions used a registry entry; sync() removes it.
"""

import ctypes
import logging
import os
import sys
import winreg
from ctypes import wintypes
from pathlib import Path

from . import prefs

log = logging.getLogger(__name__)
SHORTCUT = "JellyNeko.lnk"
ARGUMENT = "--autostart"
OLD_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\StartupFolder"   # Task Manager switch
OLD_NAME = "JellyNeko"


def program() -> tuple[str, str]:
    """(program, arguments) that Windows starts at sign-in."""
    if getattr(sys, "frozen", False):
        return sys.executable, ARGUMENT
    main = Path(__file__).resolve().parent.parent / "main.py"
    return str(Path(sys.executable).with_name("pythonw.exe")), f'"{main}" {ARGUMENT}'


def startup_folder() -> Path:
    path = ctypes.create_unicode_buffer(260)
    if ctypes.windll.shell32.SHGetFolderPathW(None, 7, None, 0, path) != 0:   # 7 = CSIDL_STARTUP
        raise OSError("Windows did not name the Startup folder")
    return Path(path.value)


def is_enabled() -> bool:
    """True only if the shortcut starts exactly this program and is not turned off in Task Manager."""
    return _points_here() and not _disabled_in_task_manager()


def set_enabled(on: bool) -> None:
    prefs.set("autostart", on)
    path = startup_folder() / SHORTCUT
    if on:
        write_shortcut(path, *program())
        _delete_value(APPROVED_KEY, SHORTCUT)   # otherwise an earlier "off" in Task Manager would still count
    elif _points_here() or not _target_exists(path):   # a shortcut of another JellyNeko folder is not ours to delete
        path.unlink(missing_ok=True)
        _delete_value(APPROVED_KEY, SHORTCUT)   # Windows keeps an "off" from Task Manager here; leave nothing behind


def sync() -> None:
    """At startup: make the shortcut match the user's choice. Only for the .exe, never while testing from source."""
    if not getattr(sys, "frozen", False):
        return
    wanted = prefs.get("autostart")
    if wanted is None:
        return   # never asked for: leave Windows alone
    if _delete_value(OLD_RUN_KEY, OLD_NAME):
        log.info("Start with Windows: removed the registry entry of an earlier version.")
    if not wanted:
        return
    if _disabled_in_task_manager():
        prefs.set("autostart", False)
        log.info("Start with Windows was turned off in Task Manager; leaving it off.")
    elif not _points_here():
        set_enabled(True)
        log.info("Start with Windows: shortcut renewed.")


def _points_here() -> bool:
    found = read_shortcut(startup_folder() / SHORTCUT)
    if found is None:
        return False
    target, arguments = program()
    return os.path.normcase(found[0]) == os.path.normcase(target) and found[1] == arguments


def _target_exists(path: Path) -> bool:
    found = read_shortcut(path)
    return found is not None and Path(found[0]).exists()


def _disabled_in_task_manager() -> bool:
    """Task Manager → Startup apps → Disabled: the first byte is odd (02 = on, 03 = off)."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APPROVED_KEY) as key:
            value = winreg.QueryValueEx(key, SHORTCUT)[0]
        return bool(value) and value[0] & 1 == 1
    except OSError:
        return False


def _delete_value(key_path: str, name: str) -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, name)
        return True
    except OSError:
        return False


# ---------- Windows shortcuts (IShellLinkW and IPersistFile) ----------

class _Guid(ctypes.Structure):
    _fields_ = [("data", ctypes.c_ubyte * 16)]


def _guid(text: str) -> _Guid:
    import uuid
    return _Guid((ctypes.c_ubyte * 16)(*uuid.UUID(text).bytes_le))


_SHELL_LINK = _guid("00021401-0000-0000-C000-000000000046")
_I_SHELL_LINK = _guid("000214F9-0000-0000-C000-000000000046")
_I_PERSIST_FILE = _guid("0000010B-0000-0000-C000-000000000046")
# Positions of the functions in the two interfaces
_QUERY, _RELEASE = 0, 2
_GET_PATH, _SET_DIRECTORY, _GET_ARGUMENTS, _SET_ARGUMENTS, _SET_PATH = 3, 9, 10, 11, 20
_LOAD, _SAVE = 5, 6


def _call(pointer, position: int, *arguments) -> int:
    """Call one COM function; arguments are (ctypes type, value) pairs."""
    table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    function = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *(kind for kind, _ in arguments))(table[position])
    return function(pointer, *(value for _, value in arguments))


class _Link:
    """with _Link() as (link, file): both interfaces of one shortcut object."""

    def __enter__(self):
        ole = ctypes.windll.ole32
        self.started = ole.CoInitializeEx(None, 2) >= 0
        self.link, self.file = ctypes.c_void_p(), ctypes.c_void_p()
        _check(ole.CoCreateInstance(ctypes.byref(_SHELL_LINK), None, 1, ctypes.byref(_I_SHELL_LINK), ctypes.byref(self.link)),
               self)
        _check(_call(self.link, _QUERY, (ctypes.c_void_p, ctypes.addressof(_I_PERSIST_FILE)),
                     (ctypes.c_void_p, ctypes.addressof(self.file))), self)
        return self.link, self.file

    def __exit__(self, *_):
        for pointer in (self.file, self.link):
            if pointer:
                _call(pointer, _RELEASE)
        if self.started:
            ctypes.windll.ole32.CoUninitialize()


def _check(result: int, link: _Link | None = None) -> None:
    if result < 0:
        if link is not None:
            link.__exit__()
        raise OSError(f"Windows could not handle the shortcut (error {result & 0xFFFFFFFF:08X})")


def write_shortcut(path: Path, target: str, arguments: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with _Link() as (link, file):
        _check(_call(link, _SET_PATH, (wintypes.LPCWSTR, target)))
        _check(_call(link, _SET_ARGUMENTS, (wintypes.LPCWSTR, arguments)))
        _check(_call(link, _SET_DIRECTORY, (wintypes.LPCWSTR, str(Path(target).parent))))
        _check(_call(file, _SAVE, (wintypes.LPCWSTR, str(path)), (wintypes.BOOL, True)))


def read_shortcut(path: Path) -> tuple[str, str] | None:
    """(program, arguments) or None if there is no readable shortcut."""
    if not path.is_file():
        return None
    target, arguments = ctypes.create_unicode_buffer(1024), ctypes.create_unicode_buffer(1024)
    try:
        with _Link() as (link, file):
            _check(_call(file, _LOAD, (wintypes.LPCWSTR, str(path)), (wintypes.DWORD, 0)))
            _check(_call(link, _GET_PATH, (ctypes.c_void_p, ctypes.addressof(target)), (ctypes.c_int, 1024),
                         (ctypes.c_void_p, None), (wintypes.DWORD, 4)))   # 4 = path as it was saved
            _check(_call(link, _GET_ARGUMENTS, (ctypes.c_void_p, ctypes.addressof(arguments)), (ctypes.c_int, 1024)))
    except OSError:
        return None
    return target.value, arguments.value
