"""PREFERENCE_ORDER: the parse, the old TEAM_WEIGHTING name, levels numbered from the order, the upset cut-in."""
import json
from dataclasses import replace
from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest

from conftest import make_channel, make_game
from whiparound.decider import Decider
from whiparound.leverage import (TIER_LISTED, TIER_RANKED, TIER_REST, Params, PlayState, late_close, params_dict,
                                  rank_candidates, score, tier)
from whiparound.log import JsonlLog
from whiparound.preferences import DEFAULT_ORDER, parse_preference_order, resolve_preferences
from whiparound.runner import Runner, configure_params
from whiparound.sport import NCAAF, NHL

LISTED = ["Pittsburgh Panthers"]
DEFAULT = ("listed_teams", "ranked_teams", "listed_conferences")


def with_order(raw, base=Params()):
    return replace(base, preference_order=parse_preference_order(raw))


# -- the parse ------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("raw", [None, "", "   ", " , "])
def test_unset_or_empty_is_the_default(raw):
    assert parse_preference_order(raw) == DEFAULT == DEFAULT_ORDER


def test_reorder_and_omission_appends_the_rest_in_default_order():
    assert parse_preference_order("ranked_teams,listed_teams") == ("ranked_teams", "listed_teams", "listed_conferences")
    assert parse_preference_order("listed_conferences") == ("listed_conferences", "listed_teams", "ranked_teams")
    assert parse_preference_order("ranked_teams") == ("ranked_teams", "listed_teams", "listed_conferences")


def test_upsets_counts_only_if_written():
    assert "upsets" not in parse_preference_order("listed_teams,ranked_teams,listed_conferences")
    assert "upsets" not in parse_preference_order("ranked_teams")
    assert parse_preference_order("upsets") == ("upsets", "listed_teams", "ranked_teams", "listed_conferences")
    assert parse_preference_order("listed_teams,upsets") == ("listed_teams", "upsets", "ranked_teams", "listed_conferences")


def test_case_and_spaces_are_ignored():
    assert parse_preference_order("  Ranked_Teams , LISTED_TEAMS ,Upsets") == (
        "ranked_teams", "listed_teams", "upsets", "listed_conferences")


def test_unknown_word_is_an_error_naming_the_allowed_words():
    with pytest.raises(ValueError) as e:
        parse_preference_order("listed_teams,bogus")
    msg = str(e.value)
    assert "PREFERENCE_ORDER" in msg and "bogus" in msg
    for w in ("listed_teams", "ranked_teams", "listed_conferences", "upsets", "none"):
        assert w in msg


def test_repeated_word_is_an_error():
    with pytest.raises(ValueError, match="listed_teams"):
        parse_preference_order("listed_teams,ranked_teams,LISTED_TEAMS")


def test_none_alone_is_no_preferences_and_none_with_anything_is_an_error():
    assert parse_preference_order("none") == () == parse_preference_order(" NONE ")
    for raw in ("none,upsets", "listed_teams,none", "none,none"):
        with pytest.raises(ValueError, match="none"):
            parse_preference_order(raw)


# -- TEAM_WEIGHTING, the old name ------------------------------------------------------------------------------------
def test_nothing_set_is_the_default_and_no_notice():
    r = resolve_preferences(None, None)
    assert r.order == DEFAULT and r.team_weighting is True and r.deprecated is None


def test_none_means_weighting_off_with_no_notice():
    r = resolve_preferences("none", None)
    assert r.order == () and r.team_weighting is False and r.deprecated is None


@pytest.mark.parametrize("order_raw", [None, "", "none"])
def test_team_weighting_0_alone_still_works_as_none_and_is_deprecated(order_raw):
    r = resolve_preferences(order_raw, "0")
    assert r.order == () and r.team_weighting is False
    assert r.deprecated["setting"] == "TEAM_WEIGHTING" and "PREFERENCE_ORDER=none" in r.deprecated["use"]


def test_team_weighting_set_to_anything_logs_a_notice():
    for raw in ("1", "", "yes", " 0 "):
        assert resolve_preferences(None, raw).deprecated is not None
    assert resolve_preferences(None, "1").team_weighting is True
    assert resolve_preferences(None, "").team_weighting is True       # only "0" ever turned it off
    assert resolve_preferences(None, " 0 ").team_weighting is False
    assert resolve_preferences("upsets", "1").order[0] == "upsets"


