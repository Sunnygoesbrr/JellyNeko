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
INTERVAL = 24 * 3600
RETRY = 3600   # no internet, for example right after Windows started

log = logging.getLogger(__name__)


def parse(version: str) -> tuple[int, ...] | None:
    match = re.fullmatch(r"v?(\d{1,5})\.(\d{1,5})(?:\.(\d{1,5}))?", str(version).strip())
    return tuple(int(part or 0) for part in match.groups()) if match else None


def newer_version() -> str | None:
    """Number of the newest release if it is newer than this one. Raises requests.RequestException or ValueError."""
    response = requests.get(LATEST_URL, timeout=10, headers={
        "Accept": "application/vnd.github+json", "User-Agent": f"JellyNeko/{VERSION}"})
    if response.status_code == 404:   # nothing published yet
        return None
    response.raise_for_status()
    data = response.json()
    latest = parse(data.get("tag_name", "")) if isinstance(data, dict) else None
    return ".".join(map(str, latest)) if latest and latest > parse(VERSION) else None


class UpdateCheck(threading.Thread):
    """Asks GitHub at the start and once a day. `found` is called in this thread."""

    def __init__(self, found) -> None:
        super().__init__(daemon=True, name="updates")
        self.found = found
        self._wake = threading.Event()

    def run(self) -> None:
        while True:
            self._wake.wait(self.check())
            self._wake.clear()

    def check(self) -> float:
        """One check; returns the seconds until the next one."""
        if prefs.get("check_updates", True) is False:
            return INTERVAL
        try:
            version = newer_version()
        except (requests.RequestException, ValueError) as exc:
            log.info("Could not check for a new version: %s", type(exc).__name__)
            return RETRY
        if version:
            self.found(version)
        return INTERVAL

    def wake(self) -> None:
        self._wake.set()
