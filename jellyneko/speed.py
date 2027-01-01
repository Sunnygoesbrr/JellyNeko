"""Erkennt die Abspielgeschwindigkeit – Jellyfin meldet sie nicht direkt.

So geht's: Der Player meldet dem Server regelmäßig seine echte Position
("Check-in", je nach Player alle ~2 s bis ~10 s). Dazwischen zählt der Server
einfach mit 1x weiter. Aus zwei Check-ins ergibt sich das Tempo:
12,5 s Video in 10 s echter Zeit = 1.25x.
"""

import logging

log = logging.getLogger(__name__)

SPEEDS = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0, 4.0)  # übliche Player-Stufen
# So weit darf eine Messung von einer Stufe abweichen. Wächst mit dem Tempo mit: bei 4x streuen
# die Messungen um ±0,15 (3.85–4.1), bei 1x nur um ein paar Hundertstel.
TOLERANCE = 0.03
TOLERANCE_REL = 0.06
MIN_GAP = 2.0         # Check-ins näher beieinander sind zu ungenau
MAX_GAP = 30.0        # weiter auseinander = zwischendurch war was (Pause, Verbindung weg)
WINDOW = 8.0          # über so viele Sekunden messen (länger = ruhiger, v. a. bei kurzen Check-in-Abständen)
MAX_BEND = 0.5        # so viele Sekunden darf ein Check-in neben der Geraden liegen, sonst wurde gespult/umgestellt
CARRY_OVER = 60.0     # Tempo in die nächste Folge mitnehmen, wenn sie spätestens so viele Sekunden danach läuft


class PauseCheck:
    """Korrigiert ein falsches Pause-Flag des Players anhand der gemeldeten Position.

    Manche Player (z. B. Jellyfin Desktop 2.0-dev) melden "pausiert", obwohl das Video läuft – oder
    umgekehrt. Die Position bei jedem Check-in lügt aber nicht:
      - Position läuft in Echtzeit weiter (0.2x–5x)  -> spielt
      - Position steht still                         -> pausiert
    Wechselt das Flag (echtes Pause/Play), gilt es sofort – gemessen wird dann neu ab diesem Moment.
    Erst wenn ein späterer Check-in dem Flag widerspricht, wird korrigiert.
    """

    def __init__(self) -> None:
        self._item: str | None = None
        self._flag: bool | None = None                   # zuletzt gemeldetes Pause-Flag
        self._last: tuple[float, float] | None = None   # (Check-in, Position zum Check-in)
        self._moving: bool | None = None                 # None = noch keine Messung seit dem letzten Wechsel
        self._told = False                               # Korrektur nur einmal ins Log schreiben

    def correct(self, pb) -> None:
        if pb.item_id != self._item or pb.paused != self._flag:
            self._item, self._flag, self._last, self._moving = pb.item_id, pb.paused, None, None
        if pb.checkin is None:
            return
        # Läuft es laut Server, rechnet er seit dem Check-in mit 1x weiter – das abziehen.
        position = pb.position if pb.paused else pb.position - (pb.fetched_at - pb.checkin)
        if self._last is None or pb.checkin - self._last[0] > MAX_GAP:
            self._last = (pb.checkin, position)
        elif pb.checkin - self._last[0] >= MIN_GAP:      # neuer Check-in
            gap, moved = pb.checkin - self._last[0], position - self._last[1]
            self._last = (pb.checkin, position)
            if 0.2 * gap <= moved <= 5 * gap:
                self._moving = True
            elif abs(moved) < 0.5:
                self._moving = False
            # sonst gespult -> keine neue Aussage
        if self._moving is not None and self._moving == pb.paused:
            if not self._told:
                log.info("Player reports %s, but the position says %s; using the position.",
                         "paused" if pb.paused else "playing", "playing" if self._moving else "paused")
                self._told = True
            pb.paused = not self._moving
        else:
            self._told = False


