from datetime import timedelta

from whiparound.decider import Decider
from whiparound.leverage import Params, PlayState, score
from conftest import make_channel, make_game

P = Params()
LISTED = ["Notre Dame Fighting Irish"]


def scored(event_id, **kw):
    home_team = kw.pop("home_team", "Home")
    away_team = kw.pop("away_team", "Away")
    g = make_game(event_id, **kw)
    return score(g, make_channel(event_id, home_team=home_team, away_team=away_team), LISTED, {}, P)


def test_initial_pick_and_still_best(t0):
    d = Decider(P)
    a = scored("1", home_wp=0.5)
    b = scored("2", home_wp=0.8)
    dec = d.step(t0, [a, b])
    assert dec.switched and dec.reason == "initial" and dec.pick.event_id == "1"
    dec = d.step(t0 + timedelta(seconds=60), [a, b])
    assert not dec.switched and dec.reason == "still_best"


def test_dwell_holds_then_hysteresis_decides(t0):
    d = Decider(P)
    cur = scored("1", home_wp=0.5)
    d.step(t0, [cur])
    # challenger slightly better, same tier: held by dwell, then by hysteresis (gap 0.05 < 0.15)
    chal = scored("2", home_wp=0.5, period=4, clock_s=10.0)
    cur2 = scored("1", home_wp=0.5, period=4, clock_s=800.0)   # lower progress -> lower leverage
    assert chal.tier == cur2.tier and 0 < chal.leverage - cur2.leverage < 0.15
    dec = d.step(t0 + timedelta(seconds=300), [chal, cur2])
    assert not dec.switched and dec.reason == "dwell"
    dec = d.step(t0 + timedelta(seconds=601), [chal, cur2])
    assert not dec.switched and dec.reason == "hysteresis"
    # a big enough gap switches
    far = scored("3", home_wp=0.5, period=4, clock_s=10.0)
    weak = scored("1", home_wp=0.72, period=3, clock_s=800.0)
    assert far.leverage - weak.leverage >= 0.15
    dec = d.step(t0 + timedelta(seconds=602), [far, weak])
    assert dec.switched and dec.reason == "leverage" and dec.pick.event_id == "3" and dec.previous == "1"


def test_better_tier_switches_after_dwell_only(t0):
    d = Decider(P)
    other = scored("1", home_wp=0.5, period=3, clock_s=600.0)
    d.step(t0, [other])
    nd = scored("2", home_wp=0.9, period=1, clock_s=800.0, away_team="Notre Dame Fighting Irish")
    assert nd.tier < other.tier and nd.leverage < other.leverage
    dec = d.step(t0 + timedelta(seconds=100), [nd, other])
    assert not dec.switched and dec.reason == "dwell"
    dec = d.step(t0 + timedelta(seconds=700), [nd, other])
    assert dec.switched and dec.reason == "better_tier" and dec.pick.event_id == "2"


def test_halftime_and_final_are_free_switches(t0):
    d = Decider(P)
    d.step(t0, [scored("1", home_wp=0.5)])
    half = scored("1", status_type_id="23", period=2, clock_s=0.0, home_wp=None, home_score=10, away_score=13)
    other = scored("2", home_wp=0.6, period=2)
    dec = d.step(t0 + timedelta(seconds=30), [other, half])
    assert dec.switched and dec.reason == "halftime" and dec.pick.event_id == "2"
    d2 = Decider(P)
    d2.step(t0, [scored("1", home_wp=0.5)])
    # ESPN still lists it live in `state` for our ranking only when live; emulate a post game that is still ranked
    final = scored("1", home_wp=None, home_score=31, away_score=24)
    final = final.__class__(**{**final.__dict__, "game": final.game.__class__(**{**final.game.__dict__, "state": "post"})})
    dec = d2.step(t0 + timedelta(seconds=30), [scored("3", home_wp=0.6), final])
    assert dec.switched and dec.reason == "final"


def test_current_gone_takes_top(t0):
    d = Decider(P)
    d.step(t0, [scored("1", home_wp=0.5)])
    dec = d.step(t0 + timedelta(seconds=30), [scored("2", home_wp=0.6)])
    assert dec.switched and dec.reason == "current_gone" and dec.pick.event_id == "2"
    dec = d.step(t0 + timedelta(seconds=60), [])
    assert dec.switched and dec.pick is None and dec.reason == "nothing_live"


def test_lock_in_holds_a_close_finish(t0):
    d = Decider(P)
    d.step(t0, [scored("1", home_wp=0.5)])
    cur = scored("1", period=4, clock_s=90.0, home_score=21, away_score=17, home_wp=0.55)
    better = scored("2", period=5, clock_s=0.0, home_wp=0.5)  # overtime, clearly higher leverage
    assert better.leverage - cur.leverage >= 0.15
    dec = d.step(t0 + timedelta(seconds=900), [better, cur])
    assert not dec.switched and dec.reason == "lock_in"
    # a two-score margin releases the lock
    cur_wide = scored("1", period=4, clock_s=90.0, home_score=21, away_score=10, home_wp=0.9)
    dec = d.step(t0 + timedelta(seconds=901), [better, cur_wide])
    assert dec.switched and dec.reason == "leverage"


