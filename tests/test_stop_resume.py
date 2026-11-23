"""At its scheduled stop = status says stop, the game is live, and no fresh non-break play: a game that posts a play while
ESPN still says halftime has resumed. Never move to a game at its stop when another live game is available."""
import json
from datetime import timedelta
from zoneinfo import ZoneInfo

from conftest import make_channel, make_game
from whiparound.decider import Decider
from whiparound.leverage import Params, PlayState, score
from whiparound.log import JsonlLog
from whiparound.runner import Runner

P = Params()
ND = "Notre Dame Fighting Irish"
PLAY, IDLE = PlayState(True, False), PlayState(False, False)


def sc(eid, listed=(), **kw):
    team = kw.pop("home_team", "Home")
    away = kw.pop("away_team", "Away")
    return score(make_game(eid, **kw), make_channel(eid, home_team=team, away_team=away), list(listed), {}, P)


def listed_game(stop, eid="1", **kw):
    """The listed team's game: at halftime (stop) or live in the 2nd quarter."""
    if stop:
        kw.update(status_type_id="23", clock_s=0.0)
    return sc(eid, [ND], period=2, home_wp=None, home_score=10, away_score=13, away_team=ND, **kw)


def other(eid="2", **kw):
    return sc(eid, [ND], period=2, home_wp=0.5, **kw)


def secs(t0, n):
    return t0 + timedelta(seconds=n)


# -- F1: no stop hop off a game that is in play --------------------------------------------------------------------------
def test_one_return_and_no_second_hop_when_the_status_still_says_halftime(t0):
    d = Decider(P)
    picks = []
    def step(n, l_stop, l_play):
        ranked = [listed_game(l_stop), other()]
        dec = d.step(secs(t0, n), ranked, {"1": PlayState(l_play, False), "2": PLAY})
        picks.append((dec.pick.event_id, dec.reason))
    step(0, False, True)                       # on L
    step(60, True, False)                      # L reaches its stop: hop to D
    step(120, True, False)                     # hold (hop_stay)
    step(180, True, False)                     # hold
    step(960, True, True)                      # the kickoff is posted 15 minutes in, status still halftime: the one return
    step(1020, True, True)                     # still halftime, still in play: stay
    step(1140, True, False)                    # 120 s without a play, status still the stop: stay
    step(1200, True, False)                    # a Timeout play (not in play): stay
    step(1260, False, False)                   # status moves on: stay
    assert [p for p, _ in picks] == ["1", "2", "2", "2", "1", "1", "1", "1", "1"], picks
    assert picks[1][1] == "hop_halftime" and picks[4][1] == "hop_rerank"
    assert all(r == "still_best" for _, r in picks[5:]), picks


def test_the_stop_hop_fires_on_the_first_cycle_the_status_says_stop_even_with_a_fresh_play(t0):
    d = Decider(P)
    d.step(t0, [listed_game(False), other()], {"1": PLAY, "2": PLAY})
    dec = d.step(secs(t0, 60), [listed_game(True), other()], {"1": PLAY, "2": PLAY})     # the last play of the half is fresh
    assert dec.reason == "hop_halftime" and dec.pick.event_id == "2" and d.waiting_on == "1" and d.hopped_from == "1"


def test_a_non_break_play_late_at_the_start_of_a_stop_does_not_bring_the_changer_back(t0):
    d = Decider(P)
    d.step(t0, [listed_game(False), other()], {"1": PLAY, "2": PLAY})
    assert d.step(secs(t0, 60), [listed_game(True), other()], {"1": PLAY, "2": PLAY}).pick.event_id == "2"
    for n in (100, 220):                       # a play 40 s after the status flipped, and another later: still at its stop
        dec = d.step(secs(t0, n), [listed_game(True), other()], {"1": PLAY, "2": PLAY})
        assert dec.pick.event_id == "2" and not dec.switched, (n, dec.reason)
    assert d.waiting_on == "1"
    dec = d.step(secs(t0, 280), [listed_game(False), other()], {"1": PLAY, "2": PLAY})   # the status return still works
    assert dec.reason == "hop_rerank" and dec.pick.event_id == "1"


