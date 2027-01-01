"""Playback speed: found quickly, and never mistaken for seeking."""

import random
import unittest
from types import SimpleNamespace

from jellyneko.speed import SpeedMeter


def watch(position, checkins, until, noise=0.0, seed=1):
    """Play back position(t) with the given check-in times, polling every 3 s. Returns [(time, shown speed)]."""
    rng, meter, shown = random.Random(seed), SpeedMeter(), []
    reported = {c: position(c) + rng.gauss(0, noise) for c in checkins}
    for t in range(0, until, 3):
        last = max((c for c in checkins if c <= t), default=None)
        if last is not None:
            shown.append((t, meter.update(SimpleNamespace(
                item_id="e1", title="Show", season=1, paused=False, checkin=1000.0 + last, fetched_at=1000.0 + t,
                position=reported[last] + t - last))))
    return shown


class SpeedTest(unittest.TestCase):
    def test_start_at_higher_speed(self):
        for gap in (2, 3, 5, 10):
            shown = watch(lambda t: 1.5 * t, range(0, 60, gap), 60)
            self.assertEqual({v for _, v in shown}, {1.0, 1.5}, gap)
            self.assertLessEqual(next(t for t, v in shown if v == 1.5), 21, gap)

    def test_change_during_an_episode(self):
        for gap in (2, 3, 5, 10):
            for change in (60, 62, 64, 67):
                shown = watch(lambda t: t + max(0, t - change), range(0, 120, gap), 120)
                self.assertLessEqual(next(t for t, v in shown if v == 2.0) - change, 24, (gap, change))
                self.assertEqual(shown[-1][1], 2.0)

    def test_seeking_is_not_a_speed(self):
        for gap in (2, 3, 5, 10):
            for jump in (10, 15, 30, 85, -10):
                with self.subTest(gap=gap, jump=jump):
                    checkins = sorted({*range(0, 120, gap), 61})   # players report a seek right away
                    shown = watch(lambda t: t + (jump if t >= 61 else 0), checkins, 120)
                    self.assertEqual({v for _, v in shown}, {1.0})

    def test_uneven_reports_do_not_block_the_measurement(self):
        """Formerly one bad value threw everything away, and the right speed could take minutes."""
        for seed in range(30):
            shown = watch(lambda t: 1.5 * t, range(0, 90, 3), 90, noise=0.25, seed=seed)
            self.assertEqual(shown[-1][1], 1.5, seed)


if __name__ == "__main__":
    unittest.main()