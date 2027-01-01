"""Create, change and delete your own emoji sets in the window (Settings → Discord display → Advanced).

One box per emoji, so nothing has to be put together by hand. Pasting a whole list, for example one written by
an AI, into any box spreads it over the boxes. Sets are saved as [emoji_sets.NAME] in config.toml.
"""

import re
import tkinter as tk
import unicodedata
from tkinter import ttk

from . import arten, dialogs
from .theme import C, FONT, FONT_EMOJI, FONT_SMALL

# (key in the code, label in the window); also the order in which a pasted list is filled in.
# MAIN are the three emojis the Emoji set list shows. The default texts use MOVIES only for movies, so those boxes
# start with the Standard emojis. No default text uses "studio": it has no box and keeps its value.
MAIN = (("titel", "Title"), ("folge", "Episode"), ("pause", "Paused"))
MOVIES = (("jahr", "Year"), ("rating", "Rating"), ("genres", "Genres"))
PARTS = MAIN + MOVIES
PREFILLED = ("jahr", "rating", "genres", "studio")
BUILT_IN = ("standard", "anime", "cute", "nacht")
RESERVED = {*BUILT_IN, "night"}
MAX_LENGTH = 20   # enough for text faces such as (=◕ᆽ◕=)
_WORDS = {"title": "titel", "episode": "folge", "year": "jahr", "rating": "rating", "genre": "genres",
          "genres": "genres", "studio": "studio", "pause": "pause", "paused": "pause", "name": "name"}
_LABELED = re.compile(r"^[^\w]*(" + "|".join(sorted(_WORDS, key=len, reverse=True)) + r")\b[^\w]*?\s*[=:–—-]\s*(.+?)\s*$",
                      re.IGNORECASE)


_EXTRA = "[\ufe0e\ufe0f\u20e3\U0001f3fb-\U0001f3ff]"   # variants, keycaps and skin tones belong to the sign before
_EMOJI = re.compile(f"[\U0001f1e6-\U0001f1ff]{{2}}|.{_EXTRA}*(?:\u200d.{_EXTRA}*)*")


def split_emojis(text: str) -> list[str]:
    """"🐱🍿 📅" -> ["🐱", "🍿", "📅"]. Combined emojis (🕰️, 👨‍👩‍👧, 🇩🇪) and text faces stay in one piece."""
    parts: list[str] = []
    for word in re.split(r"[\s,;|]+", text.strip()):
        face = any(ch.isalnum() or ch in "()[]<>^_=" for ch in word) and "\u20e3" not in word
        parts += [word] if face else _EMOJI.findall(word)
    return [part for part in parts if part]


def read_pasted(text: str) -> dict[str, str] | list[str]:
    """A list with labels (Title: 🐱, title = "🐱") -> {key: emoji}; otherwise the emojis in order."""
    found = {}
    for line in text.splitlines():
        match = _LABELED.match(line)
        if match:
            value = match[2].split("  #")[0].strip(" \t\"'`*,")
            if value:
                found[_WORDS[match[1].casefold()]] = value
    return found or split_emojis(text)


def key_for(name: str, sets: dict) -> str:
    """Name typed by the user -> plain name for the config file. A set with the same name keeps its key."""
    for key, emojis in sets.items():
        if str(emojis.get("name", "")).casefold() == name.casefold() and key not in BUILT_IN:
            return key
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().casefold()
    key = re.sub(r"[^a-z0-9]+", "_", plain).strip("_") or "set"
    if key in sets and (key == "set" or "name" in sets[key]):   # a different name that only looks the same in ASCII
        number = 2
        while f"{key}_{number}" in sets:
            number += 1
        key = f"{key}_{number}"
    return key