def test_resumed_means_in_play_at_least_stop_resume_min_s_after_the_stop_began(t0):
    assert P.stop_resume_min_s == 300.0
    d = Decider(P)
    d.step(t0, [listed_game(False), other()], {"1": PLAY, "2": PLAY})
    d.step(secs(t0, 60), [listed_game(True), other()], {"1": IDLE, "2": PLAY})            # stop begins at 60
    dec = d.step(secs(t0, 359), [listed_game(True), other()], {"1": PLAY, "2": PLAY})     # 299 s in: not resumed
    assert dec.pick.event_id == "2" and not dec.switched
    dec = d.step(secs(t0, 360), [listed_game(True), other()], {"1": PLAY, "2": PLAY})     # 300 s in: resumed
    assert dec.reason == "hop_rerank" and dec.pick.event_id == "1"


def test_resumed_is_forgotten_when_the_status_moves_and_a_later_stop_starts_again(t0):
    d = Decider(P)
    d.step(t0, [listed_game(False), other()], {"1": PLAY, "2": PLAY})
    d.step(secs(t0, 60), [listed_game(True), other()], {"1": IDLE, "2": PLAY})
    d.step(secs(t0, 960), [listed_game(True), other()], {"1": PLAY, "2": PLAY})           # resumed, back on L
    assert "1" in d.resumed
    d.step(secs(t0, 1020), [listed_game(False), other()], {"1": PLAY, "2": PLAY})
    assert "1" not in d.resumed and "1" not in d.stop_since
    dec = d.step(secs(t0, 1080), [listed_game(True), other()], {"1": PLAY, "2": PLAY})    # a new stop: the hop fires at once
    assert dec.reason == "hop_halftime" and dec.pick.event_id == "2"


def test_a_resumed_game_is_a_valid_destination_of_the_stop_hop(t0):
    d = Decider(P)
    x = lambda: sc("2", [ND], period=2, home_wp=None, status_type_id="23", clock_s=0.0)    # status says stop, unlisted
    d.step(t0, [listed_game(False), x()], {"1": PLAY, "2": PLAY})
    dec = d.step(secs(t0, 400), [listed_game(True), x()], {"1": IDLE, "2": PLAY})          # X posted a play 400 s into its stop
    assert dec.reason == "hop_halftime" and dec.pick.event_id == "2"
    d = Decider(P)
    d.step(t0, [listed_game(False), x()], {"1": PLAY, "2": PLAY})
    dec = d.step(secs(t0, 100), [listed_game(True), x()], {"1": IDLE, "2": PLAY})          # only 100 s: still at its stop
    assert dec.pick.event_id == "1" and not dec.hopped


def test_a_resumed_current_game_is_not_at_its_stop_for_the_free_switch(t0):
    """On screen game 2 says halftime and has been playing for a while; a better game 1 is on top: no free switch."""
    d = Decider(P)
    d.step(t0, [other("2")], {"2": PLAY})
    half = lambda: sc("2", [ND], period=2, home_wp=0.5, status_type_id="23", clock_s=0.0)
    top = listed_game(False)
    dec = d.step(secs(t0, 60), [top, half()], {"1": PLAY, "2": IDLE})                    # stop begins: the free switch
    assert dec.reason == "halftime" and dec.pick.event_id == "1"
    d = Decider(P)
    d.step(t0, [other("2")], {"2": PLAY})
    d.step(secs(t0, 60), [sc("2", [ND], period=2, home_wp=0.5, status_type_id="23", clock_s=0.0)], {"2": IDLE})
    dec = d.step(secs(t0, 400), [top, half()], {"1": PLAY, "2": PLAY})                   # 340 s into the stop, a play: resumed
    assert dec.reason == "dwell" and dec.pick.event_id == "2"


def test_without_play_state_nothing_changes(t0):
    d = Decider(P)
    d.step(t0, [listed_game(False), other()])
    dec = d.step(secs(t0, 60), [listed_game(True), other()])
    assert dec.reason == "still_best" and dec.pick.event_id == "1"


