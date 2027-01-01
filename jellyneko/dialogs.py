"""Dark replacements for the white Windows message boxes."""

import tkinter as tk
from tkinter import ttk

from . import theme
from .theme import C, FONT, FONT_SMALL, FONT_TITLE


def ask(parent: tk.Misc, title: str, message: str, buttons: list[tuple[str, object, str]],
        cancel=None, checkbox: str | None = None, options: list[tuple[str, bool, str]] | None = None):
    """Show a modal dialog and return the value of the chosen button.

    buttons: (text, value, style) from left to right; style is "", "Accent" or "Danger".
    Closing the window or pressing Escape returns `cancel`. With `checkbox`, the result is
    (value, checked) instead; with `options` (text, ticked, small explanation or ""), it is (value, [checked, ...]).
    """
    window = tk.Toplevel(parent)
    window.withdraw()
    window.title(title)
    window.configure(bg=C["bg"])
    window.resizable(False, False)
    window.transient(parent.winfo_toplevel())

    body = tk.Frame(window, bg=C["bg"], padx=22, pady=18)
    body.pack(fill="both", expand=True)
    tk.Label(body, text=title, fg=C["bright"], bg=C["bg"], font=FONT_TITLE, anchor="w").pack(fill="x", pady=(0, 8))
    tk.Label(body, text=message, fg=C["text"], bg=C["bg"], font=FONT, anchor="w", justify="left",
             wraplength=440).pack(fill="x")
    checked = tk.BooleanVar(window, value=False)
    if checkbox:
        ttk.Checkbutton(body, text=checkbox, variable=checked, takefocus=False).pack(anchor="w", pady=(12, 0))

    option_vars = []
    for number, (text, ticked, note) in enumerate(options or ()):
        option_vars.append(tk.BooleanVar(window, value=ticked))
        ttk.Checkbutton(body, text=text, variable=option_vars[-1], takefocus=False
                        ).pack(anchor="w", pady=(12 if number == 0 else 4, 0))
        if note:
            tk.Label(body, text=note, fg=C["muted"], bg=C["bg"], font=FONT_SMALL, anchor="w", justify="left",
                     wraplength=400).pack(anchor="w", padx=(22, 0))

    result = [cancel]

    def choose(value) -> None:
        result[0] = value
        window.destroy()

    row = tk.Frame(body, bg=C["bg"])
    row.pack(anchor="e", pady=(18, 0))
    window.choices = {}   # text -> button
    for text, value, style in buttons:
        button = ttk.Button(row, text=text, style=f"{style}.TButton" if style else "TButton",
                            command=lambda v=value: choose(v))
        button.pack(side="left", padx=(8, 0))
        window.choices[text] = button
    window.checked, window.options = checked, option_vars
    window.bind("<Escape>", lambda _event: choose(cancel))
    window.protocol("WM_DELETE_WINDOW", lambda: choose(cancel))

    window.update_idletasks()
    top = parent.winfo_toplevel()
    x = top.winfo_rootx() + (top.winfo_width() - window.winfo_reqwidth()) // 2
    y = top.winfo_rooty() + (top.winfo_height() - window.winfo_reqheight()) // 3
    window.geometry(f"+{max(0, x)}+{max(0, y)}")
    window.deiconify()
    theme.dark_titlebar(window)
    window.grab_set()
    window.focus_force()
    window.wait_window()
    if options:
        return result[0], [var.get() for var in option_vars]
    return (result[0], checked.get()) if checkbox else result[0]


def confirm(parent: tk.Misc, title: str, message: str, yes: str, danger: bool = False, no: str = "Cancel") -> bool:
    return ask(parent, title, message, [(no, False, ""), (yes, True, "Danger" if danger else "Accent")], cancel=False)


def error(parent: tk.Misc, title: str, message: str) -> None:
    ask(parent, title, message, [("OK", None, "Accent")])
