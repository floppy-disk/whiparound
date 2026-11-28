"""CHANNEL_CHANGES: leaving for a better game. Whole sequences through the Runner, one cycle every 20 s, asserting the full
per-cycle list of (reason, game on screen). `fewer` also keeps a listed team's game from being decided on win probability
alone before period 3; every number below is what the setting sets, not a measured result.

Games: 1 is a listed team's game, 2 another's, 3 a ranked game (rank 10), 4 a ranked game with no listed team."""
from dataclasses import replace

import pytest

from sim import Sim, configured, fb, hk, row, runs, ND
from whiparound.sport import NHL


# -- 5: the stay after a switch --------------------------------------------------------------------------------------
T = 1000


@pytest.mark.parametrize("channel,stay", [("more", 300), ("normal", 600), ("fewer", 900)])
def test_the_return_comes_after_the_dwell_of_the_value_and_says_dwell_until_then(tmp_path, channel, stay):
    """Game 1 is on screen from the start (so the dwell is over at T under every value). At T it is called decided and the
    changer leaves for game 2. At T+120 game 1 is the top pick again and stays so."""
    def games(t):
        decided = T <= t < T + 120
        return [fb("1", t, period=3, wp=0.995 if decided else 0.5, home_score=40 if decided else 10,
                   away_score=10 if decided else 13),
                fb("2", t, period=3, wp=0.75, home_score=10, away_score=10, away_id="y")]
    sim = Sim(tmp_path, configured(channel=channel))
    times = list(range(0, 2101, 20))
    sim.run(times, games)
    back = T + stay                               # the first cycle at or after T + stay
    assert sim.seq() == runs(
        ("initial", "1", 1), ("still_best", "1", 49),
        ("better_tier", "2", 1),                  # T
        ("still_best", "2", 5),                   # T+20 .. T+100: game 2 is the top pick
        ("dwell", "2", (back - (T + 120)) // 20),  # game 1 is the top pick again, and the changer stays
        ("leverage", "1", 1),                     # T + stay
        ("still_best", "1", (2100 - back) // 20),
    ), sim.seq()
    assert times[sim.seq().index(("leverage", "1"))] == back


# -- 6: fewer, football ------------------------------------------------------------------------------------------------
def football(tmp_path, channel, *, period, margin=0, wp=0.975, listed=True, order=None):
    """The game on screen (1 if a listed team plays, else 4) from 0, undecided; from 100 it is `wp` for the home leader (or
    `margin` points ahead). A ranked game (3) goes live at 60. Returns the sim."""
    env = {"PREFERENCE_ORDER": order} if order else {}
    sim = Sim(tmp_path, configured(channel=channel, **env))
    eid = "1" if listed else "4"
    away, home_rank = ("a", 99) if listed else ("az", 5)

    def games(t):
        ahead = t >= 100
        a = fb(eid, t, period=period, wp=(wp if not margin else 0.6) if ahead else 0.5, home_score=10 + (margin or 3) if ahead else 10,
               away_score=10, home_rank=home_rank, away_id=away)
        out = [a]
        if t >= 60:
            out.append(fb("3", t, period=period, wp=0.6, home_score=10, away_score=10, home_rank=10, away_id="r"))
        return out
    sim.run(range(0, 1401, 20), games)
    return sim


def stays(eid):
    """The changer stays on `eid` for the whole run, and says it is not decided."""
    return runs(("initial", eid, False, 1), ("still_best", eid, False, 70))


def leaves_at(left, eid, reason="better_tier"):
    """It stays through `left` cycles, then moves to the ranked game 3 for the rest of the run; decided from 100."""
    return runs(("initial", eid, False, 1), ("still_best", eid, False, 4), ("dwell", eid, True, left - 5),
                (reason, "3", False, 1), ("still_best", "3", False, 70 - left))


def trace(sim):
    return list(zip([r for r, _ in sim.seq()], [g for _, g in sim.seq()], sim.decided()))


@pytest.mark.parametrize("period", [1, 2])
def test_fewer_keeps_a_listed_game_in_the_first_half_and_the_changer_stays_on_it(tmp_path, period):
    sim = football(tmp_path, "fewer", period=period)
    assert trace(sim) == stays("1"), trace(sim)


@pytest.mark.parametrize("period", [1, 2])
def test_normal_leaves_the_same_game_for_the_ranked_one(tmp_path, period):
    """The 2026-11-28 case: a listed team's game at 0.975 in the first half is decided under today's rule, and the changer
    goes to the ranked game as soon as the dwell is over."""
    sim = football(tmp_path, "normal", period=period)
    assert trace(sim) == leaves_at(30, "1"), trace(sim)


def test_more_leaves_it_after_the_shorter_dwell(tmp_path):
    sim = football(tmp_path, "more", period=1)
    assert trace(sim) == leaves_at(15, "1"), trace(sim)


def test_fewer_a_margin_of_25_in_the_second_period_still_decides_it(tmp_path):
    sim = football(tmp_path, "fewer", period=2, margin=25)
    assert trace(sim) == leaves_at(45, "1"), trace(sim)         # the dwell under `fewer` is 900 s


def test_fewer_from_the_third_period_the_rule_is_todays(tmp_path):
    sim = football(tmp_path, "fewer", period=3)
    assert trace(sim) == leaves_at(45, "1"), trace(sim)


def test_fewer_does_not_touch_a_game_without_a_listed_team(tmp_path):
    """The ranked game 4 at 0.975 in period 1 is decided at once: it drops to the bottom level and the changer leaves it
    for ranked game 3 when the dwell is over."""
    sim = football(tmp_path, "fewer", period=1, listed=False)
    assert trace(sim) == leaves_at(45, "4"), trace(sim)


def test_fewer_with_no_preferences_the_rule_is_inert_and_the_game_is_decided(tmp_path):
    """With PREFERENCE_ORDER=none there is no listed team to keep: the game is decided at 100 as it is under `normal`. With one
    level for every game the changer moves by leverage, after the 900 s dwell."""
    sim = football(tmp_path, "fewer", period=1, order="none")
    assert trace(sim) == leaves_at(45, "1", "leverage"), trace(sim)


def test_fewer_the_listed_game_keeps_its_level_in_the_log(tmp_path):
    """The fields the viewer's log carries for it: the listed level, the win probability, and decided false."""
    sim = football(tmp_path, "fewer", period=1)
    pick = sim.cycles()[-1]["pick"]
    assert pick["tier_word"] == "listed team" and pick["decided"] is False and pick["inputs"]["home_wp"] == 0.975


# -- 7: fewer, hockey --------------------------------------------------------------------------------------------------
NHL_ROWS = [row("1", "Home", ND, "nhl"), row("3", "Z", "Y", "nhl")]


def hockey(tmp_path, channel, *, period, lead):
    """A listed team's game 1 and a game 3 with both teams in a playoff spot. From 100 game 1 is `lead` goals up. The scoring
    rate is set low so the Poisson win probability passes decided_wp (0.99) in the first and second periods."""
    params = replace(configured(channel=channel, sport=NHL), goals_per_60=0.6)
    sim = Sim(tmp_path, params, rows=NHL_ROWS, sport=NHL)

    def games(t):
        out = [hk("1", t, period=period, clock_s=600.0, home_score=lead if t >= 100 else 0)]
        if t >= 60:
            out.append(hk("3", t, period=period, clock_s=600.0, home_score=1, away_score=1, home_rank=2, away_rank=3))
        return out
    sim.run(range(0, 1401, 20), games)
    return sim


@pytest.mark.parametrize("period", [1, 2])
def test_fewer_hockey_keeps_a_listed_game_against_the_win_probability_test(tmp_path, period):
    sim = hockey(tmp_path, "fewer", period=period, lead=3)
    wp = [c["pick"]["inputs"] for c in sim.cycles()][-1]
    assert wp["wp_source"] == "poisson" and wp["home_wp"] >= NHL.params.decided_wp      # the old rule would decide it
    assert trace(sim) == stays("1"), trace(sim)


def test_normal_hockey_decides_the_same_game_and_leaves(tmp_path):
    sim = hockey(tmp_path, "normal", period=2, lead=3)
    assert trace(sim) == leaves_at(30, "1"), trace(sim)


def test_fewer_hockey_from_the_third_period_the_rule_is_todays(tmp_path):
    sim = hockey(tmp_path, "fewer", period=3, lead=3)
    assert trace(sim) == leaves_at(45, "1"), trace(sim)


def test_fewer_hockey_four_goals_decide_it_in_the_second_period(tmp_path):
    assert NHL.params.decided_margin_any == 4
    sim = hockey(tmp_path, "fewer", period=2, lead=4)
    assert trace(sim) == leaves_at(45, "1"), trace(sim)


def test_fewer_hockey_two_goals_are_not_decided_in_the_second_period_either_way(tmp_path):
    """decided_min_margin and the win-probability bar are unchanged: 2 up in the second period is not decided."""
    for channel in ("normal", "fewer"):
        assert trace(hockey(tmp_path, channel, period=2, lead=2)) == stays("1"), channel