# -- the same sequence through the runner -------------------------------------------------------------------------------
class FakeEspn:
    def __init__(self):
        self.games = []

    def scoreboard(self, dates):
        return list(self.games)

    def rankings(self):
        return {}


class FakeTeamarr:
    def managed(self):
        return [{"event_id": "1", "league": "college-football", "dispatcharr_channel_id": 1001, "tvg_id": "t1",
                 "home_team": "Home", "away_team": ND, "channel_name": "L"},
                {"event_id": "2", "league": "college-football", "dispatcharr_channel_id": 1002, "tvg_id": "t2",
                 "home_team": "X", "away_team": "Y", "channel_name": "D"}]


def make_runner(tmp_path, espn, params=P):
    listed = tmp_path / "listed.txt"
    listed.write_text(ND + "\n")
    return Runner(espn=espn, teamarr=FakeTeamarr(), dispatcharr=None, discord_http=None, webhook="",
                  log=JsonlLog(tmp_path / "log.jsonl"), params=params, listed_path=listed, channel_id=None, dry_run=True,
                  cycle_s=60, delay_s=0, docket_refresh_s=600, rankings_refresh_s=21600, tz=ZoneInfo("America/New_York"))


def cycles(tmp_path):
    return [json.loads(x) for x in (tmp_path / "log.jsonl").read_text().splitlines() if '"event": "cycle"' in x]


def game(eid, play_id, play_type="Rush", stop=False, **kw):
    if eid == "1":
        kw.setdefault("home_score", 10)
        kw.setdefault("away_score", 13)
    return make_game(eid, period=2, clock_s=0.0 if stop else 400.0, home_wp=0.5, status_type_id="23" if stop else "2",
                     last_play_id=play_id, last_play_type=play_type, **kw)


def test_runner_l_d_l_l_l_with_one_return(tmp_path, t0):
    espn = FakeEspn()
    r = make_runner(tmp_path, espn)
    script = [  # (at, L's status is the stop, L's play id and type, D's play id)
        (0, False, "l1", "Rush", "d1"),            # L on screen
        (60, True, "l2", "End of Half", "d2"),     # L at halftime: hop to D
        (120, True, "l2", "End of Half", "d3"),
        (960, True, "l3", "Kickoff", "d4"),        # the kickoff is posted, status still halftime: back to L, once
        (1020, True, "l4", "Rush", "d5"),          # still halftime, a second fresh play
        (1140, True, "l4", "Rush", "d6"),          # 120 s without a play, status still halftime: no second hop
        (1200, True, "l5", "Timeout", "d7"),       # a Timeout play, status still halftime: stay
        (1260, False, "l6", "Rush", "d8"),         # status moves on
    ]
    for at, stop, pid, ptype, did in script:
        espn.games = [game("1", pid, ptype, stop=stop), game("2", did)]
        r.cycle(secs(t0, at))
    got = [(c["pick"]["event_id"], c["reason"]) for c in cycles(tmp_path)]
    assert [e for e, _ in got] == ["1", "2", "2", "1", "1", "1", "1", "1"], got
    assert got[1][1] == "hop_halftime" and got[3][1] == "hop_rerank"


def test_runner_the_hop_fires_at_once_at_the_start_of_a_stop_and_a_late_play_changes_nothing(tmp_path, t0):
    espn = FakeEspn()
    r = make_runner(tmp_path, espn)
    script = [(0, False, "l1"), (60, True, "l2"),     # the stop begins with the last play of the half still fresh: hop now
              (100, True, "l3"),                       # a non-break play 40 s later: stay
              (220, True, "l4"),                       # and another: stay
              (280, False, "l5")]                      # the status moves on: back
    for at, stop, pid in script:
        espn.games = [game("1", pid, "Rush", stop=stop), game("2", f"d{at}")]
        r.cycle(secs(t0, at))
    got = [(c["pick"]["event_id"], c["reason"]) for c in cycles(tmp_path)]
    assert [e for e, _ in got] == ["1", "2", "2", "2", "1"], got
    assert got[1][1] == "hop_halftime" and got[4][1] == "hop_rerank"


