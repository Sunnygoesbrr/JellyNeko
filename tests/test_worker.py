"""Hauptschleife: Folgenwechsel-Puffer, Pausen, Standby, Drossel – mit nachgebautem Jellyfin und Discord."""

import copy
import unittest
from unittest import mock

import requests

from jellyneko import worker as W
from jellyneko.config import DEFAULTS
from jellyneko.jellyfin import Playback
from jellyneko.problems import ProblemStore

SERVER_DOWN = "server_down"   # statt einer Wiedergabe: Server antwortet nicht


class FakeConfig:
    def __init__(self, puffer: int) -> None:
        self.data = copy.deepcopy(DEFAULTS)
        self.data["discord"].update(folgenwechsel_puffer=puffer, tempo_erkennen=False, application_id="1")
        self.data["jellyfin"]["bibliotheken"] = ["Anime"]
        self.error = None

    def reload_if_changed(self) -> bool:
        return False

    def missing(self) -> list:
        return []

    def value(self, *_) -> str:
        return ""


class FakeJellyfin:
    playing = None

    def find_playback(self, *_):
        if self.playing == SERVER_DOWN:
            raise requests.Timeout("Testaussetzer")
        return self.playing, []

    def poster_urls(self, *_):
        return []


class FakeDiscord:
    client_id, user, connected = "1", "Test", True

    def __init__(self) -> None:
        self.sent: list = []   # [(Zeit, Aktivität)]

    def set_activity(self, activity) -> None:
        self.sent.append((W.time.time(), activity))

    def close(self) -> None:
        pass


class FakeAnime:
    def __init__(self, *_) -> None:
        self.asked: list[str] = []   # wonach gefragt wurde (Titel)

    def configure(self, *_) -> None:
        pass

    def find(self, pb):
        self.asked.append(pb.title)
        return None

    def services(self) -> list:
        return []


class FakeMedia(FakeAnime):
    def find(self, pb, _jellyfin):
        self.asked.append(pb.title)
        return None


class WorkerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = 1000.0
        for patch in (mock.patch.object(W.time, "time", lambda: self.clock),
                      mock.patch.object(W, "AnimeLookup", FakeAnime),   # kein echter Cache
                      mock.patch.object(W, "MediaLookup", FakeMedia)):
            patch.start()
            self.addCleanup(patch.stop)
        self.worker = self.make()

    def make(self, puffer: int = 15) -> W.Worker:
        worker = W.Worker(FakeConfig(puffer))
        worker._jellyfin, worker._discord = FakeJellyfin(), FakeDiscord()
        worker.problems = worker._check.problems = ProblemStore()   # keep tests out of the real cache
        return worker

    def episode(self, number: int, paused: bool = False) -> Playback:
        return Playback(item_id=f"E{number}", kind="Episode", title="One-Punch Man", episode_title=f"Titel {number}",
                        season=1, episode=number, runtime=1440, position=100, paused=paused, fetched_at=self.clock,
                        library="Anime")

    def tick(self, playing, seconds: float = 3, worker: W.Worker | None = None) -> None:
        """Eine Runde: playing = Folgennummer, (Nummer, "pause"), None (nichts) oder SERVER_DOWN."""
        worker = worker or self.worker
        if isinstance(playing, int):
            playing = self.episode(playing)
        elif isinstance(playing, tuple):
            playing = self.episode(playing[0], paused=True)
        worker._jellyfin.playing = playing
        worker._tick()
        self.clock += seconds

    def shown(self, worker: W.Worker | None = None) -> list[str]:
        """Alles, was an Discord ging: "None" = entfernt, sonst Zeile 2."""
        return ["None" if a is None else a["state"] for _, a in (worker or self.worker)._discord.sent]

    # ---------- Folgenwechsel-Puffer ----------

    def test_folgenwechsel_ohne_aussetzer(self):
        with self.assertLogs("jellyneko.worker", "INFO") as logs:
            for playing in (5, 5, None, 6, 6):
                self.tick(playing)
        self.assertNotIn("None", self.shown())
        self.assertEqual([("S01E05" in s, "S01E06" in s) for s in self.shown()], [(True, False), (False, True)])
        self.assertTrue(any("keeping the display" in line for line in logs.output), "The episode gap should be logged")

    def test_aufgehoert_verschwindet_nach_puffer(self):
        self.tick(5)
        for _ in range(4):                              # 12 s nichts
            self.tick(None)
        self.assertNotIn("None", self.shown())
        for _ in range(2):                              # 18 s nichts
            self.tick(None)
        self.assertEqual(self.shown()[-1], "None")

    def test_puffer_null_entfernt_sofort(self):
        worker = self.make(puffer=0)
        self.tick(5, worker=worker)
        self.tick(None, worker=worker)
        self.assertEqual(self.shown(worker)[-1], "None")

    def test_server_aussetzer_bleibt_stehen(self):
        for playing in (5, SERVER_DOWN, 5):
            self.tick(playing)
        self.assertNotIn("None", self.shown())

    def test_anzeige_pausiert_ist_sofort_weg(self):
        self.tick(5)
        self.worker.sharing = False
        self.tick(5)
        self.assertEqual(self.shown()[-1], "None")

    def test_removing_all_libraries_clears_activity_immediately(self):
        self.tick(5)
        self.worker.config.data["jellyfin"]["bibliotheken"] = []
        self.tick(None)
        self.assertEqual(self.shown()[-1], "None")

    # ---------- Pausen ----------

    def test_lange_pause_wird_ausgeblendet(self):
        for _ in range(22):                             # 22 Min. pausiert (Standard: nach 20 ausblenden)
            self.tick((5, "pause"), seconds=60)
        self.assertEqual(self.shown()[-1], "None")

    def test_standby_alte_pause_kommt_nicht_zurueck(self):
        for _ in range(22):
            self.tick((5, "pause"), seconds=60)
        before = len(self.shown())
        self.tick(SERVER_DOWN)                          # PC wacht auf, Netz noch nicht da
        for _ in range(5):
            self.tick((5, "pause"))
        self.assertEqual(len(self.shown()), before, "die alte Pause darf nicht wieder auftauchen")

        self.tick(5)                                    # weiterschauen -> sofort wieder da
        self.assertNotIn("Pausiert", self.shown()[-1])
        self.tick((5, "pause"))                         # neue Pause -> wird wieder angezeigt
        self.assertIn("Paused", self.shown()[-1])

    # ---------- Drossel ----------

    def test_drossel_max_5_updates_pro_20_s(self):
        with self.assertLogs("jellyneko.worker", "INFO") as logs:
            for i in range(12):                         # Pause/Play-Flackern alle 3 s
                self.tick((5, "pause") if i % 2 else 5)
        times = [t for t, _ in self.worker._discord.sent]
        worst = max(sum(1 for u in times if t <= u < t + W.RATE_WINDOW) for t in times)
        self.assertLessEqual(worst, W.RATE_LIMIT)
        # Gestaut wird bei 15 s und 18 s – im Log steht das aber nur einmal
        self.assertEqual(sum("many changes" in line for line in logs.output), 1)

        self.tick(5, seconds=21)                        # danach kommt der neueste Stand an
        self.tick(5)
        self.assertNotIn("Pausiert", self.shown()[-1])

    # ---------- Arten: jede Art fragt nur ihre eigene Quelle ----------

    def film(self, library: str = "Filme") -> Playback:
        return Playback(item_id="M1", kind="Movie", title="Der unglaubliche Hulk", year=2008, rating=6.266,
                        genres=["Science Fiction", "Action"], runtime=6720, position=600, fetched_at=self.clock,
                        library=library, provider_ids={"Imdb": "tt0800080", "Tmdb": "1724"})

    def test_film_fragt_nie_die_anime_suche(self):
        self.tick(self.film())
        self.assertEqual(self.worker._anime.asked, [])
        self.assertEqual(self.worker._media.asked, ["Der unglaubliche Hulk"])
        sent = self.worker._discord.sent[-1][1]
        self.assertEqual(sent["state"], "📅 2008 • ⭐ 6.3 • 🎭 Science Fiction, Action")
        self.assertEqual([b["label"] for b in sent["buttons"]], ["IMDb", "Letterboxd"])
        self.assertIn("Film", self.worker.status.info)

    def test_anime_bibliothek_fragt_nur_die_anime_suche(self):
        self.tick(5)
        self.assertEqual(self.worker._anime.asked, ["One-Punch Man"])
        self.assertEqual(self.worker._media.asked, [])

    def test_art_aus_der_config_gewinnt(self):
        self.worker.config.data["arten"] = {"Filme": "anime"}   # z. B. Ghibli-Filme in „Filme“
        self.tick(self.film())
        self.assertEqual(self.worker._anime.asked, ["Der unglaubliche Hulk"])
        self.assertEqual(self.worker._media.asked, [])


if __name__ == "__main__":
    unittest.main()
