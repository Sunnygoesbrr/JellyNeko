"""Log entries and error messages are for everyone: no German text may slip in."""

import ast
import re
import unittest
from pathlib import Path

import jellyneko

GERMAN = re.compile(r"[äöüßÄÖÜ„]|\b(nicht|und|mit|wird|wieder|neue|Folge|Zeile|geladen|gefunden|fehlt|Fehler|"
                    r"Abspielgeschwindigkeit|Zugangsdaten|Einstellungen|bleibt|keine|ungültig)\b", re.IGNORECASE)


def messages(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            logs = isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id.endswith("log")
            error = isinstance(func, (ast.Name, ast.Attribute)) and getattr(func, "id", getattr(func, "attr", "")).endswith(
                ("Error", "Exception"))
            if logs or error:
                for part in ast.walk(node):
                    if isinstance(part, ast.Constant) and isinstance(part.value, str):
                        yield part.lineno, part.value


class EnglishTextsTest(unittest.TestCase):
    def test_log_and_error_messages(self):
        found, checked = [], 0
        for path in Path(jellyneko.__file__).parent.glob("*.py"):
            for line, text in messages(ast.parse(path.read_text(encoding="utf-8"))):
                checked += 1
                if GERMAN.search(text):
                    found.append(f"{path.name}:{line} {text}")
        self.assertGreater(checked, 80)
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