# -- never move to a game at its stop when another live game is available ----------------------------------------------
def unlisted(eid, **kw):
    return sc(eid, [], period=2, home_wp=kw.pop("home_wp", 0.5), **kw)


def test_take_top_prefers_a_game_in_play_to_one_without_a_fresh_play(t0):
    d = Decider(P)
    d.step(t0, [unlisted("2")], {"2": PLAY})
    dec = d.step(secs(t0, 60), [listed_game(True), unlisted("3"), unlisted("4")], {"1": IDLE, "3": IDLE, "4": PLAY})
    assert dec.reason == "hop_halftime" and dec.pick.event_id == "4"


def test_normal_switch_to_a_top_pick_at_its_stop_waits_instead(t0):
    d = Decider(P)
    cur = unlisted("2")
    d.step(t0, [cur], {"2": PLAY})
    top = listed_game(True)
    assert top.tier < cur.tier
    dec = d.step(secs(t0, 700), [top, cur], {"1": IDLE, "2": PLAY})                  # better_tier, after the dwell
    assert dec.reason == "hop_hold" and dec.pick.event_id == "2" and not dec.switched
    assert d.waiting_on == "1" and d.hopped_from == "1"
    dec = d.step(secs(t0, 760), [top, cur], {"1": IDLE, "2": PLAY})
    assert dec.pick.event_id == "2"                                                  # still waiting
    dec = d.step(secs(t0, 820), [listed_game(False), cur], {"1": PLAY, "2": PLAY})   # it resumed
    assert dec.pick.event_id == "1" and dec.reason == "hop_rerank"


def test_leverage_switch_to_a_top_pick_at_its_stop_waits_instead(t0):
    d = Decider(P)
    cur = unlisted("2", home_wp=0.9)
    d.step(t0, [cur], {"2": PLAY})
    top = sc("3", [], period=2, home_wp=None, status_type_id="23", clock_s=0.0)       # unlisted, at halftime, high leverage
    assert top.tier == cur.tier and top.leverage - cur.leverage >= P.hysteresis
    dec = d.step(secs(t0, 700), [top, cur], {"3": IDLE, "2": PLAY})
    assert dec.reason == "hop_hold" and dec.pick.event_id == "2" and d.waiting_on == "3"


def test_dwell_and_the_normal_switch_are_unchanged_when_the_top_pick_is_not_at_a_stop(t0):
    d = Decider(P)
    cur = unlisted("2")
    d.step(t0, [cur], {"2": PLAY})
    top = listed_game(False)
    assert d.step(secs(t0, 60), [top, cur], {"1": PLAY, "2": PLAY}).reason == "dwell"
    dec = d.step(secs(t0, 700), [top, cur], {"1": PLAY, "2": PLAY})
    assert dec.reason == "better_tier" and dec.pick.event_id == "1"


def make_runner3(tmp_path, espn, params, rows):
    class Teamarr:
        def managed(self):
            return rows
    listed = tmp_path / "listed.txt"
    listed.write_text(ND + "\n")
    return Runner(espn=espn, teamarr=Teamarr(), dispatcharr=None, discord_http=None, webhook="",
                  log=JsonlLog(tmp_path / "log.jsonl"), params=params, listed_path=listed, channel_id=None, dry_run=True,
                  cycle_s=60, delay_s=0, docket_refresh_s=600, rankings_refresh_s=21600, tz=ZoneInfo("America/New_York"))


def row(eid, home, away):
    return {"event_id": eid, "league": "college-football", "dispatcharr_channel_id": 1000 + int(eid), "tvg_id": f"t{eid}",
            "home_team": home, "away_team": away, "channel_name": f"c{eid}"}