def test_pin_overrides_until_expiry_or_absence(t0):
    d = Decider(P)
    a, b = scored("1", home_wp=0.5, period=3, clock_s=600.0), scored("2", home_wp=0.95, period=3, clock_s=600.0)
    d.step(t0, [a, b])
    d.pin("2", t0 + timedelta(minutes=30))
    dec = d.step(t0 + timedelta(seconds=60), [a, b])
    assert dec.switched and dec.reason == "pinned" and dec.pick.event_id == "2"
    dec = d.step(t0 + timedelta(minutes=31), [a, b])
    assert dec.reason in ("dwell", "hysteresis", "leverage", "better_tier") and d.pinned is None
    d.pin("9", t0 + timedelta(hours=1))
    dec = d.step(t0 + timedelta(minutes=32), [a, b])
    assert dec.reason != "pinned"  # a pin on a game that is not live is ignored


# -- break hop ------------------------------------------------------------------------------------------------------
PLAY, BREAK, IDLE = PlayState(True, False), PlayState(False, True), PlayState(False, False)


def _two(**kw):
    """Games 1 (better) and 2, the same tier (unranked, not listed)."""
    a = scored("1", home_wp=0.5, period=4, clock_s=600.0, **kw)
    b = scored("2", home_wp=0.6, period=3, clock_s=600.0, **kw)
    assert a.tier == b.tier and a.leverage > b.leverage
    return a, b


def test_hop_to_same_tier_in_play_game(t0):
    d = Decider(P)
    a, b = _two()
    d.step(t0, [a, b])
    assert d.current == "1"
    dec = d.step(t0 + timedelta(seconds=60), [a, b], {"1": BREAK, "2": PLAY})
    assert dec.switched and dec.hopped and dec.reason == "hop" and dec.pick.event_id == "2" and dec.previous == "1"
    assert d.hopped_from == "1"


def test_no_hop_to_a_lower_tier_game(t0):
    d = Decider(P)
    nd = scored("1", home_wp=0.5, period=4, clock_s=600.0, away_team="Notre Dame Fighting Irish")
    low = scored("2", home_wp=0.5, period=4, clock_s=600.0)
    assert low.tier > nd.tier
    d.step(t0, [nd, low])
    dec = d.step(t0 + timedelta(seconds=60), [nd, low], {"1": BREAK, "2": PLAY})
    assert not dec.switched and not dec.hopped and dec.reason == "still_best" and d.hopped_from is None
    # off the top pick, the normal dwell path decides instead
    d2 = Decider(P)
    d2.step(t0, [low])
    dec = d2.step(t0 + timedelta(seconds=60), [nd, low], {"2": BREAK, "1": IDLE})
    assert dec.reason == "dwell" and not dec.hopped


def test_hop_rerank_returns_to_the_top_game_without_dwell(t0):
    d = Decider(P)
    a, b = _two()
    d.step(t0, [a, b])
    d.step(t0 + timedelta(seconds=60), [a, b], {"1": BREAK, "2": PLAY})
    dec = d.step(t0 + timedelta(seconds=70), [a, b], {"1": IDLE, "2": PLAY})  # inside the minimum stay: hold
    assert not dec.switched and dec.reason == "hop_stay" and d.current == "2"
    dec = d.step(t0 + timedelta(seconds=155), [a, b], {"1": IDLE, "2": PLAY})  # top still between plays: hold, no dwell/switch
    assert not dec.switched and dec.reason == "hop_hold" and d.current == "2"
    dec = d.step(t0 + timedelta(seconds=160), [a, b], {"1": PLAY, "2": PLAY})
    assert dec.switched and dec.hopped and dec.reason == "hop_rerank" and dec.pick.event_id == "1"
    assert d.hopped_from is None
    assert d.step(t0 + timedelta(seconds=220), [a, b], {"1": PLAY, "2": PLAY}).reason == "still_best"


def test_hop_interval_limits_a_second_hop(t0):
    d = Decider(P)
    a, b = _two()
    d.step(t0, [a, b])
    d.step(t0 + timedelta(seconds=60), [a, b], {"1": BREAK, "2": PLAY})            # hop 1 -> 2
    d.step(t0 + timedelta(seconds=160), [a, b], {"1": PLAY, "2": PLAY})            # rerank back to 1 (after the stay)
    assert d.current == "1"
    dec = d.step(t0 + timedelta(seconds=200), [a, b], {"1": BREAK, "2": PLAY})     # 140 s after the first hop
    assert not dec.hopped and dec.reason == "still_best" and d.current == "1"
    dec = d.step(t0 + timedelta(seconds=250), [a, b], {"1": BREAK, "2": PLAY})     # 190 s after it
    assert dec.hopped and dec.reason == "hop"


def test_destination_in_break_hops_again_when_allowed(t0):
    d = Decider(P)
    a, b = _two()
    c = scored("3", home_wp=0.7, period=3, clock_s=600.0)
    d.step(t0, [a, b, c])
    d.step(t0 + timedelta(seconds=60), [a, b, c], {"1": BREAK, "2": PLAY, "3": PLAY})
    dec = d.step(t0 + timedelta(seconds=300), [a, b, c], {"1": IDLE, "2": BREAK, "3": PLAY})
    assert dec.hopped and dec.reason == "hop" and dec.pick.event_id == "3" and d.hopped_from == "2"