def test_team_weighting_0_with_another_order_is_an_error_naming_both():
    for order_raw in ("upsets", "ranked_teams,listed_teams", "listed_teams,ranked_teams,listed_conferences"):
        with pytest.raises(ValueError) as e:
            resolve_preferences(order_raw, "0")
        assert "TEAM_WEIGHTING" in str(e.value) and "PREFERENCE_ORDER" in str(e.value)


def test_configure_params_writes_one_deprecated_line_and_sets_the_flags(tmp_path):
    path = tmp_path / "l.jsonl"
    log = JsonlLog(path)
    p = configure_params(NCAAF, {"TEAM_WEIGHTING": "0", "USE_RANKS": "0"}, log)
    assert p.team_weighting is False and p.use_ranks is False and p.preference_order == ()
    lines = [json.loads(x) for x in path.read_text().splitlines()]
    assert [x["event"] for x in lines] == ["deprecated"]
    assert lines[0]["setting"] == "TEAM_WEIGHTING" and "PREFERENCE_ORDER=none" in lines[0]["use"]


def test_configure_params_quiet_and_unchanged_with_nothing_set(tmp_path):
    path = tmp_path / "l.jsonl"
    normal = dict(dwell_s=600.0, keep_listed_until_period=0, ad_break_hop=True, hop_arrival_wait_s=180.0,
                  channel_changes="normal", commercial_changes="normal")   # CHANNEL_CHANGES / COMMERCIAL_CHANGES unset
    p = configure_params(NCAAF, {}, JsonlLog(path))
    assert p == replace(Params(), **normal) == replace(NCAAF.params, **normal) and not path.exists()
    n = configure_params(NHL, {}, JsonlLog(path))
    assert n == replace(NHL.params, **normal)


def test_configure_params_errors_raise_before_anything_is_logged(tmp_path):
    path = tmp_path / "l.jsonl"
    with pytest.raises(ValueError):
        configure_params(NCAAF, {"PREFERENCE_ORDER": "nope"}, JsonlLog(path))
    with pytest.raises(ValueError):
        configure_params(NCAAF, {"PREFERENCE_ORDER": "upsets", "TEAM_WEIGHTING": "0"}, JsonlLog(path))
    assert not path.exists()


def test_main_exits_2_on_a_bad_order(monkeypatch, tmp_path, capsys):
    from whiparound.runner import main
    monkeypatch.setenv("LOG_PATH", str(tmp_path / "x.jsonl"))
    monkeypatch.setenv("PREFERENCE_ORDER", "nope")
    assert main() == 2
    assert "listed_teams" in capsys.readouterr().err


def test_params_stay_json_safe_and_carry_the_order():
    d = params_dict(with_order("upsets,listed_teams"))
    json.dumps(d)
    assert list(d["preference_order"]) == ["upsets", "listed_teams", "ranked_teams", "listed_conferences"]


# -- levels, numbered from the order -----------------------------------------------------------------------------------
def games():
    """A listed game, a ranked game, an upset game (ranked favourite trailing, in the 3rd quarter), an unremarkable one."""
    docket = {"11": make_channel("11", home_team="Syracuse Orange", away_team="Pittsburgh Panthers"),
              "12": make_channel("12", home_team="Rice Owls", away_team="Tulsa Golden Hurricane"),
              "13": make_channel("13", home_team="Utah Utes", away_team="Ute Rivals"),
              "14": make_channel("14", home_team="Ohio Bobcats", away_team="Oak Rivals")}
    gs = [make_game("11", period=2, clock_s=600.0, home_wp=0.5),
          make_game("12", period=2, clock_s=600.0, home_wp=0.5, home_rank=12),
          make_game("13", period=3, clock_s=600.0, home_score=7, away_score=10, home_rank=3, home_wp=0.4),
          make_game("14", period=2, clock_s=600.0, home_wp=0.5)]
    return docket, gs


def levels(p):
    docket, gs = games()
    return {g.event_id: score(g, docket[g.event_id], LISTED, {}, p).tier for g in gs}