class EmojiEditor:
    """parent: card to draw in. changed(key): called after saving or deleting with the set now in use."""

    def __init__(self, parent: tk.Frame, config, changed, help_button) -> None:
        self.config, self.changed = config, changed
        self.loaded: str | None = None   # own set that was opened for editing
        box = self.box = tk.Frame(parent, bg=C["panel"])
        tk.Frame(box, bg=C["line"], height=1).pack(fill="x", pady=(12, 8))
        head = tk.Frame(box, bg=C["panel"])
        head.pack(fill="x", pady=(0, 4))
        tk.Label(head, text="YOUR OWN EMOJI SET", fg=C["dim"], bg=C["panel"], font=("Segoe UI Semibold", 8)
                 ).pack(side="left")
        rows = []
        help_button(head, "Your own emoji set",
                    "Enter a name and one emoji per box, then save. Your set appears under Emoji set above. The main emojis "
                    "are the three you see in that list; movies use Title and Paused too. Year, rating and genres are only shown for movies and are "
                    "already filled in, so you can leave them as they are. You can also paste a whole list into the "
                    "first box. Leave a box empty to show no emoji there.", rows).pack(side="right")

        line = tk.Frame(box, bg=C["panel"], highlightthickness=1, highlightbackground=C["panel"])
        line._help_row = True
        line.pack(fill="x", pady=1)
        rows.append(line)
        tk.Label(line, text="Name", fg=C["text"], bg=C["panel"], font=FONT, anchor="w", width=17).pack(side="left")
        self.name = tk.StringVar()
        ttk.Entry(line, textvariable=self.name).pack(side="left", fill="x", expand=True)

        grid = tk.Frame(box, bg=C["panel"], highlightthickness=1, highlightbackground=C["panel"])
        grid._help_row = True
        grid.pack(fill="x", pady=(6, 1))
        rows.append(grid)
        self.values: dict[str, tk.StringVar] = {}
        self.entries: dict[str, ttk.Entry] = {}
        for start, title in ((0, "Main emojis (anime, TV shows, cartoons)"), (4, "Extra for movies")):
            tk.Label(grid, text=title, fg=C["text"], bg=C["panel"], font=FONT).grid(
                row=0, column=start, columnspan=3, sticky="w", pady=(0, 2))
        grid.columnconfigure(3, minsize=24)   # gap between the two groups
        for number, (key, title) in enumerate(PARTS):
            column = number + (number >= len(MAIN))
            grid.columnconfigure(column, weight=1, uniform="emoji")
            tk.Label(grid, text=title, fg=C["muted"], bg=C["panel"], font=FONT_SMALL).grid(row=1, column=column)
            self.values[key] = tk.StringVar()
            entry = ttk.Entry(grid, textvariable=self.values[key], width=5, justify="center", font=FONT_EMOJI)
            entry.grid(row=2, column=column, sticky="ew", padx=2)
            entry.bind("<<Paste>>", lambda _event, k=key: self._paste(k))
            self.entries[key] = entry
        self.values["studio"] = tk.StringVar()
        self._clear()

        actions = tk.Frame(box, bg=C["panel"])
        actions.pack(fill="x", pady=(8, 0))
        ttk.Button(actions, text="Load selected set", style="Panel.TButton", command=self.load).pack(side="left")
        self.delete_button = ttk.Button(actions, text="Delete this set", style="Panel.TButton", command=self.delete)
        ttk.Button(actions, text="Save emoji set", style="Panel.TButton", command=self.save).pack(side="right")
        self.message = tk.Label(box, text="", fg=C["muted"], bg=C["panel"], font=FONT_SMALL, anchor="w",
                                justify="left", wraplength=500)
        self.message.pack(fill="x", pady=(4, 0))

    @property
    def sets(self) -> dict:
        return self.config.data.setdefault("emoji_sets", {})

    def _say(self, text: str, color: str = "muted") -> None:
        self.message.configure(text=text, fg=C[color])

    def _clear(self) -> None:
        self.name.set("")
        for key, variable in self.values.items():
            variable.set(self.sets.get("standard", {}).get(key, "") if key in PREFILLED else "")

    def _paste(self, key: str) -> str | None:
        try:
            pasted = read_pasted(self.box.clipboard_get())
        except tk.TclError:   # clipboard is empty or holds no text
            return "break"
        if isinstance(pasted, list):
            if len(pasted) < 2:
                return None   # a single emoji: normal paste
            keys = [k for k, _ in PARTS]
            start = keys.index(key) if len(pasted) <= len(keys) - keys.index(key) else 0
            extra = len(pasted) - len(keys)
            pasted = dict(zip(keys[start:], pasted))
        else:
            extra = 0
        if "name" in pasted:
            self.name.set(pasted.pop("name"))
        for k, emoji in pasted.items():
            if k in self.entries:
                self.values[k].set(emoji)
        self._say(f"The list has {extra} more than there are boxes; the rest was left out." if extra > 0
                  else "List filled in. Check the boxes, then save.", "amber" if extra > 0 else "muted")
        return "break"

    def _open(self, key: str | None) -> None:
        """Remember which own set is being edited; only such a set can be deleted."""
        self.loaded = key
        if key:
            self.delete_button.pack(side="left", padx=6)
        else:
            self.delete_button.pack_forget()

    def load(self) -> None:
        """Copy the set selected above into the boxes, to change it or as a starting point."""
        key = self.config.data["anzeige"]["emoji_set"]
        emojis = self.sets.get(key, {})
        for part, variable in self.values.items():
            variable.set(emojis.get(part, ""))
        own = key not in BUILT_IN and key in self.sets
        self.name.set(emojis.get("name") or key.replace("_", " ").title() if own else "")
        self._open(key if own else None)
        self._say("Change what you like, then save." if own else "Copied. Enter a name for your own set, then save.")

    def save(self) -> None:
        name = " ".join(self.name.get().split())
        emojis = {key: variable.get().strip() for key, variable in self.values.items()}
        if not name:
            return self._say("Enter a name for your emoji set.", "amber")
        if len(name) > 30:
            return self._say("Use a name with up to 30 characters.", "amber")
        if name.casefold() in RESERVED:
            return self._say(f"{name} is one of the built-in sets. Choose another name.", "amber")
        if not any(emojis[key] for key, _ in MAIN):
            return self._say("Enter at least one main emoji.", "amber")
        for key, title in PARTS:
            if len(emojis[key]) > MAX_LENGTH:
                return self._say(f"{title} is too long. Use one emoji or a short text face.", "amber")
        key = key_for(name, self.sets)
        if key in RESERVED:
            return self._say("This name is too close to a built-in set. Choose another name.", "amber")
        if key in self.sets and key != self.loaded and not dialogs.confirm(
                self.box, "Replace this emoji set?", f'You already have a set named "{name}".', yes="Replace"):
            return None
        new = {"name": name, **emojis}
        try:
            for part, value in new.items():
                self.config.write(f"emoji_sets.{key}", part, value)
            self.config.write("anzeige", "emoji_set", key)
        except OSError as exc:
            return self._say(f"Save failed: {exc}", "red_text")
        self.sets[key] = {**self.sets.get(key, {}), **new}
        self.config.data["anzeige"]["emoji_set"] = key
        self._open(key)
        self.changed()
        return self._say(f'"{name}" is saved and now selected under Emoji set.', "green")

    def delete(self) -> None:
        key = self.loaded
        if key not in self.sets or key in BUILT_IN:
            return
        name = self.sets[key].get("name") or key.replace("_", " ").title()
        if not dialogs.confirm(self.box, "Delete this emoji set?", f'"{name}" will be deleted. If it is in use, JellyNeko '
                               "switches to Standard.", yes="Delete", danger=True):
            return
        try:
            for section in ("anzeige", *(f"{kind}.anzeige" for kind in arten.ARTEN)):   # also where one type uses it
                table = self.config.data
                for part in section.split("."):
                    table = table.get(part) or {}
                if table.get("emoji_set") == key:
                    self.config.write(section, "emoji_set", "standard")
                    table["emoji_set"] = "standard"
            self.config.remove_section(f"emoji_sets.{key}")
        except (OSError, ValueError) as exc:
            self._say(f"Delete failed: {exc}", "red_text")
            return
        del self.sets[key]
        self._open(None)
        self._clear()
        self.changed()
        self._say(f'"{name}" was deleted.', "green")