def test_runner_a_listed_game_that_becomes_top_at_its_halftime_is_not_shown(tmp_path, t0):
    espn = FakeEspn()
    r = make_runner(tmp_path, espn)
    espn.games = [game("1", "l1", state="pre"), game("2", "d1")]
    r.cycle(t0)
    espn.games = [game("1", "l2", "End of Half", stop=True), game("2", "d2")]
    r.cycle(secs(t0, 700))                                                            # dwell is over; listed game 1 is top
    espn.games = [game("1", "l3", "Kickoff"), game("2", "d3")]
    r.cycle(secs(t0, 760))
    got = [(c["pick"]["event_id"], c["reason"]) for c in cycles(tmp_path)]
    assert got == [("2", "initial"), ("2", "hop_hold"), ("1", "hop_rerank")], got


def test_take_top_prefers_a_live_game_that_is_not_at_its_stop_over_the_halftime(t0):
    top = listed_game(True)                                   # listed, at its stop
    d = Decider(P)
    d.step(t0, [unlisted("2")], {"2": PLAY})                  # the changer is on game 2, which then leaves the ranking
    waiting_game = unlisted("3")                              # live, not at its stop, no fresh play
    dec = d.step(secs(t0, 60), [top, waiting_game], {"1": IDLE, "3": IDLE})
    assert dec.reason == "hop_halftime" and dec.pick.event_id == "3" and dec.hopped
    assert d.waiting_on == "1" and d.hopped_from == "1"


def test_take_top_takes_the_halftime_when_nothing_else_is_live_and_initial_and_final_follow_it(t0):
    d = Decider(P)
    dec = d.step(t0, [listed_game(True)], {"1": IDLE})
    assert dec.pick.event_id == "1" and dec.reason == "initial"
    d = Decider(P)
    dec = d.step(t0, [listed_game(True), unlisted("3")], {"1": IDLE, "3": IDLE})            # initial
    assert dec.reason == "hop_halftime" and dec.pick.event_id == "3"
    d = Decider(P)
    d.step(t0, [unlisted("2")], {"2": PLAY})
    ended = sc("2", [], period=4, state="post")
    dec = d.step(secs(t0, 60), [listed_game(True), unlisted("3"), ended], {"1": IDLE, "3": IDLE, "2": IDLE})   # final
    assert dec.pick.event_id == "3" and dec.reason == "hop_halftime"


def test_the_not_on_top_halftime_switch_also_avoids_the_halftime(t0):
    d = Decider(P)
    d.step(t0, [unlisted("2", status_type_id="2")], {"2": PLAY})
    cur_half = sc("2", [], period=2, home_wp=None, status_type_id="23", clock_s=0.0)
    dec = d.step(secs(t0, 60), [listed_game(True), cur_half, unlisted("3")], {"1": IDLE, "2": IDLE, "3": IDLE})
    assert dec.reason == "hop_halftime" and dec.pick.event_id == "3"


def test_runner_only_listed_a_resumed_conference_game_beats_a_listed_halftime(tmp_path, t0):
    from dataclasses import replace
    from whiparound.conferences import ONLY_LISTED, parse_listed_conferences
    p = replace(P, conferences=parse_listed_conferences("SEC"), conference_preference=ONLY_LISTED)
    espn = FakeEspn()
    rows = [row("1", "Ohio", "Akron"), row("2", "Auburn", "Vanderbilt"), row("3", "Home", ND)]
    r = make_runner3(tmp_path, espn, p, rows)

    def a(n):
        g = make_game("1", period=4, clock_s=300.0, home_wp=0.5, last_play_id=f"a{n}", last_play_type="Rush")
        return replace(g, home=replace(g.home, conference_id="15"), away=replace(g.away, conference_id="15"))

    def b(stop, pid="b1", ptype="End of Half"):
        g = make_game("2", period=2, clock_s=0.0 if stop else 400.0, home_wp=0.5, status_type_id="23" if stop else "2",
                      last_play_id=pid, last_play_type=ptype)
        return replace(g, home=replace(g.home, conference_id="8"), away=replace(g.away, conference_id="8"))

    def t(stop, pid="t1", ptype="End of Half"):
        return make_game("3", period=2, clock_s=0.0 if stop else 400.0, home_wp=0.5, home_score=10, away_score=13,
                         status_type_id="23" if stop else "2", last_play_id=pid, last_play_type=ptype, away_rank=99)

    espn.games = [a(1), b(True), t(True)]                      # no holder: A is shown while both others sit at halftime
    r.cycle(t0)
    espn.games = [a(2), b(False), t(True)]                     # B resumed, no play yet: A leaves the ranking
    r.cycle(secs(t0, 60))
    espn.games = [a(3), b(False, "b2", "Rush"), t(False, "t2", "Kickoff")]
    r.cycle(secs(t0, 180))
    got = [(c["pick"]["event_id"], c["reason"]) for c in cycles(tmp_path)]
    assert got == [("1", "hop_halftime"), ("2", "hop_halftime"), ("3", "hop_rerank")], got


