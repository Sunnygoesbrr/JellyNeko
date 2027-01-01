"""Schalter, die man im Fenster unter „Einstellungen → Verhalten“ (bzw. „→ Meldungen“) umstellen kann.

Jeder Schalter schreibt direkt in die config.toml (Kommentare bleiben stehen), der Live-Reload
übernimmt ihn sofort. Alles, was hier nicht steht (Zeilen, Hover, Buttons …), geht über die config.toml.

Neuer Schalter? Unten in OPTIONS eine Zeile ergänzen – das Fenster baut ihn von selbst:
    kind="bool"    -> Häkchen
    kind="int"     -> Zahlenfeld (lo/hi = erlaubter Bereich, unit = Einheit dahinter)
    kind="choice"  -> Auswahlliste; choices = {Wert in der Config: Anzeigename}
                      oder eine Funktion cfg -> dict (z. B. alle Emoji-Sets aus der Config);
                      a tuple stands for a list in the config
Gleiche „card“ = gleiche Karte im Fenster (Reihenfolge wie hier).
page = auf welcher Einstellungs-Seite: "verhalten" (Standard) oder "meldungen" – neue Seite: window.py SETTINGS.
"""

from dataclasses import dataclass, field
from typing import Callable

from . import sound


@dataclass(frozen=True)
class Option:
    card: str                  # Überschrift der Karte, in der der Schalter steht
    section: str               # Abschnitt in der config.toml, z. B. "discord"
    key: str                   # Schlüssel darin, z. B. "tempo_erkennen"
    label: str
    kind: str = "bool"
    hint: str = ""
    unit: str = ""
    lo: float = 0
    hi: float = 999
    choices: dict | Callable[[dict], dict] = field(default_factory=dict)
    page: str = "verhalten"    # Einstellungs-Seite im Fenster

    @property
    def id(self) -> str:
        return f"{self.section}.{self.key}"

    def choice_names(self, cfg: dict) -> dict[str, str]:
        return self.choices(cfg) if callable(self.choices) else self.choices


def _emoji_sets(cfg: dict) -> dict[str, str]:
    """Return configured emoji sets with a short preview."""
    sets = cfg.get("emoji_sets") or {}
    labels = {"standard": "Standard", "anime": "Anime", "cute": "Cute", "nacht": "Night"}
    return {name: f"{labels.get(name) or e.get('name') or name.replace('_', ' ').title()}   {' '.join(str(e.get(k, '')) for k in ('titel', 'folge', 'pause'))}".rstrip()
            for name, e in sets.items() if isinstance(e, dict)}


OPTIONS = [
    Option("Fribb anime list updates", "anime", "mapping_auto_update", "Update the Fribb list automatically",
           hint="Downloads a newer anime list from the GitHub project Fribb/anime-lists when it is needed and the saved one is over seven days old. "
                "If this is off, JellyNeko keeps using the saved Fribb list.", page="sources"),
    Option("Discord activity", "discord", "bei_pause_anzeigen", "Show paused playback",
           hint="Show your playback in Discord while it is paused."),
    Option("Discord activity", "discord", "pause_ausblenden_nach", "Hide paused activity after", kind="int",
           unit="min", hi=600, hint="Set to 0 to keep it visible until playback resumes."),
    Option("Discord activity", "discord", "folgenwechsel_puffer", "Keep visible between episodes", kind="int",
           unit="sec", hi=120, hint="Your activity stays in Discord for this long while the next episode loads, so it does not flicker. "
                "Set to 0 to hide it right away."),
    Option("Discord activity", "discord", "tempo_erkennen", "Adjust for playback speed",
           hint="Keeps the progress bar accurate when you watch faster or slower."),
    Option("What friends see", "discord", "name", "Your friends see", kind="choice", page="discord_name",
           choices={("{title}", "{episode_label}"): "Title and episode", "{title}": "Title only", "": "(=◕ᆽ◕=) only"},
           hint="Your friends see this text below your name, in their friend list and under Active Now. The two pictures "
                "show both places and change with your choice. Movies have no episode, so they show only the title."),
    Option("Emojis", "anzeige", "emoji_set", "Emoji set", kind="choice", choices=_emoji_sets, page="emojis",
           hint="Choose the emojis shown in Discord. This applies to anime, movies and TV shows; "
                "the example above changes right away. Make your own set under Advanced display settings."),
    Option("Anime data", "anime", "quelle", "Main source", kind="choice", page="media_types",
           choices={"myanimelist": "MyAnimeList", "anilist": "AniList"},
           hint="Ratings, years and episode counts come from here. If this site does not know an anime, "
                "JellyNeko asks the other one."),
    Option("Anime data", "anime", "cover_quelle", "Cover source", kind="choice", page="media_types",
           choices={"hauptquelle": "Same as main source", "myanimelist": "MyAnimeList", "anilist": "AniList",
                    "jellyfin": "Jellyfin poster"},
           hint="Changes the poster only. Ratings and episode counts still come from the main source."),
    *(Option(card, section, "cover_vorschau", "Cover shape", kind="choice", page="media_types",
             choices={"wsrv": "Square (by wsrv.nl)", "original": "Original"},
             hint="Discord shows covers as squares, and tall posters get blurry there. Square keeps them sharp. TMDB has "
                  "ready-made squares; covers from TheTVDB, Fanart, MyAnimeList and AniList are cropped by the free service "
                  "wsrv.nl. Original sends the poster as it is, without wsrv.nl.")
      for card, section in (("Anime data", "anime"), ("Movie cover", "film"), ("TV show cover", "serie"))),
    Option("When something is not found", "meldungen", "windows", "Windows notification", page="meldungen",
           hint="Show a Windows notification when an anime, movie, show or episode is not found."),
    Option("When something is not found", "meldungen", "ton", "Sound", kind="choice", choices=sound.choices, page="meldungen",
           hint="Choose the sound played with a Windows notification."),
    Option("When something is not found", "meldungen", "auch_hinweise", "Also notify about tips", page="meldungen",
           hint="Also tell you about small things, such as a missing cover. You don't need to do anything about them."),
    Option("Connection to Jellyfin", "jellyfin", "abfrage_intervall", "Check Jellyfin every", kind="int",
           unit="sec", lo=1, hi=60, hint="How often JellyNeko asks Jellyfin what is playing. This is always active and decides how quickly Discord "
                "follows when you start, pause or switch. 3 seconds is a good value."),
]