def test_normal_switch_clears_hopped_from(t0):
    d = Decider(P)
    a, b = _two()
    d.step(t0, [a, b])
    d.step(t0 + timedelta(seconds=60), [a, b], {"1": BREAK, "2": PLAY})
    assert d.hopped_from == "1"
    dec = d.step(t0 + timedelta(seconds=90), [b])   # the top game is gone: current_gone is a normal take of the new top
    assert dec.reason == "still_best"
    d2 = Decider(P)
    d2.step(t0, [a, b])
    d2.step(t0 + timedelta(seconds=60), [a, b], {"1": BREAK, "2": PLAY})
    dec = d2.step(t0 + timedelta(seconds=90), [a])
    assert dec.reason == "current_gone" and d2.hopped_from is None


def test_play_state_none_is_unchanged(t0):
    d = Decider(P)
    a, b = _two()
    d.step(t0, [a, b])
    dec = d.step(t0 + timedelta(seconds=60), [a, b])
    assert dec.reason == "still_best" and not dec.hopped and d.hopped_from is None and d.last_hop_at is None


def test_on_a_hop_destination_a_better_in_play_game_below_the_top_is_taken(t0):
    """2026-10-17 21:34Z: on Ole Miss (hop), Alabama-Tennessee (top) at halftime, Auburn-Georgia (ranked above Ole Miss)
    in play: move to Auburn-Georgia and stay in hop mode (not the top pick); then back to the top when it plays."""
    d = Decider(P)
    # all tier "other" here (no listed, no ranks); leverage via win probability: 0.5 tied > 0.6 > 0.9
    top = scored("71", home_wp=0.5, period=2); mid = scored("72", home_wp=0.6, period=2); dest = scored("73", home_wp=0.9, period=2)  # Q2: no lock-in
    ranked = [top, mid, dest]
    d.step(t0, ranked, {"71": PlayState(True, False), "72": PlayState(False, False), "73": PlayState(True, False)})
    r = d.step(t0 + timedelta(seconds=20), ranked, {"71": PlayState(False, True), "72": PlayState(False, False), "73": PlayState(True, False)})
    assert r.reason == "hop" and r.pick.event_id == "73"
    r = d.step(t0 + timedelta(seconds=60), ranked, {"71": PlayState(False, True), "72": PlayState(True, False), "73": PlayState(True, False)})
    assert r.reason == "hop_stay" and r.pick.event_id == "73"  # inside the minimum stay
    r = d.step(t0 + timedelta(seconds=115), ranked, {"71": PlayState(False, True), "72": PlayState(True, False), "73": PlayState(True, False)})
    assert r.reason == "hop_rerank" and r.pick.event_id == "72" and d.hopped_from is not None
    r = d.step(t0 + timedelta(seconds=135), ranked, {"71": PlayState(True, False), "72": PlayState(True, False), "73": PlayState(True, False)})
    assert r.reason == "hop_rerank" and r.pick.event_id == "71" and d.hopped_from is None


def test_hop_destination_is_kept_for_the_minimum_stay(t0):
    """2026-10-17 21:43Z: hopped on a score and bounced back 20 s later on the extra point. Stay at least hop_min_stay_s."""
    d = Decider(P)
    top = scored("81", home_wp=0.5, period=2); dest = scored("82", home_wp=0.9, period=2)
    ranked = [top, dest]
    d.step(t0, ranked, {"81": PlayState(True, False), "82": PlayState(True, False)})
    r = d.step(t0 + timedelta(seconds=20), ranked, {"81": PlayState(False, True), "82": PlayState(True, False)})
    assert r.reason == "hop"
    r = d.step(t0 + timedelta(seconds=40), ranked, {"81": PlayState(True, False), "82": PlayState(True, False)})
    assert r.reason == "hop_stay" and r.pick.event_id == "82"
    r = d.step(t0 + timedelta(seconds=20 + 95), ranked, {"81": PlayState(True, False), "82": PlayState(True, False)})
    assert r.reason == "hop_rerank" and r.pick.event_id == "81"


# -- scheduled stop: leave for any game in play ------------------------------------------------------------------------
from dataclasses import replace  # noqa: E402

from whiparound.sport import NHL  # noqa: E402

ND = "Notre Dame Fighting Irish"


def _at_stop(event_id, **kw):
    """A listed team's (ND, tier 0) game at halftime."""
    kw.setdefault("status_type_id", "23")
    kw.setdefault("period", 2)
    kw.setdefault("clock_s", 0.0)
    kw.setdefault("home_wp", None)
    kw.setdefault("home_score", 10)
    kw.setdefault("away_score", 13)
    kw.setdefault("away_team", ND)
    return scored(event_id, **kw)


def _listed_stop_setup(t0, *others):
    """The listed game 1 on screen and the top pick; `others` are further games. Returns (decider, ranked)."""
    d = Decider(P)
    live = scored("1", home_wp=0.5, period=2, away_team=ND)
    d.step(t0, [live, *others])
    assert d.current == "1"
    half = _at_stop("1")
    ranked = [half, *others]
    assert ranked[0].event_id == "1" and half.game.halftime and half.tier == 0
    assert all(o.tier > half.tier for o in others)
    return d, ranked


def _unranked(event_id, wp=0.5, **kw):
    g = scored(event_id, home_wp=wp, period=2, **kw)
    assert g.tier == 2
    return g


def _ranked_game(event_id, wp=0.5):
    g = scored(event_id, home_wp=wp, period=2, home_rank=5)
    assert g.tier == 1
    return g


