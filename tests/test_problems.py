"""Zuordnungs-Meldungen: voller Text zum Kopieren, Sammeln, Erledigen, Speichern – und die NFO-Prüfungen.

Kein Netz: MAL-Einträge liegen vorab im (Temp-)Cache, wie in test_anime.py.
"""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jellyneko import sound
from jellyneko.problems import HINT, Problem, ProblemStore
from tests import test_anime
from tests.test_anime import special


def opm_problem(code: str = "special", **changes) -> Problem:
    pb = special(4, "Der Ninja, der viel zu verkorkst ist")
    pb.original_title = "Hitorigoto ga Sugiru Ninja"
    pb.path = "/media/Anime/One-Punch Man/Season 00/One-Punch Man - S00E04.mkv"
    problem = Problem.from_playback(code, pb, searched=["Der Ninja, der viel zu verkorkst ist"],
                                    candidates=["One Punch Man Specials · MAL 31772 · AniList 21416 · SPECIAL, 6 Folgen"],
                                    shown="https://myanimelist.net/anime/30276")
    for name, value in changes.items():
        setattr(problem, name, value)
    return problem


class ProblemTextTest(unittest.TestCase):
    def test_text_hat_alles_zum_weiterschicken(self):
        text = opm_problem().text()
        for part in ("Special not found", "One-Punch Man", "S00E04 – Der Ninja, der viel zu verkorkst ist",
                     "Hitorigoto ga Sugiru Ninja", "Season 00/One-Punch Man - S00E04.mkv", "Jellyfin ID:", "E4",
                     "Tvdb 293088", "no <uniqueid> in the NFO", "MAL 31772 · AniList 21416 · SPECIAL, 6 Folgen",
                     "episode count", '<uniqueid type="myanimelist">MAL-ID</uniqueid>',
                     "https://myanimelist.net/anime.php?q=One-Punch%20Man&cat=anime"):
            self.assertIn(part, text)

    def test_mehrzeilige_werte_sind_eingerueckt(self):
        lines = opm_problem().text().splitlines()
        nfo = next(line for line in lines if 'type="myanimelist_episode"' in line)
        self.assertTrue(nfo.startswith("  ") and nfo.strip().startswith("<uniqueid"))

    def test_film_ohne_folge(self):
        problem = opm_problem("nichts", kind="Movie", season=None, episode=None, episode_title=None)
        self.assertEqual(problem.where, "")
        self.assertIn("(movie)", problem.text())
        self.assertNotIn("Episode:", problem.text())


class ProblemStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name, "zuordnung.json")
        self.store = ProblemStore(self.path)
        self.new = mock.Mock()
        self.store.on_new = self.new

    def test_gleiche_meldung_nur_einmal_melden(self):
        self.assertTrue(self.store.report(opm_problem()))
        self.assertFalse(self.store.report(opm_problem()))
        self.new.assert_called_once()
        self.assertEqual([p.count for p in self.store.items()], [2])

    def test_erledigt_wenn_folge_spaeter_passt(self):
        self.store.report(opm_problem("special"))
        self.store.report(opm_problem("nfo_ohne_folge"))
        pb = special(4, "Der Ninja, der viel zu verkorkst ist")
        self.store.settle(pb, {"nfo_ohne_folge"})          # Special passt jetzt, nur die Folge fehlt noch
        self.assertEqual([p.code for p in self.store.items()], ["nfo_ohne_folge"])
        self.store.settle(pb, set())                       # alles sauber
        self.assertEqual(self.store.items(), [])

    def test_andere_folgen_bleiben(self):
        self.store.report(opm_problem())
        self.store.settle(special(5, "Road to Hero"), set())
        self.assertEqual(len(self.store.items()), 1)

    def test_nichts_gefunden_nur_einmal_pro_staffel(self):
        def episode(number):
            pb = special(number, f"Folge {number}")
            pb.season = 1
            return Problem.from_playback("nichts", pb)

        self.assertTrue(self.store.report(episode(1)))
        self.assertFalse(self.store.report(episode(2)))   # gleiche Staffel -> kein neuer Ping
        self.assertEqual(self.store.items()[0].where, "S01E02")   # zeigt die zuletzt gesehene Folge
        pb = special(3, "Folge 3")
        pb.season = 1
        self.store.settle(pb, set())                      # Staffel jetzt gefunden -> erledigt
        self.assertEqual(self.store.items(), [])

    def test_uebersteht_neustart(self):
        self.store.report(opm_problem())
        again = ProblemStore(self.path)
        self.assertEqual(again.items()[0].text(), self.store.items()[0].text())

    def test_kaputte_datei_ist_egal(self):
        self.path.write_text("{kaputt", encoding="utf-8")
        self.assertEqual(ProblemStore(self.path).items(), [])

    def test_zaehlt_probleme_und_hinweise(self):
        self.store.report(opm_problem("special"))
        self.store.report(opm_problem("backup"))
        self.assertEqual(self.store.counts(), (1, 1))
        self.assertEqual(opm_problem("backup").info.level, HINT)


class NfoCheckTest(test_anime.NfoIdTest):
    """Die NFO-Prüfungen – gleiche Testdaten wie test_anime.NfoIdTest (dessen Tests laufen hier nicht nochmal)."""

    def codes(self) -> set[str]:
        return {p.code for p in self.lookup.problems.items()}

    def test_folge_groesser_als_eintrag(self):
        self.lookup.find(special(4, "Der Ninja, der viel zu verkorkst ist", myanimelist=31772, myanimelist_episode=9))
        self.assertEqual(self.codes(), {"nfo_folge"})
        self.assertIn("NFO says episode 9", self.lookup.problems.items()[0].detail)

    def test_folge_fehlt_bei_sammel_eintrag(self):
        self.lookup.find(special(4, "Der Ninja, der viel zu verkorkst ist", myanimelist=31772))
        self.assertEqual(self.codes(), {"nfo_ohne_folge"})

    def test_meldung_verschwindet_nach_neuer_nfo(self):
        self.lookup.find(special(4, "Der Ninja, der viel zu verkorkst ist", myanimelist=31772))
        self.lookup.find(special(4, "Der Ninja, der viel zu verkorkst ist", myanimelist=31772, myanimelist_episode=3))
        self.assertEqual(self.codes(), set())

    def test_einzel_special_ohne_folge_ist_ok(self):
        self.lookup.find(special(1, "Road to Hero", myanimelist=31704))   # Eintrag hat nur 1 Folge
        self.assertEqual(self.codes(), set())


for _name in [n for n in vars(test_anime.NfoIdTest) if n.startswith("test_")]:
    setattr(NfoCheckTest, _name, None)   # geerbte Tests nicht doppelt laufen lassen


class SoundTest(unittest.TestCase):
    def test_auswahl(self):
        self.assertEqual(list(sound.choices({}))[:2], ["aus", "ping"])
        self.assertEqual(sound.choices({"meldungen": {"ton": "D:\\x\\nyan.wav"}})["D:\\x\\nyan.wav"], "Custom: nyan.wav")

    def test_aus_spielt_nichts(self):
        with mock.patch.object(sound.winsound, "PlaySound") as play:
            sound.play("aus")
            sound.play("")
            play.assert_not_called()
            sound.play("ping")
            play.assert_called_once()


if __name__ == "__main__":
    unittest.main()