class SpeedMeter:
    """Misst laufend mit, auch mitten in der Folge.

    Gleichmäßiges Abspielen ergibt eine Gerade (Position über Zeit), ihre Steigung ist das Tempo. Ein neues
    Tempo gilt erst, wenn mindestens drei Check-ins auf einer Geraden liegen – sonst sähe z. B. 10 s Vorspulen
    innerhalb von 10 s wie "2x" aus. Passt es nicht, bleibt alles Gemessene stehen und das Fenster rutscht weiter.
    (Früher wurde dann alles verworfen; die nächste Messung war kürzer, ungenauer und scheiterte oft wieder.)

    Bei einer neuen Folge wird das Tempo nur mitgenommen, wenn sie direkt weiterläuft
    (gleiche Serie + Staffel, höchstens CARRY_OVER Sekunden Lücke) – z. B. Specials am Stück auf 4x.
    Sonst geht's mit 1x los: nach 4x-Clips eine normale Folge auf 1.5x würde sonst mit 4x gerechnet.
    """

    def __init__(self) -> None:
        self.speed = 1.0
        self._item: str | None = None
        self._group: tuple | None = None                 # (Serie, Staffel) der aktuellen Folge
        self._last_playing = 0.0                         # wann zuletzt etwas lief (PC-Uhr)
        self._samples: list[tuple[float, float]] = []   # (Check-in, Position zum Check-in), älteste zuerst
        self._candidate: float | None = None

    def update(self, pb) -> float:
        if pb.item_id != self._item:          # neue Folge: neu messen
            group = (pb.title, pb.season)
            if self.speed != 1.0 and (group != self._group or pb.fetched_at - self._last_playing > CARRY_OVER):
                log.info("New episode: playback speed is 1x until it is measured again.")
                self.speed = 1.0
            self._item, self._group, self._samples, self._candidate = pb.item_id, group, [], None
        if pb.paused or pb.checkin is None:
            self._samples = []
            return self.speed
        self._last_playing = pb.fetched_at

        # Position zum Check-in-Zeitpunkt. Der Server rechnet seit dem Check-in mit 1x weiter,
        # das ziehen wir wieder ab. Uhr-Unterschiede PC/Server heben sich in der Differenz auf.
        sample = (pb.checkin, pb.position - pb.fetched_at + pb.checkin)
        if not self._samples:
            self._samples = [sample]
            return self.speed
        if sample[0] - self._samples[-1][0] < MIN_GAP:   # noch kein (brauchbarer) neuer Check-in
            return self.speed
        if sample[0] - self._samples[-1][0] > MAX_GAP:   # zwischendurch war was -> neu anfangen
            self._samples = [sample]
            return self.speed

        self._samples.append(sample)
        while len(self._samples) > 3 and sample[0] - self._samples[1][0] >= WINDOW:
            self._samples.pop(0)
        step = self._switched() or self._steady()
        if step is None:
            return self.speed
        if step == self.speed:
            self._candidate = None
        elif self._rare() or step == self._candidate:   # close check-ins: confirm once more
            log.info("Playback speed: %gx", step)
            self.speed, self._candidate = step, None
        else:
            self._candidate = step
        return self.speed

    def _steady(self) -> float | None:
        """Speed if all check-ins in the window lie on one line, otherwise None (seeked, or changed in between)."""
        points = self._samples
        if len(points) < 3 or points[-1][0] - points[0][0] < WINDOW:
            return None
        mid_t, mid_p = sum(t for t, _ in points) / len(points), sum(p for _, p in points) / len(points)
        rate = sum((t - mid_t) * (p - mid_p) for t, p in points) / sum((t - mid_t) ** 2 for t, _ in points)
        if max(abs(p - mid_p - rate * (t - mid_t)) for t, p in points) > MAX_BEND:
            return None
        return _step(rate)

    def _switched(self) -> float | None:
        """Players that check in rarely (about every 10 s): one interval between the old and the new speed,
        followed by one at the new speed, already proves the change. Seeking does not look like that."""
        if not self._rare():
            return None
        (t0, p0), (t1, p1), (t2, p2) = self._samples[-3:]
        before, now = (p1 - p0) / (t1 - t0), _step((p2 - p1) / (t2 - t1))
        mixed = min(self.speed, now or 0) < before < max(self.speed, now or 0)
        return now if now and mixed and abs(before - self.speed) > _tolerance(self.speed) else None

    def _rare(self) -> bool:
        """Were the last two intervals long enough to count as two separate measurements?"""
        times = [t for t, _ in self._samples[-3:]]
        return len(times) == 3 and min(times[1] - times[0], times[2] - times[1]) >= WINDOW - 1


def _step(rate: float) -> float | None:
    """The player setting that fits the measured speed."""
    step = min(SPEEDS, key=lambda s: abs(s - rate))
    return step if abs(step - rate) <= _tolerance(step) else None


def _tolerance(step: float) -> float:
    return TOLERANCE + TOLERANCE_REL * step