def test_stop_hop_listed_top_pick_at_halftime_leaves_for_an_unranked_game(t0):
    other = _unranked("2")
    d, ranked = _listed_stop_setup(t0, other)
    now = t0 + timedelta(seconds=60)
    dec = d.step(now, ranked, {"1": BREAK, "2": PLAY})   # the runner marks the game on screen in_break at halftime
    assert dec.switched and dec.hopped and dec.reason == "hop_halftime" and dec.pick.event_id == "2"
    assert dec.previous == "1" and d.hopped_from == "1" and d.last_hop_at == now and d.current == "2"
    # without the break flag the result is the same
    d2, ranked2 = _listed_stop_setup(t0, other)
    dec = d2.step(now, ranked2, {"1": IDLE, "2": PLAY})
    assert dec.reason == "hop_halftime" and dec.hopped


def test_stop_hop_takes_the_better_ranked_of_two_games_in_play(t0):
    rk, un = _ranked_game("2"), _unranked("3")
    d, ranked = _listed_stop_setup(t0, rk, un)
    dec = d.step(t0 + timedelta(seconds=60), ranked, {"1": BREAK, "2": PLAY, "3": PLAY})
    assert dec.reason == "hop_halftime" and dec.pick.event_id == "2"
    # the ranked game is not in play: the unranked one that is
    d2, ranked2 = _listed_stop_setup(t0, rk, un)
    dec = d2.step(t0 + timedelta(seconds=60), ranked2, {"1": BREAK, "2": IDLE, "3": PLAY})
    assert dec.reason == "hop_halftime" and dec.pick.event_id == "3"


def test_stop_with_nothing_else_in_play_stays(t0):
    other = _unranked("2")
    d, ranked = _listed_stop_setup(t0, other)
    for minutes in (1, 5, 15):
        dec = d.step(t0 + timedelta(minutes=minutes), ranked, {"1": BREAK, "2": IDLE})
        assert not dec.switched and not dec.hopped and dec.reason == "still_best" and d.current == "1"
    assert d.hopped_from is None and d.last_hop_at is None
    # a game that is in play but not live, or itself at its stop, is not a destination
    half2 = _at_stop("2", away_team="Away")
    d2, ranked2 = _listed_stop_setup(t0, half2)
    dec = d2.step(t0 + timedelta(minutes=1), ranked2, {"1": BREAK, "2": PLAY})
    assert dec.reason == "still_best"


def test_stop_off_the_top_pick_with_the_top_pick_in_play_is_the_halftime_free_switch(t0):
    d = Decider(P)
    d.step(t0, [scored("1", home_wp=0.5)])
    half = scored("1", status_type_id="23", period=2, clock_s=0.0, home_wp=None, home_score=10, away_score=13)
    top = scored("2", home_wp=0.6, period=2)
    third = scored("3", home_wp=0.9, period=2)
    ranked = [top, third, half]
    assert [s.event_id for s in ranked] == ["2", "3", "1"]
    dec = d.step(t0 + timedelta(seconds=30), ranked, {"1": BREAK, "2": PLAY, "3": PLAY})
    assert dec.switched and dec.reason == "halftime" and dec.pick.event_id == "2" and not dec.hopped


def test_stop_off_the_top_pick_with_the_top_pick_also_at_its_stop_goes_to_a_third_game(t0):
    d = Decider(P)
    d.step(t0, [scored("1", home_wp=0.5, period=2, away_team="Away")])
    top = _at_stop("2")                                    # listed, at halftime
    cur = _at_stop("1", away_team="Away")                  # unranked, at halftime
    third = _unranked("3")
    ranked = [top, third, cur]
    assert [s.event_id for s in ranked] == ["2", "3", "1"]
    dec = d.step(t0 + timedelta(seconds=30), ranked, {"1": BREAK, "2": IDLE, "3": PLAY})
    assert dec.switched and dec.reason == "hop_halftime" and dec.pick.event_id == "3" and dec.hopped
    # the third game is live and not at its stop but has no fresh play: it is taken, waiting on the top pick
    d2 = Decider(P)
    d2.step(t0, [scored("1", home_wp=0.5, period=2, away_team="Away")])
    dec = d2.step(t0 + timedelta(seconds=30), ranked, {"1": BREAK, "2": IDLE, "3": IDLE})
    assert dec.reason == "hop_halftime" and dec.pick.event_id == "3" and dec.hopped and d2.waiting_on == "2"
    # every other live game is at its stop too: the top pick, as before
    d3 = Decider(P)
    d3.step(t0, [scored("1", home_wp=0.5, period=2, away_team="Away")])
    both_stop = [top, _at_stop("3", away_team="Away"), cur]
    dec = d3.step(t0 + timedelta(seconds=30), both_stop, {"1": BREAK, "2": IDLE, "3": IDLE})
    assert dec.reason == "halftime" and dec.pick.event_id == "2" and not dec.hopped


def test_stop_hop_destination_is_held_while_the_left_game_is_at_its_stop(t0):
    other = _unranked("2")
    d, ranked = _listed_stop_setup(t0, other)
    d.step(t0 + timedelta(seconds=60), ranked, {"1": BREAK, "2": PLAY})
    assert d.current == "2"
    # inside the minimum stay
    dec = d.step(t0 + timedelta(seconds=100), ranked, {"1": IDLE, "2": PLAY})
    assert not dec.switched and dec.reason == "hop_stay"
    # past hop_min_stay_s (90) and past dwell_s (600): still held, never bounced back to the game at its stop
    for secs in (160, 400, 700, 1200):
        dec = d.step(t0 + timedelta(seconds=secs), ranked, {"1": IDLE, "2": PLAY})
        assert not dec.switched and dec.reason == "hop_hold" and d.current == "2"