def test_default_numbering_is_today_and_words_are_today():
    p = Params()
    assert levels(p) == {"11": 0, "12": 1, "13": 1, "14": 2}          # the upset game is a ranked game by the AP test
    assert (TIER_LISTED, TIER_RANKED, TIER_REST) == (0, 1, 2) and p.rest_tier == 2
    assert [p.tier_word(i) for i in range(3)] == ["listed team", "ranked", "other"]
    assert with_order("listed_teams,ranked_teams,listed_conferences") == p      # same thing spelt out


def test_ranked_first_then_listed():
    p = with_order("ranked_teams,listed_teams")
    assert levels(p) == {"11": 1, "12": 0, "13": 0, "14": 2}
    assert p.tier_word(0) == "ranked" and p.tier_word(1) == "listed team" and p.tier_word(2) == "other"


def test_upsets_written_becomes_a_level_and_shifts_the_numbers():
    p = with_order("upsets,listed_teams,ranked_teams")
    assert p.rest_tier == 3
    assert levels(p) == {"13": 0, "11": 1, "12": 2, "14": 3}
    assert [p.tier_word(i) for i in range(4)] == ["upset", "listed team", "ranked", "other"]


def test_upsets_after_ranked_never_splits_an_ncaaf_game_off_the_ranked_level():
    p = with_order("listed_teams,ranked_teams,upsets")
    assert p.rest_tier == 3 and levels(p) == {"11": 0, "12": 1, "13": 1, "14": 3}


def test_upsets_not_written_leaves_numbers_alone():
    assert with_order("ranked_teams,listed_teams").rest_tier == 2
    assert with_order("listed_teams").levels == ("listed_teams", "ranked_teams")


def test_listed_conferences_takes_no_level_while_no_conference_is_listed():
    assert with_order("listed_conferences,listed_teams,ranked_teams").levels == ("listed_teams", "ranked_teams")
    assert levels(with_order("listed_conferences,listed_teams,ranked_teams")) == {"11": 0, "12": 1, "13": 1, "14": 2}


def test_each_order_ranks_the_four_games_as_it_says():
    docket, gs = games()
    for raw, want in (("listed_teams,ranked_teams", ["11", "13", "12", "14"]),
                      ("ranked_teams,listed_teams", None),
                      ("upsets,listed_teams,ranked_teams", ["13", "11", "12", "14"]),
                      ("listed_teams,upsets,ranked_teams", ["11", "13", "12", "14"])):
        got = [s.event_id for s in rank_candidates(gs, docket, LISTED, {}, with_order(raw))]
        if want is not None:
            assert got == want, raw
        else:
            assert got[-1] == "14" and got[2] == "11"        # ranked games (R, U) first, then the listed one


def test_use_ranks_off_ranked_and_upsets_never_qualify():
    p = replace(with_order("upsets,ranked_teams,listed_teams"), use_ranks=False)
    assert levels(p) == {"13": 3, "11": 2, "12": 3, "14": 3}            # numbering still counts the active words
    assert levels(replace(Params(), use_ranks=False)) == {"11": 0, "12": 2, "13": 2, "14": 2}


def test_team_weighting_off_every_game_is_other_and_the_number_is_as_before():
    off = replace(Params(), team_weighting=False)
    assert off.rest_tier == 2 and set(levels(off).values()) == {2} and off.tier_word(2) == "other"
    none = replace(Params(), preference_order=(), team_weighting=False)
    assert none.rest_tier == 2 and set(levels(none).values()) == {2}


def test_none_equals_team_weighting_0_on_the_ranking_and_the_shield():
    docket, gs = games()
    gs.append(make_game("15", period=4, clock_s=30.0, home_wp=0.5))
    docket["15"] = make_channel("15", home_team="Sun Belt A", away_team="Sun Belt B")
    off = replace(Params(), team_weighting=False)
    none = replace(Params(), preference_order=parse_preference_order("none"), team_weighting=False)
    a = rank_candidates(gs, docket, LISTED, {}, off)
    b = rank_candidates(gs, docket, LISTED, {}, none)
    assert [(s.event_id, s.tier, s.leverage, s.shielded, s.upset) for s in a] == \
           [(s.event_id, s.tier, s.leverage, s.shielded, s.upset) for s in b]
    assert a[0].event_id == "15" and a[0].shielded and all(s.tier == 2 for s in a)