# -- stand-ins while waiting: a rerank needs a reason ---------------------------------------------------------------------
def standins(t0, wp1, wp2, third=None):
    """L (listed) is at its stop and top; D1 and D2 are unlisted games in play. Returns the decider on D1."""
    d = Decider(P)
    d.step(t0, [listed_game(False), unlisted("3", home_wp=0.5)], {"1": PLAY, "3": PLAY})
    d1, d2 = unlisted("3", home_wp=wp1), unlisted("4", home_wp=wp2)
    dec = d.step(secs(t0, 60), [listed_game(True), d1, d2], {"1": IDLE, "3": PLAY, "4": PLAY})
    assert dec.reason == "hop_halftime" and dec.pick.event_id == "3"
    return d


def test_standins_swapping_rank_by_less_than_the_hysteresis_do_not_switch(t0):
    d = standins(t0, 0.55, 0.6)                                                  # leverage 0.56 and 0.50
    now = secs(t0, 300)
    ranked = [listed_game(True), unlisted("4", home_wp=0.55), unlisted("3", home_wp=0.6)]   # now 4 ranks above 3 by 0.06
    dec = d.step(now, ranked, {"1": IDLE, "3": PLAY, "4": PLAY})
    assert dec.reason == "hop_hold" and dec.pick.event_id == "3" and d.waiting_on == "1"


def test_standins_swapping_rank_by_more_than_the_hysteresis_switch(t0):
    d = standins(t0, 0.55, 0.6)
    ranked = [listed_game(True), unlisted("4", home_wp=0.5), unlisted("3", home_wp=0.7)]    # 0.625 against 0.375
    dec = d.step(secs(t0, 300), ranked, {"1": IDLE, "3": PLAY, "4": PLAY})
    assert dec.reason == "hop_rerank" and dec.pick.event_id == "4" and d.waiting_on == "1"


def test_a_better_level_game_in_play_switches_while_waiting(t0):
    d = standins(t0, 0.55, 0.6)
    ranked_game = sc("5", [ND], period=2, home_wp=0.9, home_rank=5)
    assert ranked_game.tier == 1 and unlisted("3").tier == 2
    ranked = [listed_game(True), ranked_game, unlisted("3", home_wp=0.55), unlisted("4", home_wp=0.6)]
    dec = d.step(secs(t0, 300), ranked, {"1": IDLE, "3": PLAY, "4": PLAY, "5": PLAY})
    assert dec.reason == "hop_rerank" and dec.pick.event_id == "5"


def test_the_waited_on_game_is_always_taken_once_it_is_not_at_its_stop(t0):
    d = standins(t0, 0.55, 0.6)
    ranked = [listed_game(False), unlisted("3", home_wp=0.55), unlisted("4", home_wp=0.6)]
    dec = d.step(secs(t0, 300), ranked, {"1": IDLE, "3": PLAY, "4": PLAY})
    assert dec.reason == "hop_rerank" and dec.pick.event_id == "1"


def test_without_waiting_on_the_rerank_is_as_before(t0):
    """An ad-break destination (no stop involved) is re-ranked to any in-play game above it, with no hysteresis."""
    d = Decider(P)
    a, b, c = unlisted("1", home_wp=0.5), unlisted("2", home_wp=0.55), unlisted("3", home_wp=0.6)
    d.step(t0, [a, b, c])
    dec = d.step(secs(t0, 200), [a, b, c], {"1": PlayState(False, True), "2": PLAY, "3": PLAY})
    assert dec.reason == "hop" and dec.pick.event_id == "2" and d.waiting_on is None
    nearly = [a, unlisted("3", home_wp=0.56), unlisted("2", home_wp=0.55)]           # 3 above 2 by 0.01 only
    dec = d.step(secs(t0, 400), nearly, {"1": IDLE, "2": PLAY, "3": PLAY})
    assert dec.reason == "hop_rerank" and dec.pick.event_id == "3"                    # no hysteresis without a waited-on game


