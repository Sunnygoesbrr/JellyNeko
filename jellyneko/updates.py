"""Tells the user about a new version on GitHub. Nothing is downloaded or installed.

A new release needs VERSION below and a GitHub release tagged with the same number, for example v1.0.0.
"""

import logging
import re
import threading
import time
from datetime import datetime, timedelta

import requests

from . import prefs

VERSION = "1.0.0"
REPOSITORY = "Sunnygoesbrr/JellyNeko"
DOWNLOAD_URL = f"https://github.com/{REPOSITORY}/releases/latest"
LATEST_URL = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
DAILY_TIME = "15:00"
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


def daily_time() -> str:
    """Time of the daily search from the settings, always as HH:MM."""
    text = str(prefs.get("update_time", DAILY_TIME))
    return text if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", text) else DAILY_TIME


def next_search(now: datetime | None = None) -> float | None:
    """When the next daily search is due (like time.time()), or None if it is turned off."""
    if prefs.get("update_daily", True) is False:
        return None
    now = now or datetime.now()
    hour, minute = map(int, daily_time().split(":"))
    due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return (due if due > now else due + timedelta(days=1)).timestamp()


class UpdateCheck(threading.Thread):
    """Asks GitHub when JellyNeko starts and then every day at the chosen time. `found` is called in this thread
    with the newer version, or "" if this is the newest one."""

    def __init__(self, found) -> None:
        super().__init__(daemon=True, name="updates")
        self.found = found
        self.due: float | None = None
        self._failed = False
        self._search_now = False
        self._wake = threading.Event()

    def run(self) -> None:
        while True:
            self.due = self.check()
            self._pause()

    def _pause(self) -> None:
        """Wait until `due`. Looks at the clock in between: one long timer would stand still while the PC sleeps."""
        while self.due is None or time.time() < self.due:
            left = None if self.due is None else min(600, self.due - time.time() + 0.1)
            if self._wake.wait(left):
                self._wake.clear()
                if self._search_now:
                    self._search_now = False
                    return

    def check(self) -> float | None:
        """One search; returns when the next one is due, or None if there is none."""
        self._failed = False
        if prefs.get("check_updates", True) is False:
            return None
        try:
            version = newer_version()
        except (requests.RequestException, ValueError) as exc:
            log.info("Could not check for a new version: %s", type(exc).__name__)
            self._failed = True
            return time.time() + RETRY
        if version is not None:
            self.found(version)
        return next_search()

    def search_now(self) -> None:
        """For example after the setting was turned on."""
        self._search_now = True
        self._wake.set()

    def reschedule(self) -> None:
        """The time of the daily search was changed."""
        if not self._failed:   # a failed search is repeated soon anyway
            self.due = next_search()
            self._wake.set()
