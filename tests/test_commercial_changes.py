"""COMMERCIAL_CHANGES: the ad-break hop only. Whole sequences through the Runner, one cycle every 20 s, asserting the full
per-cycle list of (reason, game on screen, why an ad-break hop did not fire). Single decider calls are not enough here: the
wait counts from the changer's arrival, however it got there, and that is only visible across several cycles.

Games: 1 and 2 are listed teams' games (1 the better one), 3 and 4 involve no listed team. The video detector is scripted:
`break_at(t)` says the game on screen is in a commercial break at time t."""
import pytest

from sim import Sim, configured, fb, runs

TIMES = list(range(0, 601, 20))


def two_listed(t, *, stop=False):
    """Game 1 (the better one, optionally at its scheduled stop) and game 2, both in play."""
    return [fb("1", t, stop=stop, play="End of Half" if stop else "Rush"),
            fb("2", t, wp=0.75, home_score=10, away_score=10, away_id="y")]


def logged_sequence(tmp_path, commercial, **kw):
    """The sequence of 2026-11-27: on game 1; it reaches its scheduled stop at 40 and the changer hops to game 2; the game
    resumes at 340 and the changer returns to it; from 360 the game on screen is in a break with game 2 in play."""
    sim = Sim(tmp_path, configured(commercial=commercial, **kw))
    sim.run(TIMES, lambda t: two_listed(t, stop=40 <= t < 340), lambda t: t >= 360)
    return sim.trace()


COMMON_START = [("initial", "1", None), ("still_best", "1", None), ("hop_halftime", "2", None)] \
    + runs(("hop_stay", "2", None, 4), ("hop_hold", "2", None, 10), ("hop_rerank", "1", None, 1))


def test_more_is_the_behaviour_before_the_setting_hops_at_once_and_returns_after_the_stay(tmp_path):
    got = logged_sequence(tmp_path, "more")
    assert got == COMMON_START + runs(
        ("hop", "2", None, 1),                  # 360: 20 s after arriving, in a break: the hop
        ("hop_stay", "2", None, 4),             # 380-440: never back within an ad pod's length
        ("hop_rerank", "1", None, 1),           # 460: the first cycle 90 s or more later
        ("still_best", "1", None, 3),           # 480-520: 180 s have not passed since the hop, so no second one
        ("hop", "2", None, 1),                  # 540: 180 s after the hop at 360
        ("hop_stay", "2", None, 3),
    ), got
    assert 460 - 360 >= 90                      # the return is no sooner than hop_min_stay_s


def test_normal_a_break_that_began_in_the_wait_is_never_hopped_however_long_it_lasts(tmp_path):
    """The break of the logged sequence begins at 360, 20 s after the return at 340, and runs to the end. At 520 the 180 s
    are over, but the break began inside them: no hop, and the log says why in a second, different value."""
    got = logged_sequence(tmp_path, "normal")
    arrived = 340                               # the return from the scheduled stop is an arrival
    assert got == COMMON_START + runs(
        ("still_best", "1", "on_game_wait", 8),         # 360-500: in a break with game 2 in play, and not hopping
        ("still_best", "1", "break_began_in_wait", 5),  # 520 (= 340 + 180) to 600: the wait is over, the break is old
    ), got
    assert 520 - arrived == 180
    assert "hop" not in [r for r, _, _ in got]


def test_never_does_not_hop_at_any_cycle_and_says_why(tmp_path):
    got = logged_sequence(tmp_path, "never")
    assert got == COMMON_START + runs(("still_best", "1", "commercial_changes_never", 13)), got
    assert "hop" not in [r for r, _, _ in got]


def test_the_scheduled_stop_hop_is_the_same_under_every_value(tmp_path):
    """The hop at 40 comes 40 s after the first pick, well inside `normal`'s 180 s wait, and still fires."""
    for commercial in ("never", "normal", "more"):
        assert logged_sequence(tmp_path, commercial)[:18] == COMMON_START, commercial


