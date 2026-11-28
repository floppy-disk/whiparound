"""A game that has resumed after a scheduled stop while ESPN's status still says stop is not in a break on account of that
status. Whole sequences through the Runner, one cycle every 20 s.

The sequence behind it (a listed team's game at halftime, the changer waits on another, ESPN posts the second-half kickoff
before the status leaves halftime): the changer returned at the kickoff and left again one cycle later, with no
commercial on air. Every other break source still counts for a resumed game: the video detector, a timeout, a score, a
period end.

Games: 1 is a listed team's game (the better one), 2 another listed team's game, in play throughout."""
import pytest

from sim import Sim, configured, fb, runs
from whiparound.leverage import Params

KO = 400            # the second-half kickoff is posted; the stop began at 40, so 360 s in: resumed (stop_resume_min_s is 300)
END = 800
SETTINGS = {
    "Params()": Params(),
    "never": configured(commercial="never"),
    "normal": configured(commercial="normal"),
    "more": configured(commercial="more"),
}


def world(lag, *, timeout_from=None):
    """Game 1: live to 40, at its stop from 40 to KO + lag (the last play of the half is stale), a fresh kickoff play at KO
    and a fresh play every cycle while the status still says stop, then the third quarter. With `timeout_from`, from that
    time its last play is a Timeout that never changes."""
    def games(t):
        if t < 40:
            a = fb("1", t)
        elif t < KO:
            a = fb("1", t, stop=True, play="End of Half", fresh=False)
        elif timeout_from is not None and t >= timeout_from:
            a = fb("1", t, stop=t < KO + lag, period=2 if t < KO + lag else 3, play="Timeout", fresh=False,
                   play_id="1-timeout")
        elif t < KO + lag:
            a = fb("1", t, stop=True, play="Kickoff")
        else:
            a = fb("1", t, period=3)
        return [a, fb("2", t, period=3, wp=0.75, home_score=10, away_score=10, away_id="y")]
    return games


def run(tmp_path, params, lag, break_at=lambda t: False, **kw):
    sim = Sim(tmp_path, params)
    sim.run(range(0, END + 1, 20), world(lag, **kw), break_at)
    return sim


OUT = runs(("initial", "1", 1), ("still_best", "1", 1), ("hop_halftime", "2", 1), ("hop_stay", "2", 4), ("hop_hold", "2", 13))