# -- the shield does not move with the order -------------------------------------------------------------------------
def late(eid="X", **kw):
    kw.setdefault("period", 4)
    kw.setdefault("clock_s", 120.0)
    kw.setdefault("home_wp", 0.5)
    return make_game(eid, **kw)


@pytest.mark.parametrize("raw", ["listed_teams,ranked_teams", "ranked_teams,listed_teams",
                                 "upsets,listed_teams,ranked_teams", "upsets,ranked_teams,listed_teams",
                                 "listed_conferences,ranked_teams,listed_teams"])
def test_shield_eligibility_is_the_same_under_every_order(raw):
    p = with_order(raw)
    plain = make_channel("1", home_team="A", away_team="B")
    listed = make_channel("1", home_team="A", away_team="Pittsburgh Panthers")
    assert not score(late(), plain, LISTED, {}, p).shielded                       # unlisted, unranked
    assert score(late(), listed, LISTED, {}, p).shielded                          # listed
    assert score(late(home_rank=9), plain, LISTED, {}, p).shielded                # ranked
    assert not score(late(home_score=40, away_score=10, home_wp=0.999), listed, LISTED, {}, p).shielded   # decided


def test_an_upset_alone_does_not_shield_in_hockey_where_it_is_not_a_ranked_game():
    nhl = NHL.params
    p = replace(nhl, preference_order=parse_preference_order("upsets,listed_teams,ranked_teams"))
    ch = make_channel("1", home_team="A", away_team="B")
    g = make_game("1", period=3, clock_s=300.0, home_score=2, away_score=3, home_rank=3, home_wp=0.4)
    s = score(g, ch, [], {}, p)
    assert s.upset and s.tier == 0 and not s.shielded            # level 0 by the upsets word, but never shielded
    default = score(g, ch, [], {}, nhl)
    assert default.upset and default.tier == 2 and not default.shielded


def test_hockey_ranked_needs_both_sides_and_upsets_level_numbers():
    p = replace(NHL.params, preference_order=parse_preference_order("listed_teams,ranked_teams,upsets"))
    ch = make_channel("1", home_team="A", away_team="B")
    g = make_game("1", period=3, clock_s=300.0, home_score=2, away_score=3, home_rank=3, home_wp=0.4)
    assert p.rest_tier == 3 and tier(g, ch, [], {}, p) == 2        # upset-only game: the third level
    both = make_game("1", period=2, clock_s=300.0, home_rank=3, away_rank=5, home_wp=0.5)
    assert tier(both, ch, [], {}, p) == 1
    assert p.tier_word(2) == "upset"


def test_the_shield_still_outranks_the_level_and_an_unshielded_upset_does_not_outrank_a_shielded_game():
    p = with_order("upsets,listed_teams,ranked_teams")
    docket = {"13": make_channel("13", home_team="Utah", away_team="Rivals"),
              "15": make_channel("15", home_team="Syracuse Orange", away_team="Pittsburgh Panthers")}
    upset_game = make_game("13", period=3, clock_s=600.0, home_score=7, away_score=10, home_rank=3, home_wp=0.4)
    shielded = make_game("15", period=4, clock_s=120.0, home_wp=0.5)
    out = rank_candidates([upset_game, shielded], docket, LISTED, {}, p)
    assert [s.event_id for s in out] == ["15", "13"] and out[0].shielded and (out[0].tier, out[1].tier) == (1, 0)


# -- the cut-in ---------------------------------------------------------------------------------------------------------
UP = with_order("upsets,listed_teams,ranked_teams")


def scored(eid, p=UP, listed=(), **kw):
    team = kw.pop("home_team", "Home")
    away = kw.pop("away_team", "Away")
    return score(make_game(eid, **kw), make_channel(eid, home_team=team, away_team=away), list(listed), {}, p)


def upset_game(eid="9", p=UP):
    s = scored(eid, p, period=3, clock_s=600.0, home_score=7, away_score=10, home_rank=3, home_wp=0.4)
    assert s.upset
    return s


