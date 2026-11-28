"""Both settings at once, away from the default pairing. Whole sequences through the Runner, one cycle every 20 s.

Games 1 and 2 are both listed teams' games. Game 1 is 3 points up at 98 % from 100 (the first half): decided under the
ordinary rule, kept under `fewer`. Game 2 is level and in play throughout. A video break is on at 140 and at 200."""
from sim import Sim, configured, fb

TIMES = list(range(0, 1201, 20))


def games(t):
    hi = t >= 100
    return [fb("1", t, period=2, wp=0.975 if hi else 0.5, home_score=13 if hi else 10, away_score=10),
            fb("2", t, period=2, wp=0.6, home_score=10, away_score=10, away_id="y")]


def run(tmp_path, channel, commercial):
    sim = Sim(tmp_path, configured(channel=channel, commercial=commercial))
    sim.run(TIMES, games, lambda t: t in (140, 200))
    return sim


def first(sim, reason):
    return next((t for t, (r, _) in zip(TIMES, sim.seq()) if r == reason), None)


def test_fewer_with_never_keeps_the_game_900_s_and_hops_for_no_commercial(tmp_path):
    """Kept under `fewer` (decided False the whole first half), left by leverage only when the 900 s stay is over, and the two
    breaks, with game 2 to hop to, say `never` is why nothing happened."""
    sim = run(tmp_path, "fewer", "never")
    assert "hop" not in [r for r, _ in sim.seq()]
    blocked = dict(zip(TIMES, sim.blocked()))
    assert blocked[140] == blocked[200] == "commercial_changes_never"
    assert all(d is False for d in sim.decided()[:45])             # 1 is on screen to 880 and never called decided
    assert sim.seq()[44:46] == [("dwell", "1"), ("leverage", "2")] and first(sim, "leverage") == 900


def test_normal_with_never_leaves_after_600_s_when_the_game_is_decided(tmp_path):
    """The same world without `fewer`: game 1 is decided from 100, so the wait for a better game is the 600 s dwell and the
    reason is the level."""
    sim = run(tmp_path, "normal", "never")
    assert first(sim, "better_tier") == 600 and "hop" not in [r for r, _ in sim.seq()]


def test_more_with_normal_leaves_after_300_s_and_hops_only_after_the_wait(tmp_path):
    """The break at 140 is 140 s into the stay: held (the log says the wait). The break at 200 is 200 s in: hopped."""
    sim = run(tmp_path, "more", "normal")
    blocked = dict(zip(TIMES, sim.blocked()))
    assert blocked[140] == "on_game_wait"
    assert first(sim, "hop") == 200 and first(sim, "better_tier") is None   # the hop to game 2 comes before the dwell is over


def test_more_with_never_leaves_after_300_s_whatever_the_breaks_say(tmp_path):
    sim = run(tmp_path, "more", "never")
    assert first(sim, "better_tier") == 300 and "hop" not in [r for r, _ in sim.seq()]
    assert dict(zip(TIMES, sim.blocked()))[140] == "commercial_changes_never"
