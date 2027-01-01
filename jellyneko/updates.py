"""Tells the user about a new version on GitHub. Nothing is downloaded or installed.

A new release needs VERSION below and a GitHub release tagged with the same number, for example v1.0.0.
"""

import logging
import re
import threading

import requests

from . import prefs

VERSION = "1.0.0"
REPOSITORY = "Sunnygoesbrr/JellyNeko"
DOWNLOAD_URL = f"https://github.com/{REPOSITORY}/releases/latest"
LATEST_URL = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
RETRY = 3600   # no internet, for example right after Windows started

log = logging.getLogger(__name__)


def parse(version: str) -> tuple[int, ...] | None:
    match = re.fullmatch(r"v?(\d{1,5})\.(\d{1,5})(?:\.(\d{1,5}))?", str(version).strip())
    return tuple(int(part or 0) for part in match.groups()) if match else None


def newer_version() -> str | None:
    """Number of the newest release, "" if this is the newest, None if GitHub's answer does not tell.

    Raises requests.RequestException or ValueError.
    """
    response = requests.get(LATEST_URL, timeout=10, headers={
        "Accept": "application/vnd.github+json", "User-Agent": f"JellyNeko/{VERSION}"})
    if response.status_code == 404:   # nothing published yet
        return None
    response.raise_for_status()
    data = response.json()
    latest = parse(data.get("tag_name", "")) if isinstance(data, dict) else None
    if latest is None:
        return None
    return ".".join(map(str, latest)) if latest > parse(VERSION) else ""


class UpdateCheck(threading.Thread):
    """Asks GitHub once when JellyNeko starts. `found` is called in this thread with
    the newer version, or "" if this is the newest one."""

    def __init__(self, found) -> None:
        super().__init__(daemon=True, name="updates")
        self.found = found
        self._wake = threading.Event()

    def run(self) -> None:
        while True:
            self._wake.wait(self.check())
            self._wake.clear()

    def check(self) -> float | None:
        """One check; returns the seconds until the next try, or None if none is needed."""
        if prefs.get("check_updates", True) is False:
            return None
        try:
            version = newer_version()
        except (requests.RequestException, ValueError) as exc:
            log.info("Could not check for a new version: %s", type(exc).__name__)
            return RETRY
        if version is not None:
            self.found(version)
        return None

    def wake(self) -> None:
        """Check again, for example after the setting was turned on."""
        self._wake.set()