# -- lock-in at a stop ----------------------------------------------------------------------------------------------------
def test_a_locked_game_at_its_stop_goes_straight_to_a_third_game_when_the_top_pick_is_at_its_stop_too(t0):
    from whiparound.sport import NHL
    from dataclasses import replace
    def nhl(eid, listed=False, **kw):
        g = replace(make_game(eid, home_wp=None, **kw), rules=NHL.rules)
        return score(g, make_channel(eid, home_team="Home", away_team=ND if listed else "Away"), [ND], {}, NHL.params)
    d = Decider(NHL.params)
    d.step(t0, [nhl("2", period=3, clock_s=600.0, home_score=2, away_score=2)], {"2": PLAY})
    cur = nhl("2", status_type_id="22", period=3, clock_s=0.0, home_score=2, away_score=2)     # tied after the 3rd, locked
    top = nhl("1", listed=True, status_type_id="22", period=1, clock_s=0.0, home_score=1, away_score=0)
    third = nhl("3", period=1, clock_s=300.0)
    assert cur.game.margin <= NHL.params.lock_in_margin and top.tier < cur.tier
    dec = d.step(secs(t0, 60), [top, cur, third], {"1": IDLE, "2": IDLE, "3": PLAY})
    assert dec.reason == "hop_halftime" and dec.pick.event_id == "3" and d.waiting_on == "1"


# -- a stray play does not hold the changer on a halftime show ------------------------------------------------------------
def _l(stop):
    return listed_game(stop)


def test_a_stray_play_ten_minutes_into_a_stop_is_not_resumed_for_the_rest_of_it(t0):
    assert P.stop_resume_lost_s == 240.0
    d = Decider(P)
    picks = []
    def step(n, l_play):
        dec = d.step(secs(t0, n), [_l(n > 0), other()], {"1": PlayState(l_play, False), "2": PLAY})
        picks.append((n, dec.pick.event_id, dec.reason))
    step(0, True)
    step(60, False)                    # stop begins: hop to D
    step(180, False)
    step(660, True)                    # one stray play 10 minutes in: resumed, the changer returns
    step(720, False)                   # 60 s without a play: stays
    step(840, False)                   # 180 s: stays
    step(900, False)                   # 240 s without a play: no longer resumed, back to a stand-in
    step(1020, False)
    step(1200, True)                   # play really resumes: back for good
    step(1260, True)
    assert [(n, e) for n, e, _ in picks] == [(0, "1"), (60, "2"), (180, "2"), (660, "1"), (720, "1"), (840, "1"), (900, "2"),
                                             (1020, "2"), (1200, "1"), (1260, "1")], picks
    assert dict((n, r) for n, _, r in picks)[900] == "hop_halftime" and dict((n, r) for n, _, r in picks)[1200] == "hop_rerank"


def test_after_a_stray_play_the_status_moving_returns_the_changer(t0):
    d = Decider(P)
    d.step(t0, [_l(False), other()], {"1": PLAY, "2": PLAY})
    d.step(secs(t0, 60), [_l(True), other()], {"1": IDLE, "2": PLAY})
    d.step(secs(t0, 660), [_l(True), other()], {"1": PLAY, "2": PLAY})
    assert d.step(secs(t0, 900), [_l(True), other()], {"1": IDLE, "2": PLAY}).pick.event_id == "2"
    dec = d.step(secs(t0, 1020), [_l(False), other()], {"1": IDLE, "2": PLAY})
    assert dec.reason == "hop_rerank" and dec.pick.event_id == "1"


