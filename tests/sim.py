"""A whole-sequence harness: a real `Runner` fed by a scripted scoreboard, one cycle per call, with the log read back.
The sequence tests assert the full list of (reason, game) the changer went through, not single decider calls."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from conftest import make_game
from whiparound.breaks import VideoEvent
from whiparound.runner import Runner

T0 = datetime(2026, 10, 17, 20, 0, tzinfo=timezone.utc)
ND, PSU = "Notre Dame Fighting Irish", "Penn State Nittany Lions"


class MemLog:
    """The log, kept in memory: the same records `JsonlLog` writes, without the file and the echo to stdout."""
    def __init__(self):
        self.records = []

    def write(self, event: str, **fields) -> dict:
        rec = {"event": event, **fields}
        self.records.append(rec)
        return rec


class FakeEspn:
    def __init__(self):
        self.games = []

    def scoreboard(self, dates):
        return list(self.games)

    def rankings(self):
        return {}


class FakeTeamarr:
    def __init__(self, rows):
        self.rows = rows

    def managed(self):
        return self.rows


class FakeDetector:
    """Stands in for the video detector: while `on`, a long black frame that ended an instant ago, which is a break."""
    def __init__(self):
        self.on, self.at = False, T0

    def events(self, since):
        if not self.on:
            return []
        return [VideoEvent("black", self.at - timedelta(seconds=1.1), self.at - timedelta(seconds=0.1), 1.0)]

    def stop(self):
        pass


def row(eid, home, away, league="college-football"):
    return {"event_id": eid, "league": league, "dispatcharr_channel_id": 1000 + int(eid), "tvg_id": f"t{eid}",
            "home_team": home, "away_team": away, "channel_name": f"c{eid}"}


# Event 1 is the first listed team's game, 2 the second listed team's, 3 and 4 involve no listed team.
ROWS = [row("1", "Home", ND), row("2", "X", PSU), row("3", "Z", "Y"), row("4", "P", "Q")]


class Sim:
    def __init__(self, tmp_path, params, rows=ROWS, listed=(ND, PSU), sport=None, cycle_s=20):
        from whiparound.sport import NCAAF
        self.espn, self.detector, self.log = FakeEspn(), FakeDetector(), MemLog()
        listed_file = tmp_path / "listed.txt"
        listed_file.write_text("\n".join(listed) + "\n")
        self.runner = Runner(espn=self.espn, teamarr=FakeTeamarr(rows), dispatcharr=None, discord_http=None, webhook="",
                             log=self.log, params=params, listed_path=listed_file, channel_id=None, dry_run=True,
                             cycle_s=cycle_s, delay_s=0, docket_refresh_s=600, rankings_refresh_s=21600,
                             tz=ZoneInfo("America/New_York"), sport=sport or NCAAF)
        self.runner.detector = self.detector     # the video detector, scripted
        self.cycle_s = cycle_s

    def cycle(self, at: int, games, in_break: bool = False):
        self.espn.games = list(games)
        self.detector.on, self.detector.at = in_break, T0 + timedelta(seconds=at)
        self.runner.cycle(T0 + timedelta(seconds=at))

    def run(self, script, games_at, break_at=lambda t: False):
        """One cycle per time in `script`; `games_at(t)` is the scoreboard at t, `break_at(t)` whether the video says the
        game on screen is in a break."""
        for t in script:
            self.cycle(t, games_at(t), break_at(t))
        return self.seq()

    def cycles(self):
        return [x for x in self.log.records if x["event"] == "cycle"]

    def seq(self):
        """The full per-cycle list of (reason, game on screen)."""
        return [(c["reason"], c["pick"]["event_id"] if c["pick"] else None) for c in self.cycles()]

    def decided(self):
        """Whether the game on screen was decided, per cycle."""
        return [c["pick"]["decided"] if c["pick"] else None for c in self.cycles()]

    def blocked(self):
        """The `ad_hop_blocked_by` key of the `hop` object, per cycle."""
        return [c["hop"].get("ad_hop_blocked_by", "absent") for c in self.cycles()]

    def trace(self):
        """(reason, game, ad_hop_blocked_by) per cycle."""
        return [(r, g, b) for (r, g), b in zip(self.seq(), self.blocked())]


def fb(eid, at, *, stop=False, period=2, wp=0.5, home_score=10, away_score=13, play="Rush", fresh=True, play_id=None, **kw):
    """A football game at time `at`. A fresh game posts a new play every cycle (so it is in play); a stale one keeps `play_id`."""
    return make_game(eid, period=period, clock_s=0.0 if stop else 400.0, home_wp=wp, status_type_id="23" if stop else "2",
                     home_score=home_score, away_score=away_score, last_play_type=play,
                     last_play_id=(f"{eid}-{at}" if fresh else (play_id or f"{eid}-stale")), **kw)


def hk(eid, at, *, stop=False, period=1, clock_s=600.0, home_score=0, away_score=0, play="Shot", fresh=True, **kw):
    """A hockey game (NHL rules, no ESPN win probability: the Poisson model supplies it)."""
    from whiparound.sport import NHL
    g = make_game(eid, period=period, clock_s=0.0 if stop else clock_s, home_wp=None, status_type_id="22" if stop else "2",
                  home_score=home_score, away_score=away_score, last_play_type=play,
                  last_play_id=(f"{eid}-{at}" if fresh else f"{eid}-stale"), **kw)
    return replace(g, rules=NHL.rules)


def configured(channel="normal", commercial="normal", sport=None, **env):
    """The sport's Params the way a process starts: through `configure_params` with the settings in the environment."""
    from whiparound.runner import configure_params
    from whiparound.sport import NCAAF
    return configure_params(sport or NCAAF, {"CHANNEL_CHANGES": channel, "COMMERCIAL_CHANGES": commercial, **env}, MemLog())


def runs(*parts):
    """Run-length notation for an expected list. Each part ends with its count: runs(("still_best", "1", 3), ("hop", "2", 1))
    is three still_best on game 1, then one hop to game 2. A part may carry a value before the count (the
    `ad_hop_blocked_by` key or the decided flag), and then so do the items: ("still_best", "1", "on_game_wait", 8)."""
    out = []
    for *item, n in parts:
        out += [tuple(item)] * n
    return out