# -- 2: the wait counts from arrival, whatever brought the changer to the game ----------------------------------------
def test_normal_after_the_first_pick(tmp_path):
    sim = Sim(tmp_path, configured(commercial="normal"))
    sim.run(range(0, 261, 20), two_listed, lambda t: t in (40, 200))
    assert sim.trace() == runs(
        ("initial", "1", None, 1), ("still_best", "1", None, 1),
        ("still_best", "1", "on_game_wait", 1),      # 40: a break 40 s after arriving: no hop
        ("still_best", "1", None, 7),
        ("hop", "2", None, 1),                       # 200: a break 200 s after arriving: hop
        ("hop_stay", "2", None, 3),
    ), sim.trace()


def test_normal_after_a_better_tier_switch(tmp_path):
    """Game 3 (no listed team) is on from the start; the listed games go live at 60; after the dwell the changer moves up."""
    def games(t):
        return [fb("3", t, wp=0.9)] + (two_listed(t) if t >= 60 else [])
    sim = Sim(tmp_path, configured(commercial="normal"))
    sim.run(range(0, 861, 20), games, lambda t: t in (660, 820))
    assert sim.trace() == runs(
        ("initial", "3", None, 1), ("still_best", "3", None, 2), ("dwell", "3", None, 27),
        ("better_tier", "1", None, 1),               # 600
        ("still_best", "1", None, 2),
        ("still_best", "1", "on_game_wait", 1),      # 660: 60 s after arriving
        ("still_best", "1", None, 7),
        ("hop", "2", None, 1),                       # 820: 220 s after arriving
        ("hop_stay", "2", None, 2),
    ), sim.trace()


def test_normal_after_a_leverage_switch(tmp_path):
    """No listed teams: game 1 is a lopsided one; at 60 two closer games go live; the dwell ends at 600 and the changer
    moves to the closest, by leverage."""
    def games(t):
        return [fb("1", t, wp=0.9)] + ([fb("2", t, wp=0.5), fb("3", t, wp=0.8)] if t >= 60 else [])
    sim = Sim(tmp_path, configured(commercial="normal"), listed=())
    sim.run(range(0, 861, 20), games, lambda t: t in (640, 800))
    assert sim.trace() == runs(
        ("initial", "1", None, 1), ("still_best", "1", None, 2), ("dwell", "1", None, 27),
        ("leverage", "2", None, 1),                  # 600
        ("still_best", "2", None, 1),
        ("still_best", "2", "on_game_wait", 1),      # 640: 40 s after arriving
        ("still_best", "2", None, 7),
        ("hop", "3", None, 1),                       # 800: 200 s after arriving
        ("hop_stay", "3", None, 3),
    ), sim.trace()


# -- 3: a return from a hop is an arrival, and the next hop is gated by the interval and the wait ----------------------
BREAKS_3 = (200, 340, 380, 420, 480)


def test_normal_a_return_from_a_hop_is_an_arrival(tmp_path):
    sim = Sim(tmp_path, configured(commercial="normal"))
    sim.run(range(0, 561, 20), two_listed, lambda t: t in BREAKS_3)
    assert sim.trace() == runs(
        ("initial", "1", None, 1), ("still_best", "1", None, 9),
        ("hop", "2", None, 1),                       # 200: 200 s on game 1
        ("hop_stay", "2", None, 4),
        ("hop_rerank", "1", None, 1),                # 300: back on game 1, which is a new arrival
        ("still_best", "1", None, 3),                # 320-360: 340 is a break, but the interval (140 s since 200) says no,
                                                     # so the key stays empty: the interval held it, not the wait
        ("still_best", "1", "on_game_wait", 1),      # 380: the interval allows (180 s), the wait does not (80 s on game 1)
        ("still_best", "1", None, 1),
        ("still_best", "1", "on_game_wait", 1),      # 420: 120 s on game 1
        ("still_best", "1", None, 2),
        ("hop", "2", None, 1),                       # 480 = 300 + 180: both allow
        ("hop_stay", "2", None, 4),
    ), sim.trace()


