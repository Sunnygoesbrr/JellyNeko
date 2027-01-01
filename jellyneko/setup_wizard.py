"""Guided setup: where is the server, sign in, choose libraries. Nothing is saved before the libraries are chosen,
so closing the window at any time leaves the current settings as they are.
"""

import logging
import os
import threading
import tkinter as tk
from tkinter import ttk

import requests

from . import arten, connect, screen, theme
from .connect import CodeExpired, ConnectError
from .jellyfin import JellyfinClient
from .theme import C, FONT, FONT_BOLD, FONT_SMALL

log = logging.getLogger(__name__)
WIDTH = 560
POLL = 2000   # ms between two checks whether the code was entered
KINDS = {key: art.label for key, art in arten.ARTEN.items()}


class SetupWizard(tk.Toplevel):
    """finished(): settings were saved. manual(): the user wants to enter everything without help."""

    def __init__(self, root: tk.Misc, config, finished, manual, welcome: bool = True) -> None:
        super().__init__(root)
        self.withdraw()
        self.config_store, self.finished, self.manual = config, finished, manual
        self.at_home = True
        self.server: connect.Server | None = None
        self.sign_in: connect.SignIn | None = None
        self.own_token = False      # signed in by this window (not an API key), so unused sign-ins can be ended
        self._step = 0              # answers for a step that was left are ignored
        self.title("JellyNeko setup")
        self.configure(bg=C["bg"])
        self.resizable(False, False)
        self.transient(root.winfo_toplevel())
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda _e: self.close())
        tk.Frame(self, bg=C["bg"], width=WIDTH).pack()
        self.body = tk.Frame(self, bg=C["bg"], padx=24, pady=18)
        self.body.pack(fill="both", expand=True)
        (self.show_welcome if welcome else self.show_place)()
        self.update_idletasks()
        top = root.winfo_toplevel()
        x = top.winfo_rootx() + (top.winfo_width() - WIDTH) // 2
        screen.place(self, x, top.winfo_rooty() + 60, near=top)
        self.deiconify()
        theme.dark_titlebar(self)
        self.grab_set()
        self.focus_force()

    # ---------- building blocks ----------

    def _page(self, title: str, text: str, step: int | None = None) -> None:
        self._step += 1
        for widget in self.body.winfo_children():
            widget.destroy()
        if step:
            self._label(f"STEP {step} OF 3", "dim", ("Segoe UI Semibold", 8)).pack(fill="x")
        self._label(title, "bright", ("Segoe UI Semibold", 15)).pack(fill="x", pady=(0, 6))
        self._label(text, "muted").pack(fill="x", pady=(0, 14))
        self.message = None

    def _label(self, text: str, color: str = "text", font=FONT, parent=None) -> tk.Label:
        parent = parent or self.body
        return tk.Label(parent, text=text, fg=C[color], bg=parent.cget("bg"), font=font, anchor="w", justify="left",
                        wraplength=WIDTH - 50)

    def _footer(self, back=None, *buttons) -> None:
        """buttons: (text, command, style), the main action last."""
        self.message = self._label("", "muted", FONT_SMALL)
        self.message.pack(fill="x", pady=(8, 0))
        bar = tk.Frame(self.body, bg=C["bg"])
        bar.pack(fill="x", pady=(14, 0))
        self.buttons = {}
        if back:
            self.buttons["Back"] = ttk.Button(bar, text="Back", command=back)
            self.buttons["Back"].pack(side="left")
        for text, command, style in reversed(buttons):
            self.buttons[text] = ttk.Button(bar, text=text, command=command, style=f"{style}.TButton" if style else "TButton")
            self.buttons[text].pack(side="right", padx=(8, 0))

    def _say(self, text: str, color: str = "muted") -> None:
        if self.message is not None:
            self.message.configure(text=text, fg=C[color])

    def _entry(self, title: str, value: str = "", secret: bool = False) -> tk.StringVar:
        self._label(title, font=FONT_SMALL).pack(fill="x", pady=(4, 2))
        var = tk.StringVar(self, value=value)
        entry = ttk.Entry(self.body, textvariable=var, show="•" if secret else "")
        entry.pack(fill="x")
        if not getattr(self, "_focused", None) == self._step:
            entry.focus_set()
            self._focused = self._step
        return var

    def _run(self, work, done, failed=None) -> None:
        """work() in the background (network), then done(result) here, unless this step was left meanwhile."""
        step, result = self._step, {}

        def task() -> None:
            try:
                result["value"] = work()
            except ConnectError as exc:
                result["error"] = exc
            except (requests.RequestException, PermissionError, ValueError, KeyError):
                result["error"] = ConnectError("The server does not answer as expected. Try again.")
            except Exception:
                log.exception("Setup step failed")
                result["error"] = ConnectError("Something went wrong. Details are in the log.")

        thread = threading.Thread(target=task, daemon=True)
        thread.start()

        def collect() -> None:
            if thread.is_alive():
                self.after(100, collect)
            elif step != self._step:
                value = result.get("value")
                if isinstance(value, connect.SignIn):   # signed in, but the user had already left this step
                    self._end_sign_in(self.server, value)
            elif "error" in result:
                (failed or (lambda exc: self._say(str(exc), "red_text")))(result["error"])
            else:
                done(result["value"])

        self.after(50, collect)

    def _end_sign_in(self, server, sign_in) -> None:
        if server and sign_in:
            threading.Thread(target=connect.sign_out, args=(server.url, sign_in.token), daemon=True).start()

    def _forget_sign_in(self) -> None:
        if self.own_token:
            self._end_sign_in(self.server, self.sign_in)
        self.sign_in, self.own_token = None, False

    def close(self) -> None:
        self._forget_sign_in()
        self._step += 1
        self.grab_release()
        self.destroy()

    # ---------- welcome ----------

    def show_welcome(self) -> None:
        self._page("Welcome to JellyNeko", "JellyNeko shows what you watch in Jellyfin on your Discord profile. "
                                           "Setup only takes a few steps.")
        self._footer(None, ("I'll do it myself", self._manual, ""), ("Start setup", self.show_place, "Accent"))

    def _manual(self) -> None:
        self.close()
        self.manual()

    # ---------- 1: server ----------

    def show_place(self) -> None:
        self._page("Where is your Jellyfin server?", "You can sign in with a normal Jellyfin account either way.", 1)
        for title, text, command in (
                ("In my home network", "JellyNeko looks for it automatically.", self.show_search),
                ("Somewhere else", "For example, the server of a friend. You enter its address.", self.show_remote)):
            box = tk.Frame(self.body, bg=C["panel"], padx=14, pady=10)
            box.pack(fill="x", pady=(0, 8))
            ttk.Button(box, text="Choose", style="Panel.TButton", command=command).pack(side="right")
            self._label(title, "bright", FONT_BOLD, box).pack(fill="x")
            self._label(text, "muted", FONT_SMALL, box).pack(fill="x")
        self._footer()

    def show_search(self) -> None:
        self.at_home = True
        self._page("Looking for your server…", "This takes a few seconds.", 1)
        self._footer(self.show_place, ("Enter address", self.show_address, ""))
        self._run(connect.find_servers, self._show_found, lambda _exc: self._show_found([]))

    def _show_found(self, servers: list) -> None:
        if not servers:
            self.show_address("No server found. Enter the address you use to open Jellyfin in your browser.")
            return
        self._page("Is this your Jellyfin server?" if len(servers) == 1 else "Which one is your Jellyfin server?", "", 1)
        for server in servers[:5]:
            box = tk.Frame(self.body, bg=C["panel"], padx=14, pady=10)
            box.pack(fill="x", pady=(0, 8))
            ttk.Button(box, text="Use this server", style="Accent.TButton",
                       command=lambda s=server: self._use(s)).pack(side="right")
            self._label(server.name, "bright", FONT_BOLD, box).pack(fill="x")
            self._label(server.url, "muted", FONT_SMALL, box).pack(fill="x")
        self._footer(self.show_place, ("Search again", self.show_search, ""), ("Enter address", self.show_address, ""))

    def show_remote(self) -> None:
        self.at_home = False
        self.show_address()

    def show_address(self, text: str = "Use the same address you open Jellyfin with in your browser.") -> None:
        self._page("Enter the server address", text, 1)
        example = "192.168.1.10:8096" if self.at_home else "https://jellyfin.example.com"
        var = self._entry(f"Server address, for example {example}")

        def check(_event=None) -> None:
            if not var.get().strip():
                self._say("Enter the address first.", "amber")
                return
            self._say("Connecting…")
            address, at_home = var.get(), self.at_home
            self._run(lambda: connect.check_server(address, at_home), self._use)

        buttons = [("Continue", check, "Accent")]
        if self.at_home:
            buttons.insert(0, ("Search again", self.show_search, ""))
        self._footer(self.show_place, *buttons)
        self._on_return(check)

    def _on_return(self, command) -> None:
        for widget in self.body.winfo_children():
            if isinstance(widget, ttk.Entry):
                widget.bind("<Return>", command)

    def _use(self, server: connect.Server) -> None:
        self.server = server
        self.show_code()

    # ---------- 2: sign in ----------

    def _other_ways(self) -> list:
        ways = [("Use name and password", self.show_password, "")]
        return ways + [("Use an API key", self.show_api_key, "")] if self.at_home else ways

    def show_code(self) -> None:
        self._forget_sign_in()
        self._page("Sign in to Jellyfin", f"Connecting to {self.server.name}…", 2)
        self._footer(self.show_place)
        url, device_id = self.server.url, connect.new_device_id()
        self._run(lambda: connect.quick_connect_start(url, device_id), lambda started: self._show_code(started, device_id))

    def _show_code(self, started, device_id: str) -> None:
        if started is None:
            self.show_password("Quick Connect is turned off on this server. Sign in with your Jellyfin name and password "
                               "instead. JellyNeko does not save the password.")
            return
        secret, code = started
        url = self.server.url
        self._page("Sign in to Jellyfin", "1.  Choose Open Jellyfin below.\n"
                                          "2.  If Jellyfin asks you to sign in, use your name and password. Do not "
                                          "choose Quick Connect there: it shows a different code.\n"
                                          "3.  Enter this code in Jellyfin:", 2)
        box = tk.Frame(self.body, bg=C["panel"], pady=12)
        box.pack(fill="x")
        tk.Label(box, text=code, fg=C["bright"], bg=C["panel"], font=("Consolas", 30, "bold")).pack()
        row = tk.Frame(self.body, bg=C["bg"])
        row.pack(fill="x", pady=(10, 0))
        ttk.Button(row, text="Open Jellyfin", style="Accent.TButton",
                   command=lambda: _open_url(url + "/web/#/quickconnect")).pack(side="left")
        ttk.Button(row, text="New code", command=self.show_code).pack(side="left", padx=8)
        self._label("Already signed in on another device? Click your profile picture there and choose Quick Connect.",
                    "dim", FONT_SMALL).pack(fill="x", pady=(8, 0))
        self._footer(self.show_place, *self._other_ways())
        self._say("Waiting for you to enter the code…")

        def poll() -> None:
            self._run(lambda: connect.quick_connect_poll(url, device_id, secret), answered, failed)

        def answered(sign_in) -> None:
            if sign_in is None:
                later()
            else:
                self._signed_in(sign_in, True)

        def failed(exc) -> None:
            if isinstance(exc, CodeExpired):
                self._say("This code has expired. Choose New code.", "amber")
            else:
                self._say(f"{exc} Still trying…", "amber")
                later()

        def later() -> None:
            step = self._step
            self.after(POLL, lambda: poll() if step == self._step else None)

        later()

    def show_password(self, text: str = "Use the same name and password as in Jellyfin. JellyNeko does not save the "
                                        "password.") -> None:
        self._page("Sign in to Jellyfin", text, 2)
        name, password = self._entry("Name"), self._entry("Password", secret=True)
        if connect.is_unprotected(self.server.url):
            self._label("This address does not use https. Others could read your password on its way over the internet.",
                        "amber", FONT_SMALL).pack(fill="x", pady=(8, 0))

        def sign_in(_event=None) -> None:
            if not name.get().strip():
                self._say("Enter your name first.", "amber")
                return
            self._say("Signing in…")
            args = (self.server.url, connect.new_device_id(), name.get().strip(), password.get())
            self._run(lambda: connect.password_sign_in(*args), lambda result: self._signed_in(result, True))

        self._footer(self.show_code, ("Sign in", sign_in, "Accent"))
        self._on_return(sign_in)

    def show_api_key(self) -> None:
        self._page("Use an API key", "Only for server administrators: in Jellyfin, open Dashboard → API Keys, select + and "
                                     "name the key JellyNeko. Then copy it here.", 2)
        key = self._entry("API key", secret=True)
        account = tk.Frame(self.body, bg=C["bg"])
        account.pack(fill="x")
        choice = tk.StringVar(self)

        def check(_event=None) -> None:
            value = key.get().strip()
            if not value:
                self._say("Enter the API key first.", "amber")
            elif choice.get() and self._checked_key == value:
                self._signed_in(connect.SignIn(choice.get(), value), False)
            else:
                self._say("Checking…")
                url = self.server.url
                self._run(lambda: connect.api_key_users(url, value), lambda names: show_accounts(value, names))

        def show_accounts(value: str, names: list[str]) -> None:
            for widget in account.winfo_children():
                widget.destroy()
            self._checked_key = value
            current = self.config_store.value("jellyfin", "benutzer")
            choice.set(next((n for n in names if n.casefold() == current.casefold()), names[0] if len(names) == 1 else ""))
            self._label("Which account do you watch with?", font=FONT_SMALL, parent=account).pack(fill="x", pady=(8, 2))
            ttk.Combobox(account, textvariable=choice, values=names, state="readonly").pack(fill="x")
            self._say("The key works. Choose your account, then continue.", "green")

        self._checked_key = None
        self._footer(self.show_code, ("Continue", check, "Accent"))
        self._on_return(check)

    def _signed_in(self, sign_in: connect.SignIn, own_token: bool) -> None:
        self.sign_in, self.own_token = sign_in, own_token
        self.show_libraries()

    # ---------- 3: libraries ----------

    def show_libraries(self) -> None:
        self._page("What may Discord show?", f"Signed in as {self.sign_in.user}. Loading your libraries…", 3)
        self._footer(self.show_code, ("Try again", self.show_libraries, ""))
        url, token = self.server.url, self.sign_in.token
        self._run(lambda: JellyfinClient(url, token).libraries(), self._show_libraries)

    def _show_libraries(self, libraries: list[tuple[str, str]]) -> None:
        self._page("What may Discord show?", f"Signed in as {self.sign_in.user}. Only the libraries you select appear on "
                                             "your profile. Everything else stays private.", 3)
        data = self.config_store.data
        same = (self.config_store.value("jellyfin", "url").casefold() == self.server.url.casefold() and
                self.config_store.value("jellyfin", "benutzer").casefold() == self.sign_in.user.casefold())
        before = {str(name).casefold() for name in data["jellyfin"]["bibliotheken"]} if same else set()
        known = arten.chosen(data)
        self.library_vars: dict[str, tuple[tk.BooleanVar, tk.StringVar, str]] = {}
        if not libraries:
            self._label("This account has no libraries. Ask the administrator of the server for access.", "amber").pack(fill="x")
        box = tk.Frame(self.body, bg=C["panel"])
        box.pack(fill="x")
        canvas = tk.Canvas(box, bg=C["panel"], highlightthickness=0, borderwidth=0, height=min(8, len(libraries)) * 34 + 12)
        rows = tk.Frame(canvas, bg=C["panel"], padx=12, pady=6)
        item = canvas.create_window((0, 0), window=rows, anchor="nw")
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(item, width=event.width))
        rows.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        if len(libraries) > 8:
            scroll = ttk.Scrollbar(box, orient="vertical", command=canvas.yview)
            canvas.configure(yscrollcommand=scroll.set)
            scroll.pack(side="right", fill="y")
            wheel = lambda event: canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
            canvas.bind("<MouseWheel>", wheel)
            rows.bind("<MouseWheel>", wheel)
        if libraries:
            canvas.pack(side="left", fill="both", expand=True)
        for name, kind in libraries:
            row = tk.Frame(rows, bg=C["panel"], height=34)
            row.pack(fill="x")
            row.pack_propagate(False)
            chosen = tk.BooleanVar(self, value=name.casefold() in before)
            guess = known.get(name.casefold()) or arten.guess(name, "Movie" if kind == "movies" else "Episode")
            art = tk.StringVar(self, value=KINDS[guess])
            ttk.Checkbutton(row, text=name, style="Panel.TCheckbutton", variable=chosen, takefocus=False).pack(side="left")
            ttk.Combobox(row, textvariable=art, values=list(KINDS.values()), state="readonly", width=9).pack(side="right")
            self.library_vars[name] = (chosen, art, guess)
        if libraries:
            self._label("The type on the right decides where covers and details come from. Choose Anime for anime.",
                        "dim", FONT_SMALL).pack(fill="x", pady=(8, 0))
        self._footer(self.show_code, ("Save and finish", self._save, "Accent"))

    def _save(self) -> None:
        chosen = [name for name, (on, _, _) in self.library_vars.items() if on.get()]
        if not chosen:
            self._say("Select at least one library.", "amber")
            return
        store = self.config_store
        account = {"jellyfin.url": self.server.url, "jellyfin.api_key": self.sign_in.token, "jellyfin.benutzer": self.sign_in.user}
        try:
            store.write("jellyfin", "bibliotheken", [])   # the new connection never inherits old permissions
            store.credentials.save({**store.credentials.load(), **account})
            for name in chosen:
                _, art, guess = self.library_vars[name]
                kind = next(key for key, text in KINDS.items() if text == art.get())
                if kind != guess:
                    store.write("arten", name, kind)
                    store.data.setdefault("arten", {})[name] = kind
            store.write("jellyfin", "bibliotheken", chosen)
        except OSError as exc:
            self._say(f"Save failed: {exc}", "red_text")
            return
        store.data["jellyfin"].update({key.split(".")[1]: value for key, value in account.items()}, bibliotheken=chosen)
        self.own_token = False   # in use from now on
        log.info("Setup finished: %d libraries selected.", len(chosen))
        self.finished()
        self.show_done()

    def show_done(self) -> None:
        self._page("All set!", "Keep Discord open and play something in Jellyfin. JellyNeko keeps running in "
                   "the tray when you close it.")
        self._footer(None, ("Finish", self.close, "Accent"))


def _open_url(url: str) -> None:
    try:
        os.startfile(url)   # always http(s), see server_url.py
    except OSError:
        pass
