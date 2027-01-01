"""Removes JellyNeko's own old temporary folders.

JellyNeko.exe unpacks itself into a folder named _MEI… in the Windows temporary folder (about 40 MB) and removes it
when it quits. If it was ended the hard way, for example by a power cut, the folder stays. Other programs use the same
kind of folder, so only folders that contain JellyNeko's own settings template are touched.
"""

import logging
import shutil
import sys
import time
from pathlib import Path

log = logging.getLogger(__name__)
MIN_AGE = 120   # seconds; a second JellyNeko may be starting right now


def _is_ours(folder: Path) -> bool:
    try:
        with open(folder / "config.example.toml", encoding="utf-8", errors="replace") as file:
            return "jellyneko" in file.read(2000).casefold()
    except OSError:
        return False


def remove(current: Path) -> int:
    """Delete old folders beside `current` (the one in use). Returns how many were removed."""
    count = 0
    for folder in current.parent.glob("_MEI*"):
        try:
            if (folder == current or folder.is_symlink() or folder.is_junction() or not folder.is_dir()
                    or time.time() - folder.stat().st_mtime < MIN_AGE or not _is_ours(folder)):
                continue
            for library in folder.glob("python*.dll"):
                library.unlink()   # fails while a program still uses the folder
            # The template goes last: if something cannot be deleted now, the folder is recognized next time.
            for item in folder.iterdir():
                if item.name != "config.example.toml":
                    shutil.rmtree(item) if item.is_dir() else item.unlink()
            shutil.rmtree(folder)
            count += 1
        except OSError:
            continue
    return count


def clean() -> None:
    """For the .exe only; runs in the background."""
    unpacked = getattr(sys, "_MEIPASS", None)
    if not unpacked or not Path(unpacked).name.startswith("_MEI"):
        return
    if count := remove(Path(unpacked)):
        log.info("Removed %d old temporary folder%s.", count, "" if count == 1 else "s")