def test_stop_hop_returns_on_the_first_play_of_the_left_game(t0):
    other = _unranked("2")
    d, ranked = _listed_stop_setup(t0, other)
    d.step(t0 + timedelta(seconds=60), ranked, {"1": BREAK, "2": PLAY})
    live = [scored("1", home_wp=0.5, period=3, away_team=ND), other]     # second half: no longer at its stop
    dec = d.step(t0 + timedelta(seconds=1000), ranked, {"1": PLAY, "2": PLAY})   # status still says halftime
    assert dec.switched and dec.reason == "hop_rerank" and dec.pick.event_id == "1" and d.hopped_from is None
    assert d.step(t0 + timedelta(seconds=1060), live, {"1": PLAY, "2": PLAY}).reason == "still_best"


def test_stop_hop_returns_on_status_before_any_play(t0):
    other = _unranked("2")
    d, ranked = _listed_stop_setup(t0, other)
    d.step(t0 + timedelta(seconds=60), ranked, {"1": BREAK, "2": PLAY})
    kickoff = [scored("1", home_wp=0.5, period=3, away_team=ND), other]   # live, no longer at its stop, no play yet
    assert not kickoff[0].game.halftime and kickoff[0].game.live
    # hop_min_stay_s still applies
    dec = d.step(t0 + timedelta(seconds=100), kickoff, {"1": IDLE, "2": PLAY})
    assert not dec.switched and dec.reason == "hop_stay"
    dec = d.step(t0 + timedelta(seconds=155), kickoff, {"1": IDLE, "2": PLAY})
    assert dec.switched and dec.reason == "hop_rerank" and dec.pick.event_id == "1" and d.hopped_from is None
    assert d.current == "1"


def test_status_return_applies_only_after_a_scheduled_stop_hop(t0):
    """After an ad-break hop the left game is live and not at a stop, yet nothing returns it until it plays."""
    d = Decider(P)
    a, b = _two()
    d.step(t0, [a, b])
    d.step(t0 + timedelta(seconds=60), [a, b], {"1": BREAK, "2": PLAY})
    assert d.hopped_from == "1"
    dec = d.step(t0 + timedelta(seconds=155), [a, b], {"1": IDLE, "2": PLAY})
    assert dec.reason == "hop_hold" and d.current == "2"


def test_stop_hop_ignores_hop_min_interval_and_sets_it_for_ad_break_hops(t0):
    other = _unranked("2")
    # an ad-break hop 60 s earlier does not block the stop hop (two listed games: the same tier, so the ad-break rule hops)
    d = Decider(P)
    g1 = scored("1", home_wp=0.5, period=2, away_team=ND)
    g2 = scored("2", home_wp=0.6, period=2, away_team=ND)
    assert g1.tier == g2.tier == 0 and g1.leverage > g2.leverage
    d.step(t0, [g1, g2])
    dec = d.step(t0 + timedelta(seconds=60), [g1, g2], {"1": BREAK, "2": PLAY})
    assert dec.reason == "hop" and d.current == "2"
    dec = d.step(t0 + timedelta(seconds=160), [g1, g2], {"1": PLAY, "2": PLAY})
    assert dec.reason == "hop_rerank" and d.current == "1"
    now = t0 + timedelta(seconds=170)                               # 110 s after the ad-break hop (interval is 180 s)
    dec = d.step(now, [_at_stop("1"), g2], {"1": BREAK, "2": PLAY})
    assert dec.reason == "hop_halftime" and dec.pick.event_id == "2" and dec.hopped and d.last_hop_at == now
    # a stop hop does not let an ad-break hop through inside the interval
    d2, ranked = _listed_stop_setup(t0, other)
    d2.step(t0 + timedelta(seconds=60), ranked, {"1": BREAK, "2": PLAY})                # stop hop 1 -> 2
    d2.step(t0 + timedelta(seconds=160), [scored("1", home_wp=0.5, period=3, away_team=ND), other],
            {"1": PLAY, "2": PLAY})                                                      # back to 1
    assert d2.current == "1"
    live = [scored("1", home_wp=0.5, period=3, away_team=ND), other]
    dec = d2.step(t0 + timedelta(seconds=200), live, {"1": BREAK, "2": PLAY})            # 140 s after the stop hop
    assert not dec.hopped and dec.reason == "still_best"


def test_ad_break_rule_is_untouched_off_a_scheduled_stop(t0):
    d = Decider(P)
    nd = scored("1", home_wp=0.5, period=4, clock_s=600.0, away_team=ND)
    low = scored("2", home_wp=0.5, period=4, clock_s=600.0)
    d.step(t0, [nd, low])
    dec = d.step(t0 + timedelta(seconds=60), [nd, low], {"1": BREAK, "2": PLAY})
    assert not dec.switched and dec.reason == "still_best"


NHL_P = NHL.params


def _nhl(event_id, **kw):
    kw.setdefault("home_wp", None)
    g = replace(make_game(event_id, **kw), rules=NHL.rules)
    return score(g, make_channel(event_id, home_team="Home", away_team="Away"), LISTED, {}, NHL_P)