def test_more_a_return_from_a_hop_is_gated_by_the_interval_alone(tmp_path):
    sim = Sim(tmp_path, configured(commercial="more"))
    sim.run(range(0, 561, 20), two_listed, lambda t: t in BREAKS_3)
    assert sim.trace() == runs(
        ("initial", "1", None, 1), ("still_best", "1", None, 9),
        ("hop", "2", None, 1),                       # 200
        ("hop_stay", "2", None, 4),
        ("hop_rerank", "1", None, 1),                # 300
        ("still_best", "1", None, 3),                # 320-360: the break at 340 is inside the 180 s interval: no hop
        ("hop", "2", None, 1),                       # 380: the interval ends, and `more` does not wait on the game
        ("hop_stay", "2", None, 4),
        ("hop_rerank", "1", None, 1),                # 480
        ("still_best", "1", None, 4),
    ), sim.trace()


# -- 4: `never` leaves the scheduled stop alone, stand-ins included ----------------------------------------------------
def stand_ins(t):
    """Game 1 (listed) is at its stop from 40 to 340; games 3 and 4 are the stand-ins, 4 overtaking 3 by leverage at 160."""
    stop = 40 <= t < 340
    c_wp, d_wp = (0.5, 0.7) if t < 160 else (0.9, 0.5)
    return [fb("1", t, stop=stop, play="End of Half" if stop else "Rush"),
            fb("3", t, wp=c_wp, home_score=10, away_score=10), fb("4", t, wp=d_wp, home_score=10, away_score=10)]


@pytest.mark.parametrize("commercial", ["never", "normal", "more"])
def test_a_full_scheduled_stop_goes_out_swaps_stand_ins_and_comes_back_under_every_value(tmp_path, commercial):
    sim = Sim(tmp_path, configured(commercial=commercial))
    sim.run(range(0, 461, 20), stand_ins)
    assert sim.seq() == runs(
        ("initial", "1", 1), ("still_best", "1", 1),
        ("hop_halftime", "3", 1),                    # 40: out to the best game in play
        ("hop_stay", "3", 4),
        ("hop_hold", "3", 1),
        ("hop_rerank", "4", 1),                      # 160: a stand-in replaced by a clearly better one
        ("hop_hold", "4", 8),
        ("hop_rerank", "1", 1),                      # 340: the status moves on, back to the game
        ("still_best", "1", 6),
    ), sim.seq()
    assert set(sim.blocked()) == {None}              # nothing was an ad-break hop that a setting held back


# -- 5: under `normal`, only a break that began after the wait ran out is hopped ----------------------------------------
def break_sim(tmp_path, commercial, times, break_at, games=two_listed):
    sim = Sim(tmp_path, configured(commercial=commercial))
    sim.run(times, games, break_at)
    return sim


def hops(sim, times):
    return [t for t, (r, _) in zip(times, sim.seq()) if r == "hop"]


def test_normal_a_break_from_40_s_to_180_s_is_not_hopped_at_180_s_or_after_and_the_log_value_changes_at_180(tmp_path):
    times = list(range(0, 561, 20))
    sim = break_sim(tmp_path, "normal", times, lambda t: 40 <= t <= 180 or t >= 400)
    assert hops(sim, times) == [400]                 # only the second break, which began at 400, long after the wait
    blocked = dict(zip(times, sim.blocked()))
    assert [blocked[t] for t in range(40, 180, 20)] == ["on_game_wait"] * 7
    assert blocked[180] == "break_began_in_wait"     # 180 s on the game: the wait is over, the break is not new
    assert blocked[200] is None                      # the break has ended


def test_normal_a_break_starting_at_170_s_and_lasting_to_300_s_is_never_hopped(tmp_path):
    times = list(range(0, 481, 10))
    sim = break_sim(tmp_path, "normal", times, lambda t: 170 <= t <= 300)
    assert hops(sim, times) == []
    blocked = dict(zip(times, sim.blocked()))
    assert blocked[170] == "on_game_wait"
    assert [blocked[t] for t in range(180, 301, 10)] == ["break_began_in_wait"] * 13
    assert set(sim.seq()[1:]) == {("still_best", "1")}


def test_normal_a_break_one_cycle_after_the_wait_is_hopped(tmp_path):
    times = list(range(0, 301, 20))
    sim = break_sim(tmp_path, "normal", times, lambda t: t >= 180)      # 180 s on the game: the wait is over at once
    assert hops(sim, times) == [180]