def test_cut_in_fires_without_waiting_for_the_dwell(t0):
    d = Decider(UP)
    cur = scored("1", home_wp=0.5, period=2, clock_s=600.0)
    d.step(t0, [cur])
    up = upset_game()
    assert up.tier < cur.tier
    dec = d.step(t0 + timedelta(seconds=30), [up, cur])
    assert dec.switched and dec.reason == "upset" and dec.pick.event_id == "9" and not dec.hopped
    assert d.current == "9" and d.since == t0 + timedelta(seconds=30)


def test_after_the_cut_in_the_normal_rules_apply_to_the_new_game(t0):
    d = Decider(UP)
    cur = scored("1", home_wp=0.5, period=2, clock_s=600.0)
    d.step(t0, [cur])
    up = upset_game()
    d.step(t0 + timedelta(seconds=30), [up, cur])
    # a better game appears a minute later: the dwell holds it
    better = scored("3", p=UP, period=3, clock_s=600.0, home_score=7, away_score=10, home_rank=3, home_wp=0.5)
    assert better.upset and better.leverage > up.leverage
    dec = d.step(t0 + timedelta(seconds=90), [better, up, cur])
    assert dec.reason in ("dwell", "hysteresis") and dec.pick.event_id == "9"
    dec = d.step(t0 + timedelta(seconds=30 + 700), [better, up, cur])
    assert dec.pick.event_id in ("3", "9") and dec.reason != "upset"      # the cut-in needs a better level, not a better leverage


def test_cut_in_absent_without_the_word(t0):
    p = with_order("ranked_teams,listed_teams")
    assert not p.upsets_active
    d = Decider(p)
    cur = scored("1", p, home_wp=0.5, period=2, clock_s=600.0, home_team="Utah", away_team="Pittsburgh Panthers",
                 listed=LISTED)
    d.step(t0, [cur])
    up = upset_game(p=p)
    dec = d.step(t0 + timedelta(seconds=30), [up, cur])
    assert dec.reason == "dwell" and dec.pick.event_id == "1"


def test_cut_in_respects_lock_in(t0):
    d = Decider(UP)
    cur = scored("1", home_wp=0.5, period=4, clock_s=100.0)        # tied, 100 s left: locked in
    d.step(t0, [cur])
    up = upset_game()
    dec = d.step(t0 + timedelta(seconds=30), [up, cur])
    assert dec.reason == "lock_in" and dec.pick.event_id == "1"


def test_cut_in_needs_the_upset_to_be_the_top_pick_and_a_better_level(t0):
    d = Decider(UP)
    cur = scored("1", home_wp=0.5, period=2, clock_s=600.0, home_team="Utah", away_team="Pittsburgh Panthers",
                 listed=["Pittsburgh Panthers"])
    d.step(t0, [cur])
    up = upset_game()
    # the upset is not first in the ranking (a shielded game is): no cut-in
    shielded = scored("5", home_wp=0.5, period=4, clock_s=300.0, away_team="Pittsburgh Panthers",
                      listed=["Pittsburgh Panthers"])
    assert shielded.shielded
    dec = d.step(t0 + timedelta(seconds=30), [shielded, up, cur])
    assert dec.reason != "upset"
    # a same-level upset (both on screen and challenger are upsets): no cut-in either
    d2 = Decider(UP)
    cur2 = upset_game("7")
    d2.step(t0, [cur2])
    chal = scored("8", period=3, clock_s=600.0, home_score=7, away_score=10, home_rank=3, home_wp=0.5)
    assert chal.upset and chal.tier == cur2.tier and chal.leverage > cur2.leverage
    dec = d2.step(t0 + timedelta(seconds=30), [chal, cur2])
    assert dec.reason in ("dwell", "hysteresis") and dec.pick.event_id == "7"


def test_cut_in_not_for_a_worse_level_upset(t0):
    p = with_order("listed_teams,upsets,ranked_teams")
    d = Decider(p)
    cur = scored("1", p, home_wp=0.5, period=2, clock_s=600.0, away_team="Pittsburgh Panthers", listed=LISTED)
    assert cur.tier == 0
    d.step(t0, [cur])
    up = upset_game(p=p)
    assert up.tier == 1
    dec = d.step(t0 + timedelta(seconds=30), [cur, up])          # the listed game is the top pick: still best
    assert dec.reason == "still_best"
    # even if the upset were first in the list, its level is worse
    dec = d.step(t0 + timedelta(seconds=60), [up, cur])
    assert dec.reason != "upset" and dec.pick.event_id == "1"


