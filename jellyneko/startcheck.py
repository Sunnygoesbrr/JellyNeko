"""Can JellyNeko keep its files where it was started? Checked before anything is written."""

import re
import tempfile
from pathlib import Path

UNPACK = ("JellyNeko was started from inside the ZIP file. Your settings would be lost.\n\n"
          "Right-click the ZIP file, choose Extract All, and start JellyNeko.exe from the new folder.")
NO_ACCESS = ("JellyNeko cannot save its files in this folder:\n{folder}\n\n"
             "Move the JellyNeko folder somewhere else, for example to your Documents, and start it again.")
_ARCHIVE = re.compile(r"\.(zip|7z|rar)|^7z|^rar\$", re.IGNORECASE)   # temporary folders of Windows, 7-Zip and WinRAR


def find_problem(folder: Path, temp: Path | None = None) -> str | None:
    """Message for the user, or None if everything is fine."""
    temp = (temp or Path(tempfile.gettempdir())).resolve()
    folder = folder.resolve()
    if folder.is_relative_to(temp) and any(_ARCHIVE.search(part) for part in folder.relative_to(temp).parts):
        return UNPACK
    try:
        with tempfile.TemporaryFile(dir=folder):
            return None
    except OSError:
        return NO_ACCESS.format(folder=folder)