def test_a_gap_shorter_than_stop_resume_lost_s_after_the_kickoff_keeps_the_game_resumed(t0):
    d = Decider(P)
    d.step(t0, [_l(False), other()], {"1": PLAY, "2": PLAY})
    d.step(secs(t0, 60), [_l(True), other()], {"1": IDLE, "2": PLAY})
    d.step(secs(t0, 960), [_l(True), other()], {"1": PLAY, "2": PLAY})                 # kickoff
    for n in (1080, 1140, 1190):                                                       # up to 230 s without a play
        dec = d.step(secs(t0, n), [_l(True), other()], {"1": IDLE, "2": PLAY})
        assert dec.pick.event_id == "1" and dec.reason == "still_best", n


# -- hockey ----------------------------------------------------------------------------------------------------------------
def _nhl_games():
    from dataclasses import replace
    from whiparound.sport import NHL
    def nhl(eid, listed=False, **kw):
        g = replace(make_game(eid, home_wp=None, **kw), rules=NHL.rules)
        return score(g, make_channel(eid, home_team="Home", away_team=ND if listed else "Away"), [ND], {}, NHL.params)
    stop = lambda status="22": nhl("1", listed=True, status_type_id=status, period=3, clock_s=0.0, home_score=2, away_score=2)
    return NHL.params, stop, lambda: nhl("2", period=1, clock_s=300.0)


def test_the_nhl_profile_uses_the_default_resume_times():
    from whiparound.sport import NCAAF, NHL
    assert NHL.params.stop_resume_min_s == 300.0 == NCAAF.params.stop_resume_min_s
    assert NHL.params.stop_resume_lost_s == 240.0


def test_nhl_a_play_early_in_an_intermission_does_not_bring_the_changer_back(t0):
    params, stop, third = _nhl_games()
    d = Decider(params)
    d.step(t0, [third()], {"2": PLAY})                                                   # the changer is on another game
    dec = d.step(secs(t0, 700), [stop(), third()], {"1": IDLE, "2": PLAY})                # the intermission begins: hold
    assert dec.reason == "hop_hold" and d.waiting_on == "1"
    # a non-break play 60 s in is still fresh at +120 s and for 90 s after it
    for at, in_play in ((760, True), (820, True), (850, True), (880, False), (940, False), (990, False)):
        dec = d.step(secs(t0, at), [stop(), third()], {"1": PlayState(in_play, False), "2": PLAY})
        assert dec.pick.event_id == "2" and not dec.switched, (at, dec.reason)
    dec = d.step(secs(t0, 1000), [stop("2"), third()], {"1": IDLE, "2": PLAY})            # the status moves on: back
    assert dec.pick.event_id == "1" and dec.reason == "hop_rerank"


def test_nhl_overtime_after_a_tie_returns_300_s_into_the_stop_or_when_the_status_moves(t0):
    """Known limit: if ESPN's stop status persists through overtime while the changer is elsewhere, it returns up to
    300 s after the stop began."""
    params, stop, third = _nhl_games()
    d = Decider(params)
    d.step(t0, [third()], {"2": PLAY})
    d.step(secs(t0, 700), [stop(), third()], {"1": IDLE, "2": PLAY})
    for at in (820, 880, 940, 990):                                                       # plays from +120 s, status still the stop
        assert d.step(secs(t0, at), [stop(), third()], {"1": PLAY, "2": PLAY}).pick.event_id == "2", at
    dec = d.step(secs(t0, 1000), [stop(), third()], {"1": PLAY, "2": PLAY})               # +300 s and in play
    assert dec.reason == "hop_rerank" and dec.pick.event_id == "1"
    d2 = Decider(params)
    d2.step(t0, [third()], {"2": PLAY})
    d2.step(secs(t0, 700), [stop(), third()], {"1": IDLE, "2": PLAY})
    d2.step(secs(t0, 820), [stop(), third()], {"1": PLAY, "2": PLAY})
    dec = d2.step(secs(t0, 880), [stop("2"), third()], {"1": PLAY, "2": PLAY})            # the status moves: at once
    assert dec.reason == "hop_rerank" and dec.pick.event_id == "1"