def _nhl_listed(event_id, **kw):
    g = replace(make_game(event_id, home_wp=None, **kw), rules=NHL.rules)
    return score(g, make_channel(event_id, home_team="Home", away_team=ND), LISTED, {}, NHL_P)


def test_nhl_intermission_hops_for_any_game_in_play(t0):
    d = Decider(NHL_P)
    d.step(t0, [_nhl_listed("1", period=1, clock_s=600.0, home_score=1, away_score=0)])
    inter = _nhl_listed("1", status_type_id="22", period=1, clock_s=0.0, home_score=1, away_score=0)
    other = _nhl("2", period=1, clock_s=300.0, home_score=0, away_score=0)
    assert inter.game.halftime and inter.tier == 0 and other.tier > inter.tier
    dec = d.step(t0 + timedelta(seconds=60), [inter, other], {"1": BREAK, "2": PLAY})
    assert dec.reason == "hop_halftime" and dec.pick.event_id == "2" and dec.hopped
    live = [_nhl_listed("1", period=2, clock_s=1200.0, home_score=1, away_score=0), other]
    dec = d.step(t0 + timedelta(seconds=200), live, {"1": IDLE, "2": PLAY})
    assert dec.reason == "hop_rerank" and dec.pick.event_id == "1"


def test_nhl_lock_in_after_a_tied_third_period_still_holds(t0):
    d = Decider(NHL_P)
    d.step(t0, [_nhl_listed("1", period=3, clock_s=600.0, home_score=2, away_score=2)])
    inter = _nhl_listed("1", status_type_id="22", period=3, clock_s=0.0, home_score=2, away_score=2)
    other = _nhl("2", period=1, clock_s=300.0, home_score=0, away_score=0)
    assert inter.game.period >= inter.game.rules.regulation_periods and inter.game.margin <= NHL_P.lock_in_margin
    dec = d.step(t0 + timedelta(seconds=60), [inter, other], {"1": BREAK, "2": PLAY})
    assert not dec.switched and not dec.hopped and dec.reason == "still_best" and d.current == "1"


def test_play_state_none_makes_no_stop_hop(t0):
    other = _unranked("2")
    d, ranked = _listed_stop_setup(t0, other)
    dec = d.step(t0 + timedelta(seconds=60), ranked)
    assert dec.reason == "still_best" and not dec.hopped and d.last_hop_at is None and d.hopped_from is None


def test_status_return_survives_an_ad_break_hop_off_the_destination(t0):
    d, ranked = _listed_stop_setup(t0, _unranked("2"), _unranked("3", wp=0.6))
    d.step(t0 + timedelta(seconds=60), ranked, {"1": BREAK, "2": PLAY, "3": PLAY})
    assert d.current == "2" and d.waiting_on == "1"
    live = [scored("1", home_wp=0.5, period=3, away_team=ND), ranked[1], ranked[2]]
    dec = d.step(t0 + timedelta(seconds=300), ranked, {"1": IDLE, "2": BREAK, "3": PLAY})   # ad break on the destination
    assert dec.reason == "hop" and dec.pick.event_id == "3" and d.waiting_on == "1" and d.hopped_from == "2"
    dec = d.step(t0 + timedelta(seconds=330), live, {"1": IDLE, "2": IDLE, "3": PLAY})      # inside the minimum stay
    assert dec.reason == "hop_stay"
    dec = d.step(t0 + timedelta(seconds=420), live, {"1": IDLE, "2": IDLE, "3": PLAY})      # status moved on, no play yet
    assert dec.switched and dec.reason == "hop_rerank" and dec.pick.event_id == "1"
    assert d.waiting_on is None and d.hopped_from is None


def test_first_play_return_works_after_an_ad_break_hop_off_the_destination(t0):
    d, ranked = _listed_stop_setup(t0, _unranked("2"), _unranked("3", wp=0.6))
    d.step(t0 + timedelta(seconds=60), ranked, {"1": BREAK, "2": PLAY, "3": PLAY})
    d.step(t0 + timedelta(seconds=300), ranked, {"1": IDLE, "2": BREAK, "3": PLAY})
    dec = d.step(t0 + timedelta(seconds=420), ranked, {"1": PLAY, "2": IDLE, "3": PLAY})   # status still says halftime
    assert dec.reason == "hop_rerank" and dec.pick.event_id == "1" and d.waiting_on is None


def test_waiting_on_survives_hold_and_rerank_between_other_games(t0):
    d, ranked = _listed_stop_setup(t0, _unranked("2"), _unranked("3", wp=0.6), _unranked("4", wp=0.7))
    d.step(t0 + timedelta(seconds=60), ranked, {"1": BREAK, "2": PLAY, "3": PLAY, "4": PLAY})
    assert d.current == "2"
    d.step(t0 + timedelta(seconds=100), ranked, {"1": IDLE, "2": PLAY, "3": PLAY, "4": PLAY})   # hop_stay
    assert d.waiting_on == "1"
    d.step(t0 + timedelta(seconds=200), ranked, {"1": IDLE, "2": PLAY, "3": PLAY, "4": PLAY})   # hop_hold
    assert d.waiting_on == "1" and d.current == "2"


