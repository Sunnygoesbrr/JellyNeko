"""Finds out why a movie or TV episode is shown with missing details, and says it in plain words.

Jellyfin does the searching (TMDB, TVDB); JellyNeko only looks at the result. Anime has its own checks in anime.py.
Only the most basic cause is reported: an unknown show also has no cover, but that is not a second problem.
"""

import logging
import re

from .problems import Problem, ProblemStore

log = logging.getLogger(__name__)
missing_log = logging.getLogger("jellyneko.nicht_gefunden")

NUMBERED = re.compile(r"s\d{1,4}[ ._-]*e\d{1,4}|(?<!\d)\d{1,2}x\d{2,3}(?!\d)", re.IGNORECASE)
GENERIC_TITLE = re.compile(r"(episode|folge)?\s*\d*", re.IGNORECASE)   # "Episode 15" says nothing
SCAN = "then scan the library in Jellyfin."


class MediaCheck:
    def __init__(self, problems: ProblemStore) -> None:
        self.problems = problems
        self._seen: dict[str, tuple] = {}   # item -> what it looked like at the last check

    def check(self, pb, art: str, info) -> None:
        """Report or settle problems. Runs on every poll, so an unchanged item is skipped."""
        if pb.kind not in ("Episode", "Movie"):
            return
        cover = "unknown" if info is None or not info.cover_checked else bool(info.cover)
        state = (art, pb.title, pb.season, pb.episode, pb.episode_title, pb.path, _known(pb),
                 _has_ids(pb.episode_ids), cover)
        if self._seen.get(pb.item_id) == state:
            return
        self._seen[pb.item_id] = state
        found = _diagnose(pb, cover)
        codes = {found[0]} if found else set()
        if found:
            code, cause, advice = found
            problem = Problem.from_playback(code, pb, media=art, cause=cause, advice=advice)
            self.problems.report(problem)
            missing_log.warning(problem.text())
            log.warning("%s: %s – see Problems in the window", problem.title, problem.headline)
        # An unanswered cover question settles nothing
        self.problems.settle(pb, codes | ({"no_cover"} if cover == "unknown" else set()))


def _diagnose(pb, cover) -> tuple[str, str, str] | None:
    """(code, possible cause, what to do), or None if everything is fine."""
    movie = pb.kind == "Movie"
    if not _known(pb):
        what = "movie" if movie else "show"
        name = f"{_file_safe(pb.title)} ({pb.year or 'year'})"
        return ("not_recognized",
                f"The {'file' if movie else 'folder'} name may be wrong, so Jellyfin could not find this {what} "
                "on TMDB or TVDB.",
                f'Name the {"file" if movie else "folder"} like "{name}{".mkv" if movie else ""}", {SCAN} '
                f'Or open the {what} in Jellyfin and choose "Identify".')
    if not movie and not _has_ids(pb.episode_ids):
        numbered = bool(NUMBERED.search(_file_name(pb.path)))
        example = f'{_file_safe(pb.title)} S{pb.season or 1:02}E{pb.episode or 1:02}.mkv'
        if pb.season is None or pb.episode is None:
            if numbered:
                return ("no_number", "The file name has a number, but Jellyfin did not read it.",
                        "Scan the library in Jellyfin again. If that does not help, check the folder names.")
            return ("no_number", "The file name has no season and episode number, so Jellyfin cannot tell which "
                    "episode this is.",
                    f'Put the right numbers in the file name. Season 1, episode 1 would be "{example}". Then scan the '
                    'library in Jellyfin.')
        if _title_is_file_name(pb):
            return ("episode_unknown",
                    "The season or episode number in the file name may be wrong, or TVDB and TMDB do not list this "
                    "episode yet.",
                    f'Compare the number with the episode list on TVDB. Correct the file name if needed, for example '
                    f'"{example}", {SCAN}')
    if cover is False:
        return ("no_cover", "TMDB, TVDB and Fanart have no cover for this title.",
                "Nothing is broken. JellyNeko looks again after a day.")
    return None


def _has_ids(ids: dict) -> bool:
    return any(ids.values())


def _known(pb) -> bool:
    """Did Jellyfin recognize the movie or show? Details without an ID (own NFO files) count too."""
    return _has_ids(pb.provider_ids) or bool(pb.genres) or pb.rating is not None


def _file_name(path: str | None) -> str:
    return re.split(r"[\\/]", path or "")[-1]


def _title_is_file_name(pb) -> bool:
    """Without details, Jellyfin uses the file name (or just "Episode 15") as the title."""
    title = (pb.episode_title or "").strip()
    stem = _file_name(pb.path).rpartition(".")[0]
    return bool(GENERIC_TITLE.fullmatch(title)) or bool(stem) and _plain(title) == _plain(stem)


def _plain(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).casefold()


def _file_safe(title: str) -> str:
    return " ".join(re.sub(r'[<>:"/\\|?*]', " ", title).split())
