"""Run tests, build JellyNeko.exe, and create a clean distributable ZIP.

Run with .venv\\Scripts\\python.exe build.py. The ZIP file is created in dist.
In the author's project folder it goes to Release instead, next to a test installation whose
personal settings, backups, logs, and cache are left alone.
"""

import shutil
import sys
import unittest
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import PyInstaller.__main__

from jellyneko.icon import save_ico

SOURCE = Path(__file__).resolve().parent
PROJECT = SOURCE.parents[2] if len(SOURCE.parents) > 2 and SOURCE.parents[1].name == "Work" else None
RELEASE = PROJECT / "Release" if PROJECT else SOURCE / "dist"
TARGET = RELEASE / "JellyNeko"
WORK = SOURCE / "build"
ICON = WORK / "jellyneko.ico"

tests = unittest.defaultTestLoader.discover(str(SOURCE / "tests"), top_level_dir=str(SOURCE))
if not unittest.TextTestRunner(verbosity=1).run(tests).wasSuccessful():
    sys.exit("\nTests failed; nothing was built.")

WORK.mkdir(exist_ok=True)
save_ico(str(ICON))

PyInstaller.__main__.run([
    str(SOURCE / "main.py"),
    "--name", "JellyNeko",
    "--onefile",
    "--windowed",                      # kein schwarzes Konsolenfenster
    "--icon", str(ICON),
    "--add-data", f"{SOURCE / 'config.example.toml'};.",
    "--distpath", str(WORK / "dist"),
    "--workpath", str(WORK),
    "--specpath", str(WORK),
    "--noconfirm",
    "--clean",
])
public_files = {
    "JellyNeko.exe": WORK / "dist" / "JellyNeko.exe",
    "config.example.toml": SOURCE / "config.example.toml",
    "README.md": SOURCE / "docs" / "GUIDE.md",   # the front page needs its pictures
    "RELEASE_NOTES.md": SOURCE / "RELEASE_NOTES.md",
    "LICENSE.txt": SOURCE / "LICENSE",
}
# The GitHub archive contains only these files, never local credentials or cache.
RELEASE.mkdir(parents=True, exist_ok=True)
with ZipFile(RELEASE / "JellyNeko-clean.zip", "w", ZIP_DEFLATED) as archive:
    for name, path in public_files.items():
        archive.write(path, name)
print(f"\nBuilt: {RELEASE / 'JellyNeko-clean.zip'}")

if not PROJECT:
    sys.exit()

# Only replace the program and public documentation in the test installation.
TARGET.mkdir(parents=True, exist_ok=True)
try:
    for name, path in public_files.items():
        shutil.copy2(path, TARGET / name)
    print(f"Updated: {TARGET / 'JellyNeko.exe'}")
except PermissionError:
    sys.exit(f"JellyNeko is running, so {TARGET / 'JellyNeko.exe'} was not replaced. Quit it and build again.")