def test_waiting_on_is_cleared_when_the_game_is_gone_or_the_pick_is_none_or_a_normal_switch_happens(t0):
    # the game waited on leaves the ranked list
    d, ranked = _listed_stop_setup(t0, _unranked("2"))
    d.step(t0 + timedelta(seconds=60), ranked, {"1": BREAK, "2": PLAY})
    assert d.waiting_on == "1"
    d.step(t0 + timedelta(seconds=200), [ranked[1]], {"2": PLAY})
    assert d.waiting_on is None
    # nothing live
    d, ranked = _listed_stop_setup(t0, _unranked("2"))
    d.step(t0 + timedelta(seconds=60), ranked, {"1": BREAK, "2": PLAY})
    dec = d.step(t0 + timedelta(seconds=200), [], {})
    assert dec.pick is None and d.waiting_on is None
    # the destination goes away: current_gone is a non-hop switch
    d, ranked = _listed_stop_setup(t0, _unranked("2"), _unranked("3", wp=0.6))
    d.step(t0 + timedelta(seconds=60), ranked, {"1": BREAK, "2": PLAY, "3": PLAY})
    assert d.waiting_on == "1"
    dec = d.step(t0 + timedelta(seconds=200), [ranked[0], ranked[2]], {"1": IDLE, "3": IDLE})
    assert dec.reason == "hop_halftime" and dec.pick.event_id == "3" and d.waiting_on == "1"   # 3 is live, not at its stop
    d, ranked = _listed_stop_setup(t0, _unranked("2"), _unranked("3", wp=0.6))
    d.step(t0 + timedelta(seconds=60), ranked, {"1": BREAK, "2": PLAY, "3": PLAY})
    dec = d.step(t0 + timedelta(seconds=200), [ranked[0]], {"1": IDLE})                         # no other live game: the top pick
    assert dec.reason == "current_gone" and d.waiting_on is None
    # a pin is a non-hop switch
    d, ranked = _listed_stop_setup(t0, _unranked("2"), _unranked("3", wp=0.6))
    d.step(t0 + timedelta(seconds=60), ranked, {"1": BREAK, "2": PLAY, "3": PLAY})
    d.pin("3", t0 + timedelta(hours=1))
    d.step(t0 + timedelta(seconds=100), ranked, {"1": IDLE, "2": PLAY, "3": PLAY})
    assert d.waiting_on is None
    # the current game becomes the top pick
    d, ranked = _listed_stop_setup(t0, _unranked("2"))
    d.step(t0 + timedelta(seconds=60), ranked, {"1": BREAK, "2": PLAY})
    d.step(t0 + timedelta(seconds=300), [ranked[1], ranked[0]], {"1": IDLE, "2": PLAY})   # the ranking now puts 2 first
    assert d.current == "2" and d.waiting_on is None and d.hopped_from is None


def test_waiting_on_is_cleared_on_the_return(t0):
    d, ranked = _listed_stop_setup(t0, _unranked("2"))
    d.step(t0 + timedelta(seconds=60), ranked, {"1": BREAK, "2": PLAY})
    live = [scored("1", home_wp=0.5, period=3, away_team=ND), ranked[1]]
    dec = d.step(t0 + timedelta(seconds=200), live, {"1": PLAY, "2": PLAY})
    assert dec.reason == "hop_rerank" and d.current == "1" and d.waiting_on is None


def test_initial_with_the_top_pick_at_its_stop_goes_to_a_game_in_play(t0):
    other = _unranked("2")
    ranked = [_at_stop("1"), other]
    d = Decider(P)
    dec = d.step(t0, ranked, {"1": IDLE, "2": PLAY})
    assert dec.switched and dec.hopped and dec.reason == "hop_halftime" and dec.pick.event_id == "2"
    assert dec.previous is None and d.waiting_on == "1" and d.hopped_from == "1" and d.last_hop_at == t0
    # another live game, not at its stop, without a fresh play: that game, waiting on the top pick
    d = Decider(P)
    dec = d.step(t0, ranked, {"1": IDLE, "2": IDLE})
    assert dec.reason == "hop_halftime" and dec.pick.event_id == "2" and dec.hopped and d.waiting_on == "1"
    # no other live game, or every other live game at its stop too: the top pick, as before
    d = Decider(P)
    dec = d.step(t0, [_at_stop("1")], {"1": IDLE})
    assert dec.reason == "initial" and dec.pick.event_id == "1" and not dec.hopped and d.waiting_on is None
    d = Decider(P)
    dec = d.step(t0, [_at_stop("1"), _at_stop("2", away_team="Away")], {"1": IDLE, "2": IDLE})
    assert dec.reason == "initial" and dec.pick.event_id == "1" and not dec.hopped and d.waiting_on is None
    # without play_state: unchanged
    d = Decider(P)
    dec = d.step(t0, ranked)
    assert dec.reason == "initial" and dec.pick.event_id == "1" and d.waiting_on is None


def test_current_gone_with_the_top_pick_at_its_stop_goes_to_a_game_in_play(t0):
    d = Decider(P)
    d.step(t0, [scored("9", home_wp=0.5, period=2)])
    other = _unranked("2")
    ranked = [_at_stop("1"), other]
    dec = d.step(t0 + timedelta(seconds=60), ranked, {"1": IDLE, "2": PLAY})
    assert dec.switched and dec.reason == "hop_halftime" and dec.pick.event_id == "2" and dec.previous == "9"
    assert d.waiting_on == "1"
    d = Decider(P)
    d.step(t0, [scored("9", home_wp=0.5, period=2)])
    dec = d.step(t0 + timedelta(seconds=60), ranked, {"1": IDLE, "2": IDLE})
    assert dec.reason == "hop_halftime" and dec.pick.event_id == "2" and d.waiting_on == "1"   # live, not at its stop
    for alone in ([_at_stop("1")], [_at_stop("1"), _at_stop("2", away_team="Away")]):          # nobody else, or all at a stop
        d = Decider(P)
        d.step(t0, [scored("9", home_wp=0.5, period=2)])
        dec = d.step(t0 + timedelta(seconds=60), alone, {"1": IDLE, "2": IDLE})
        assert dec.reason == "current_gone" and dec.pick.event_id == "1" and d.waiting_on is None
    d = Decider(P)
    d.step(t0, [scored("9", home_wp=0.5, period=2)])
    assert d.step(t0 + timedelta(seconds=60), ranked).reason == "current_gone"


