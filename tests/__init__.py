"""Tests für JellyNeko. Laufen automatisch bei jedem build.py – oder von Hand im source-Ordner:

    .venv\\Scripts\\python.exe -m unittest

Kein Test braucht Jellyfin, Discord oder Internet: alles wird nachgebaut. Deine config.toml,
credentials.dat und der Cache werden nie verändert (die Tests arbeiten mit Kopien im Temp-Ordner).
"""

import logging

# Warnungen aus dem Programm (z. B. "Server antwortet nicht" im Aussetzer-Test) nicht in die Ausgabe kippen
logging.getLogger("jellyneko").addHandler(logging.NullHandler())