@pytest.mark.parametrize("lag", [100, 160, 200, 240])
@pytest.mark.parametrize("name", list(SETTINGS))
def test_the_logged_sequence_no_hop_off_the_game_while_the_status_lags_the_kickoff(tmp_path, name, lag):
    """No video break, no timeout: out at the stop, back at the kickoff (KO), and then it stays on game 1 for the rest of the
    run, at every cycle the status still says halftime (100, 160, 200 and 240 s) and after."""
    sim = run(tmp_path, SETTINGS[name], lag)
    assert sim.seq() == OUT + [("hop_rerank", "1")] + [("still_best", "1")] * ((END - KO) // 20), sim.seq()
    after = sim.cycles()[KO // 20 + 1:]
    assert not any(c["hop"]["current_in_break"] for c in after), name
    # While the status lags, the log says the halftime signal was set aside; before the return and after the lag it does not.
    flagged = [t for t, c in zip(range(0, END + 1, 20), sim.cycles()) if c["hop"].get("halftime_signal_ignored")]
    assert flagged == list(range(KO + 20, KO + lag, 20)), flagged


def test_the_key_is_absent_for_a_game_that_is_not_resumed(tmp_path):
    sim = run(tmp_path, Params(), 100)
    assert all("halftime_signal_ignored" not in c["hop"] for c in sim.cycles()[:KO // 20 + 1])


# -- every other break source still counts for a resumed game -----------------------------------------------------------
def first_hop(sim):
    return next((t for t, c in zip(range(0, END + 1, 20), sim.cycles()) if c["reason"] == "hop"), None)


@pytest.mark.parametrize("name,hops_at", [("Params()", KO + 20), ("more", KO + 20), ("normal", None), ("never", None)])
def test_a_video_break_starting_20_s_after_the_return_is_hopped_under_more_only(tmp_path, name, hops_at):
    """Under `normal` the break began 20 s into the 180 s wait, so it is never hopped; under `never` nothing is."""
    sim = run(tmp_path, SETTINGS[name], 240, break_at=lambda t: t >= KO + 20)
    assert first_hop(sim) == hops_at, (name, sim.seq())
    if name == "normal":
        assert sim.blocked()[KO // 20 + 1:] == (["on_game_wait"] * 8 + ["break_began_in_wait"] * 12), sim.blocked()
        assert sim.seq()[KO // 20 + 1:] == [("still_best", "1")] * 20


@pytest.mark.parametrize("name,hops_at", [("Params()", KO + 60), ("more", KO + 60), ("normal", None), ("never", None)])
def test_a_timeout_old_enough_to_count_is_a_break_for_a_resumed_game(tmp_path, name, hops_at):
    """The Timeout play is posted 20 s after the return while the status still says halftime. ESPN's halftime signal comes
    ahead of the timeout in the signal order, so the runner sets it aside for the resumed game and the timeout arms: a
    break once the play is 30 s old (the wait for a timeout signal is `hop_after_s`)."""
    sim = run(tmp_path, SETTINGS[name], 240, timeout_from=KO + 20)
    assert first_hop(sim) == hops_at, (name, sim.seq())
    if hops_at is not None:
        at = hops_at // 20
        assert sim.seq()[at - 1] == ("still_best", "1") and sim.cycles()[at - 1]["hop"]["halftime_signal_ignored"] is True
        assert sim.cycles()[at - 2]["hop"].get("halftime_signal_ignored") is True


def test_a_score_still_counts_for_a_resumed_game(tmp_path):
    """A touchdown 40 s after the return, the status still saying halftime: the score arms its own signal, 75 s of no play."""
    def games(t):
        a = world(240)(t)[0]
        if t >= KO + 40:
            a = fb("1", t, stop=t < KO + 240, period=2 if t < KO + 240 else 3, play="Rush", fresh=False, play_id="1-td",
                   home_score=17)
        return [a, world(240)(t)[1]]
    sim = Sim(tmp_path, SETTINGS["more"])
    sim.run(range(0, END + 1, 20), games)
    breaks = [(t, c["breaks"]["armed_reason"]) for t, c in zip(range(0, END + 1, 20), sim.cycles()) if t >= KO + 40][:5]
    assert breaks[0] == (KO + 40, "score"), breaks
    hop_at = next(t for t, c in zip(range(0, END + 1, 20), sim.cycles()) if c["reason"] == "hop")
    assert hop_at == KO + 40 + 80, hop_at       # the play is 75 s old at the first cycle 80 s later


# -- the cycle on which the game becomes resumed -----------------------------------------------------------------------
def test_a_game_on_screen_that_becomes_resumed_is_not_hopped_off_on_that_cycle(tmp_path):
    """Game 1 is at its stop from 40 with nowhere to go (game 2 goes live at 300 but is in a timeout, not in play). At 360, 320 s into the stop, its kickoff
    play arrives (it resumes on that cycle) and game 2 has a fresh play too, so a destination exists on that very cycle. The
    stop was armed as a break at 40 and again each cycle; none of it may take the changer off game 1 at 360 or after."""
    def games(t):
        if t < 40:
            a = fb("1", t)
        elif t < 360:
            a = fb("1", t, stop=True, play="End of Half", fresh=False)
        elif t < 460:
            a = fb("1", t, stop=True, play="Kickoff")
        else:
            a = fb("1", t, period=3)
        b = fb("2", t, period=3, wp=0.75, home_score=10, away_score=10, away_id="y", play="Rush" if t >= 360 else "Timeout",
               fresh=t >= 360)
        return [a, b] if t >= 300 else [a]
    sim = Sim(tmp_path, Params())
    sim.run(range(0, 641, 20), games)
    assert sim.seq() == runs(("initial", "1", 1), ("still_best", "1", 32)), sim.seq()
    c360 = sim.cycles()[18]
    assert c360["hop"]["current_in_break"] is False and c360["hop"]["halftime_signal_ignored"] is True


# -- the stop itself is not weakened ------------------------------------------------------------------------------------
def test_the_last_play_of_the_half_being_fresh_still_leaves_on_the_first_cycle_the_status_says_stop(tmp_path):
    def games(t):
        return [fb("1", t, stop=t >= 40, play="Rush"), fb("2", t, period=3, wp=0.75, home_score=10, away_score=10, away_id="y")]
    sim = Sim(tmp_path, Params())
    sim.run(range(0, 101, 20), games)
    assert sim.seq()[:3] == [("initial", "1"), ("still_best", "1"), ("hop_halftime", "2")], sim.seq()


@pytest.mark.parametrize("name", list(SETTINGS))
def test_a_game_that_has_not_resumed_is_not_returned_to_and_the_status_is_still_a_break_signal(tmp_path, name):
    """A play 180 s into the stop (under the 300 s) is not a restart: no return until the status moves, at 400. The game
    on screen at its stop, alone, is flagged in a break by the halftime signal, as before, and says nothing about ignoring."""
    def games(t):
        if t < 40:
            a = fb("1", t)
        elif t < 400:
            a = fb("1", t, stop=True, play="Kickoff" if t >= 220 else "End of Half", fresh=False,
                   play_id="1-ko" if t >= 220 else None)
        else:
            a = fb("1", t, period=3)
        return [a, fb("2", t, period=3, wp=0.75, home_score=10, away_score=10, away_id="y")]
    sim = Sim(tmp_path, SETTINGS[name])
    sim.run(range(0, 501, 20), games)
    assert sim.seq() == runs(("initial", "1", 1), ("still_best", "1", 1), ("hop_halftime", "2", 1), ("hop_stay", "2", 4),
                             ("hop_hold", "2", 13), ("hop_rerank", "1", 1), ("still_best", "1", 5)), sim.seq()
    assert all("halftime_signal_ignored" not in c["hop"] for c in sim.cycles())

    alone = Sim(tmp_path, SETTINGS[name])
    alone.run(range(0, 241, 20), lambda t: [fb("1", t, stop=t >= 40, play="Kickoff" if t >= 220 else "End of Half", fresh=False,
                                                play_id="1-ko" if t >= 220 else None)])
    assert [c["hop"]["current_in_break"] for c in alone.cycles()][2:] == [True] * 11
    assert all("halftime_signal_ignored" not in c["hop"] for c in alone.cycles())