def test_cut_in_does_not_pre_empt_the_hop_block(t0):
    d = Decider(UP)
    cur = scored("1", home_wp=0.5, period=2, clock_s=600.0)
    other = scored("2", home_wp=0.5, period=2, clock_s=600.0)
    d.step(t0, [cur, other])
    up = upset_game()
    ps = {"1": PlayState(False, True), "2": PlayState(True, False), "9": PlayState(False, False)}
    dec = d.step(t0 + timedelta(seconds=200), [up, cur, other], ps)
    assert dec.reason == "hop" and dec.pick.event_id == "2"        # the ad-break hop runs first, as it always did
    assert d.hopped_from == "1"
    dec = d.step(t0 + timedelta(seconds=210), [up, cur, other], ps)  # on a hop destination: the hop block returns
    assert dec.reason == "hop_stay"


# -- the log -----------------------------------------------------------------------------------------------------------
class Espn:
    def __init__(self, gs):
        self.gs = gs

    def scoreboard(self, dates):
        return list(self.gs)

    def rankings(self):
        return {}


class Teamarr:
    def __init__(self, rows):
        self.rows = rows

    def managed(self):
        return self.rows


def run_cycle(tmp_path, t0, params, gs, rows):
    listed = tmp_path / "l.txt"
    listed.write_text("Pittsburgh Panthers\n")
    path = tmp_path / "log.jsonl"
    r = Runner(espn=Espn(gs), teamarr=Teamarr(rows), dispatcharr=None, discord_http=None, webhook="",
               log=JsonlLog(path), params=params, listed_path=listed, channel_id=None, dry_run=True, cycle_s=60,
               delay_s=0, docket_refresh_s=600, rankings_refresh_s=21600, tz=ZoneInfo("America/New_York"))
    r.cycle(t0)
    return r, [json.loads(x) for x in path.read_text().splitlines()]


def row(eid, home, away):
    return {"event_id": eid, "league": "college-football", "dispatcharr_channel_id": 1000 + int(eid), "tvg_id": f"t{eid}",
            "home_team": home, "away_team": away, "channel_name": "x"}


def test_cycle_line_numbers_and_words_follow_the_order(tmp_path, t0):
    gs = [make_game("1", period=3, clock_s=600.0, home_score=7, away_score=10, home_rank=3, home_wp=0.4)]
    _, lines = run_cycle(tmp_path, t0, UP, gs, [row("1", "Utah", "Rivals")])
    cyc = [x for x in lines if x["event"] == "cycle"][0]
    assert cyc["pick"]["tier"] == 0 and cyc["pick"]["tier_word"] == "upset"


def test_default_cycle_line_keeps_today_values(tmp_path, t0):
    gs = [make_game("1", home_wp=0.5)]
    _, lines = run_cycle(tmp_path, t0, Params(), gs, [row("1", "Home", "Pittsburgh Panthers")])
    cyc = [x for x in lines if x["event"] == "cycle"][0]
    assert cyc["pick"]["tier"] == 0 and cyc["pick"]["tier_word"] == "listed team" and cyc["team_weighting"] is True


def test_start_line_carries_the_order(tmp_path):
    path = tmp_path / "s.jsonl"
    log = JsonlLog(path)
    for order_raw, want in (("upsets,listed_teams", "upsets,listed_teams,ranked_teams,listed_conferences"),
                            ("none", "none"), (None, "listed_teams,ranked_teams,listed_conferences")):
        p = configure_params(NCAAF, {"PREFERENCE_ORDER": order_raw} if order_raw else {}, log)
        r = Runner(espn=None, teamarr=None, dispatcharr=None, discord_http=None, webhook="", log=log, params=p,
                   listed_path=tmp_path / "x", channel_id=None, dry_run=True, cycle_s=60, delay_s=0,
                   docket_refresh_s=600, rankings_refresh_s=21600, tz=ZoneInfo("America/New_York"))
        r.stop.set()                         # run() writes `start`, finds the stop flag set, and writes `stop`
        r.run()
        start = [json.loads(x) for x in path.read_text().splitlines() if '"start"' in x][-1]
        assert start["preference_order"] == want
        assert list(start["params"]["preference_order"]) == ([] if want == "none" else want.split(","))