def test_a_destination_that_goes_missing_while_the_left_game_is_at_its_stop_goes_to_a_third_game(t0):
    """What the runner sees: a finished game is not ranked at all, so the destination is current_gone."""
    two, three = _unranked("2", wp=0.5), _unranked("3", wp=0.6)
    d, ranked = _listed_stop_setup(t0, two, three)
    d.step(t0 + timedelta(seconds=60), ranked, {"1": BREAK, "2": PLAY, "3": PLAY})
    dec = d.step(t0 + timedelta(seconds=400), [ranked[0], three], {"1": IDLE, "3": PLAY})
    assert dec.switched and dec.reason == "hop_halftime" and dec.pick.event_id == "3" and d.waiting_on == "1"


def _final(g):
    return replace(g, game=replace(g.game, state="post"))


def test_final_on_a_stop_hop_destination_goes_to_a_game_in_play_not_to_the_game_at_its_stop(t0):
    two, three = _unranked("2", wp=0.5), _unranked("3", wp=0.6)
    d, ranked = _listed_stop_setup(t0, two, three)
    d.step(t0 + timedelta(seconds=60), ranked, {"1": BREAK, "2": PLAY, "3": PLAY})
    assert d.current == "2" and d.hopped_from == "1" and d.waiting_on == "1"
    over = [ranked[0], three, _final(two)]            # 2 has ended; 1 is still at its stop
    assert over[0].game.halftime and over[2].game.state == "post"
    dec = d.step(t0 + timedelta(seconds=400), over, {"1": IDLE, "2": IDLE, "3": PLAY})
    assert dec.switched and dec.hopped and dec.reason == "hop_halftime" and dec.pick.event_id == "3"
    assert d.hopped_from == "1" and d.waiting_on == "1" and d.current == "3"
    # the status return to the left game still works
    live = [scored("1", home_wp=0.5, period=3, away_team=ND), three]
    dec = d.step(t0 + timedelta(seconds=520), live, {"1": IDLE, "3": PLAY})
    assert dec.reason == "hop_rerank" and dec.pick.event_id == "1" and d.hopped_from is None


def test_final_on_a_stop_hop_destination_with_nothing_else_in_play_takes_the_top_pick(t0):
    two = _unranked("2")
    d, ranked = _listed_stop_setup(t0, two)
    d.step(t0 + timedelta(seconds=60), ranked, {"1": BREAK, "2": PLAY})
    dec = d.step(t0 + timedelta(seconds=400), [ranked[0], _final(two)], {"1": IDLE, "2": IDLE})
    assert dec.switched and dec.reason == "final" and dec.pick.event_id == "1" and not dec.hopped
    assert d.hopped_from is None and d.waiting_on is None


def test_final_with_the_top_pick_not_at_its_stop_is_final(t0):
    d = Decider(P)
    d.step(t0, [scored("1", home_wp=0.5)])
    top, third = scored("3", home_wp=0.6), scored("4", home_wp=0.7)
    dec = d.step(t0 + timedelta(seconds=30), [top, third, _final(scored("1", home_wp=None, home_score=31, away_score=24))],
                 {"1": IDLE, "3": PLAY, "4": PLAY})
    assert dec.reason == "final" and dec.pick.event_id == "3" and not dec.hopped


def test_hop_off_a_non_top_stop_returns_to_the_top_pick_on_its_status(t0):
    d = Decider(P)
    d.step(t0, [scored("1", home_wp=0.5, period=2, away_team="Away")])
    top, cur, third = _at_stop("2"), _at_stop("1", away_team="Away"), _unranked("3")
    dec = d.step(t0 + timedelta(seconds=30), [top, third, cur], {"1": BREAK, "2": IDLE, "3": PLAY})
    assert dec.reason == "hop_halftime" and d.hopped_from == "2" and d.waiting_on == "2"
    kickoff = [scored("2", home_wp=0.5, period=3, away_team=ND), third]        # top pick live, no play yet
    dec = d.step(t0 + timedelta(seconds=200), kickoff, {"2": IDLE, "3": PLAY})
    assert dec.switched and dec.reason == "hop_rerank" and dec.pick.event_id == "2" and d.hopped_from is None


def test_final_without_play_state_is_unchanged(t0):
    d, ranked = _listed_stop_setup(t0, _unranked("2"), _unranked("3"))
    d.step(t0 + timedelta(seconds=60), ranked, {"1": BREAK, "2": PLAY, "3": PLAY})
    over = [ranked[0], ranked[2], _final(ranked[1])]
    dec = d.step(t0 + timedelta(seconds=400), over)
    assert dec.reason == "final" and dec.pick.event_id == "1" and not dec.hopped