def test_normal_a_break_that_ends_for_a_cycle_inside_the_wait_is_a_new_break_after_it(tmp_path):
    """The run of break cycles is what counts: a gap of one cycle ends it, and the break after the gap began later."""
    times = list(range(0, 301, 20))
    sim = break_sim(tmp_path, "normal", times, lambda t: 100 <= t <= 160 or t >= 200)
    assert hops(sim, times) == [200]


def test_normal_leaving_the_game_ends_the_run_and_a_return_starts_a_new_stay(tmp_path):
    """On game 1 (arrived at 0) a break from 40 to 100 is not hopped. A break at 200 is (180 s on the game). On the return
    at 300 the wait starts again, and a break that begins at 320 is not hopped even though it lasts past 480."""
    times = list(range(0, 601, 20))
    sim = break_sim(tmp_path, "normal", times, lambda t: 40 <= t <= 100 or t == 200 or t >= 320)
    assert hops(sim, times) == [200]
    blocked = dict(zip(times, sim.blocked()))
    assert blocked[320] is None and blocked[380] == "on_game_wait"
    assert blocked[480] == "break_began_in_wait" and blocked[600] == "break_began_in_wait"


@pytest.mark.parametrize("brk,first", [(lambda t: 40 <= t <= 180, 40), (lambda t: 170 <= t <= 300, 170)])
def test_more_in_the_same_worlds_hops_at_once(tmp_path, brk, first):
    times = list(range(0, 481, 10))
    sim = break_sim(tmp_path, "more", times, brk)
    assert hops(sim, times)[0] == first
    assert "break_began_in_wait" not in sim.blocked() and "on_game_wait" not in sim.blocked()


def test_never_has_only_its_own_value(tmp_path):
    times = list(range(0, 481, 10))
    sim = break_sim(tmp_path, "never", times, lambda t: 40 <= t <= 300)
    assert hops(sim, times) == [] and set(sim.blocked()) == {None, "commercial_changes_never"}


# -- 6: the key is set only when there was a destination --------------------------------------------------------------
@pytest.mark.parametrize("commercial", ["never", "normal"])
def test_the_blocked_key_stays_empty_when_there_is_nowhere_to_hop_to(tmp_path, commercial):
    """A break at 60 with game 1 alone: nothing was held back, so nothing is blamed. With a game to hop to, `never` blames
    itself and `normal` blames the wait."""
    alone = Sim(tmp_path, configured(commercial=commercial))
    alone.run(range(0, 201, 20), lambda t: [fb("1", t)], lambda t: t == 60)
    assert set(alone.blocked()) == {None}
    with_dest = break_sim(tmp_path, commercial, list(range(0, 201, 20)), lambda t: t == 60)
    assert dict(zip(range(0, 201, 20), with_dest.blocked()))[60] == ("commercial_changes_never" if commercial == "never"
                                                                     else "on_game_wait")


# -- 7: `never` returns to the waited-on game when its status moves on, with or without a fresh play -------------------
@pytest.mark.parametrize("commercial", ["never", "normal", "more"])
def test_the_return_when_the_status_moves_on_does_not_need_a_fresh_play(tmp_path, commercial):
    """Game 1 is at its stop from 40 to 300 and its last play is the stale end of the half. At 300 the status moves on with no
    new play (the kickoff is not posted yet): the changer goes back at once, under every value."""
    def games(t):
        return [fb("1", t, stop=40 <= t < 300, play="End of Half" if 40 <= t < 300 else "Rush", fresh=t < 40),
                fb("2", t, wp=0.75, home_score=10, away_score=10, away_id="y")]
    sim = Sim(tmp_path, configured(commercial=commercial))
    sim.run(range(0, 401, 20), games)
    assert sim.seq() == runs(("initial", "1", 1), ("still_best", "1", 1), ("hop_halftime", "2", 1), ("hop_stay", "2", 4),
                             ("hop_hold", "2", 8), ("hop_rerank", "1", 1), ("still_best", "1", 5)), sim.seq()
