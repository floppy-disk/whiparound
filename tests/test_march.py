"""Stage 3, March: conference finals, the NCAA Tournament and seed upsets (ncaam and ncaaw only). Parsed from the real
samples; no live March game has been seen, so every rule here is a design choice, not a measurement."""
import copy
import json
import random
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from conftest import make_channel, make_game
from sim import MemLog, Sim, configured, row
from whiparound.decider import Decider
from whiparound.espn import parse_scoreboard
from whiparound.leverage import Params, PlayState, late_close, rank_candidates, score, tier, upset
from whiparound.log import JsonlLog
from whiparound.preferences import DEFAULT_ORDER, MARCH_DEFAULT_ORDER, parse_preference_order
from whiparound.runner import configure_params
from whiparound.sport import NBA, NCAAF, NCAAM, NCAAW, NHL

FIX = Path(__file__).parent / "fixtures" / "basketball"


def load(name):
    return json.loads((FIX / name).read_text())


def parsed(name, sport=NCAAM):
    return parse_scoreboard(load(name), sport.rules)


def by_short(games):
    return {g.short_name: g for g in games}


# -- parsing, from the real samples ---------------------------------------------------------------------------------------
MEN_FINALS = {"UVA VS DUKE", "HOU VS ARIZ", "CONN @ SJU", "UVM @ UMBC", "NCCU VS HOW", "SDSU VS USU", "PV VS SOU",
              "TOL VS AKR", "KENN VS LT", "HAW VS UCI", "CBU VS UVU"}


def test_men_conference_finals_day_flags_the_finals_and_not_the_semifinals():
    games = parsed("ncaam_conf_finals_20260314.json")
    assert {g.short_name for g in games if g.conference_final} == MEN_FINALS
    assert len(games) == 17 and not any(g.ncaa_tournament for g in games)
    semis = [g for g in games if g.note and g.note.endswith("Semifinal")]
    assert len(semis) == 6 and not any(g.conference_final for g in semis)
    duke = by_short(games)["UVA VS DUKE"]                       # a conference final keeps its poll ranks, and has no seed
    assert (duke.home.rank, duke.away.rank) == (1, 10) and duke.home.seed is None


def test_a_semifinal_day_has_no_final():
    games = parsed("ncaam_conf_semis_20260313.json")
    assert len(games) == 8 and not any(g.conference_final or g.ncaa_tournament for g in games)
    assert {g.note.rsplit(" - ", 1)[1] for g in games} == {"Semifinal", "Quarterfinal"}


def test_women_conference_finals_day():
    games = parsed("ncaaw_conf_finals_20260308.json", NCAAW)
    assert {g.short_name for g in games if g.conference_final} == {
        "IOWA VS UCLA", "TEX VS SC", "WVU VS TCU", "LOU VS DUKE", "SAM VS UTC", "GMU VS URI", "SDST VS NDSU", "RAD VS HPU"}
    other = [g for g in games if not g.conference_final]
    assert len(other) == 6 and all(g.note.rsplit(" - ", 1)[1] in ("Semifinal", "2nd Round") for g in other)


@pytest.mark.parametrize("name,sport,n_ncaa", [("ncaam_ncaa_first_round_20260320.json", NCAAM, 8),
                                                ("ncaaw_ncaa_first_round_20260321.json", NCAAW, 6)])
def test_the_ncaa_first_round_days(name, sport, n_ncaa):
    games = parsed(name, sport)
    tour = [g for g in games if g.ncaa_tournament]
    assert len(tour) == n_ncaa and not any(g.conference_final for g in games)
    for g in tour:
        assert g.home.rank == 99 == g.away.rank              # the number on the scoreboard is a seed, not a poll rank
        assert 1 <= g.home.seed <= 16 and 1 <= g.away.seed <= 16
        assert {g.home.seed, g.away.seed} in ({1, 16}, {2, 15}, {3, 14}, {4, 13})
    nit = [g for g in games if not g.ncaa_tournament]        # the Women's NIT games of the same day: not the tournament
    assert len(nit) == len(games) - n_ncaa
    assert all(g.home.seed is None and g.away.seed is None for g in nit)
    if sport is NCAAW:
        assert len(nit) == 2 and all("NIT" in g.note for g in nit)
    sc = by_short(games)["SOU @ SC"] if sport is NCAAW else by_short(games)["LIU VS ARIZ"]
    assert {sc.home.seed, sc.away.seed} == {1, 16}


def test_the_seed_is_the_number_the_poll_rank_would_have_been():
    raw = load("ncaam_ncaa_first_round_20260320.json")
    first = raw["events"][0]["competitions"][0]["competitors"]
    seeds = {c["homeAway"]: c["curatedRank"]["current"] for c in first}
    g = parsed("ncaam_ncaa_first_round_20260320.json")[0]
    assert (g.home.seed, g.away.seed) == (seeds["home"], seeds["away"])


def test_the_tournament_id_is_a_profile_value():
    games = parse_scoreboard(load("ncaaw_ncaa_first_round_20260321.json"), replace(NCAAW.rules, tournament_id="37"))
    assert [g.ncaa_tournament for g in games][:2] == [True, True] and sum(g.ncaa_tournament for g in games) == 2


@pytest.mark.parametrize("sport", [NCAAF, NHL, NBA])
def test_other_profiles_parse_none_of_it(sport):
    for name in ("ncaam_ncaa_first_round_20260320.json", "ncaam_conf_finals_20260314.json"):
        for g in parse_scoreboard(load(name), sport.rules):
            assert not g.conference_final and not g.ncaa_tournament and g.home.seed is None and g.away.seed is None
    g = parse_scoreboard(load("ncaam_ncaa_first_round_20260320.json"), sport.rules)[0]
    assert g.home.rank in (1, 16) or g.away.rank in (1, 16)         # still read as a rank there, as before


def test_a_conference_final_needs_every_one_of_its_conditions():
    raw = load("ncaam_conf_finals_20260314.json")

    def only(short, **change):
        data = copy.deepcopy(raw)
        ev = next(e for e in data["events"] if e["shortName"] == short)
        comp = ev["competitions"][0]
        if "note" in change:
            comp["notes"] = [{"headline": change["note"]}]
        if "slug" in change:
            ev["season"]["slug"] = change["slug"]
        if "abbr" in change:
            comp["type"]["abbreviation"] = change["abbr"]
        if "away_conf" in change:
            comp["competitors"][1]["team"]["conferenceId"] = change["away_conf"]
        if "both_conf" in change:
            for c in comp["competitors"]:
                c["team"]["conferenceId"] = change["both_conf"]
        return next(g for g in parse_scoreboard(data, NCAAM.rules) if g.short_name == short)

    assert only("UVA VS DUKE").conference_final
    assert not only("UVA VS DUKE", note="T. Rowe Price ACC Tournament - Semifinal").conference_final
    assert not only("UVA VS DUKE", note="Wildcat Classic - Final", away_conf="7").conference_final    # a December event
    assert not only("UVA VS DUKE", away_conf="7").conference_final                                       # not one conference
    assert not only("UVA VS DUKE", both_conf="").conference_final                                       # no conference id
    assert not only("UVA VS DUKE", note="Wildcat Classic").conference_final                              # no round
    assert not only("UVA VS DUKE", note="ACC Tournament - Final Four").conference_final
    assert not only("UVA VS DUKE", slug="post-season").conference_final
    assert not only("UVA VS DUKE", abbr="STD").conference_final


def test_the_december_event_in_the_live_sample_is_not_a_final():
    for name, sport in (("ncaam_today_live.json", NCAAM), ("ncaaw_today_live.json", NCAAW)):
        assert not any(g.conference_final or g.ncaa_tournament for g in parsed(name, sport))
    assert any(g.note == "Wildcat Classic" for g in parsed("ncaam_today_live.json"))


# -- levels, numbering, words ------------------------------------------------------------------------------------------------
def test_the_college_default_order_and_the_unchanged_ones():
    assert MARCH_DEFAULT_ORDER == ("listed_teams", "ncaa_tournament", "conference_finals", "ranked_teams", "listed_conferences")
    assert NCAAM.default_order == NCAAW.default_order == MARCH_DEFAULT_ORDER
    assert NCAAF.default_order == NHL.default_order == NBA.default_order == DEFAULT_ORDER
    assert DEFAULT_ORDER == ("listed_teams", "ranked_teams", "listed_conferences")
    for sport in (NCAAM, NCAAW):
        p = configure_params(sport, {}, MemLog())
        assert p.preference_order == MARCH_DEFAULT_ORDER and sport.params.march
        assert p.levels == ("listed_teams", "tournament_upset", "ncaa_tournament", "conference_finals", "ranked_teams")
        assert [p.tier_word(i) for i in range(6)] == ["listed team", "tournament upset", "NCAA tournament", "conference final",
                                                       "ranked", "other"]
        h = configure_params(sport, {"TOURNAMENT_UPSETS": "head_start"}, MemLog())
        assert h.levels == ("listed_teams", "ncaa_tournament", "conference_finals", "ranked_teams")
    for sport, levels in ((NCAAF, ("listed_teams", "ranked_teams")), (NHL, ("listed_teams", "ranked_teams")),
                          (NBA, ("listed_teams", "ranked_teams"))):
        p = configure_params(sport, {}, MemLog())
        assert p.levels == levels and not p.march and p.rest_tier == 2


def test_listed_conferences_keep_their_place_after_the_march_levels():
    p = configure_params(NCAAM, {"LISTED_CONFERENCES": "major;midmajor"}, MemLog())
    assert p.levels[-2:] == ("listed_conferences:1", "listed_conferences:2") and p.levels[-3] == "ranked_teams"


def test_order_words_for_the_college_profiles():
    sport = NCAAM
    prefs = lambda raw: configure_params(sport, {"PREFERENCE_ORDER": raw}, MemLog()).preference_order  # noqa: E731
    assert prefs("conference_finals") == ("conference_finals", "listed_teams", "ncaa_tournament", "ranked_teams",
                                          "listed_conferences")
    assert prefs("ranked_teams,ncaa_tournament") == ("ranked_teams", "ncaa_tournament", "listed_teams", "conference_finals",
                                                     "listed_conferences")
    assert "upsets" not in prefs("listed_teams")
    with pytest.raises(ValueError, match="ncaa_tournament"):
        configure_params(sport, {"PREFERENCE_ORDER": "bogus"}, MemLog())          # the message names the March words here
    with pytest.raises(ValueError, match="repeated"):
        configure_params(sport, {"PREFERENCE_ORDER": "ncaa_tournament,ncaa_tournament"}, MemLog())
    assert configure_params(sport, {"PREFERENCE_ORDER": "none"}, MemLog()).levels == ("listed_teams", "ranked_teams")
    for bad in ("none,ncaa_tournament", "conference_finals,none"):
        with pytest.raises(ValueError, match="none"):
            configure_params(sport, {"PREFERENCE_ORDER": bad}, MemLog())


@pytest.mark.parametrize("sport", [NCAAF, NHL, NBA])
def test_the_two_words_are_accepted_but_ignored_elsewhere_with_one_log_line(sport, tmp_path):
    path = tmp_path / "l.jsonl"
    p = configure_params(sport, {"PREFERENCE_ORDER": "ncaa_tournament,ranked_teams,conference_finals"}, JsonlLog(path))
    plain = configure_params(sport, {"PREFERENCE_ORDER": "ranked_teams"}, MemLog())
    assert p.preference_order == plain.preference_order == ("ranked_teams", "listed_teams", "listed_conferences")
    assert p.levels == plain.levels
    lines = [json.loads(l) for l in path.read_text().splitlines()]
    assert [l["event"] for l in lines] == ["preference_words_ignored"]
    assert lines[0]["words"] == ["ncaa_tournament", "conference_finals"]
    quiet = tmp_path / "q.jsonl"
    configure_params(sport, {"PREFERENCE_ORDER": "ranked_teams"}, JsonlLog(quiet))
    assert not quiet.exists() or quiet.read_text() == ""
    assert parse_preference_order("ranked_teams") == ("ranked_teams", "listed_teams", "listed_conferences")


@pytest.mark.parametrize("raw,ok", [(None, "cut_in"), ("", "cut_in"), (" Head_Start ", "head_start"), ("CUT_IN", "cut_in")])
def test_tournament_upsets_values(raw, ok):
    env = {} if raw is None else {"TOURNAMENT_UPSETS": raw}
    assert [configure_params(s, env, MemLog()).tournament_upsets for s in (NCAAM, NCAAW)] == [ok, ok]


def test_a_bad_tournament_upsets_value_stops_start_up_only_for_the_college_profiles(tmp_path):
    for sport in (NCAAM, NCAAW):
        path = tmp_path / f"{sport.key}.jsonl"
        with pytest.raises(ValueError, match="cut_in, head_start"):
            configure_params(sport, {"TOURNAMENT_UPSETS": "always", "TEAM_WEIGHTING": "1"}, JsonlLog(path))
        assert not path.exists() or path.read_text() == ""             # raised before anything was logged
    for sport in (NCAAF, NHL, NBA):
        assert configure_params(sport, {"TOURNAMENT_UPSETS": "always"}, MemLog()).tournament_upsets == "cut_in"


# -- helpers for built games ----------------------------------------------------------------------------------------------------
def bgame(eid="1", sport=NCAAM, *, hs=None, as_=None, final=False, hconf="", aconf="", **kw):
    """A live college basketball game. `hs`/`as_`: NCAA Tournament seeds (the game is then a tournament game)."""
    kw = {"period": 1, "clock_s": 600.0, "home_wp": 0.5, "home_score": 40, "away_score": 40, **kw}
    g = replace(make_game(eid, **kw), rules=sport.rules, conference_final=final)
    home = replace(g.home, conference_id=hconf, seed=hs, rank=99 if hs else g.home.rank)
    away = replace(g.away, conference_id=aconf, seed=as_, rank=99 if as_ else g.away.rank)
    return replace(g, home=home, away=away, ncaa_tournament=hs is not None)


def lvl_word(g, p, ranks=None, listed=(), home_team="Home"):
    ch = make_channel(g.event_id, home_team=home_team)
    return p.tier_word(tier(g, ch, list(listed), ranks or {}, p))


P = NCAAM.params


# -- the levels in play ---------------------------------------------------------------------------------------------------------------
def test_an_undecided_final_beats_a_ranked_semifinal_and_a_listed_game_beats_both():
    final = bgame("1", final=True, hconf="2", aconf="2")
    semi = bgame("2", home_rank=3, away_rank=20)
    listed = bgame("3")
    games = [semi, final, listed]
    docket = {"1": make_channel("1"), "2": make_channel("2"), "3": make_channel("3", home_team="Duke")}
    ranked = rank_candidates(games, docket, ["Duke"], {}, P)
    assert [s.event_id for s in ranked] == ["3", "1", "2"]
    assert [P.tier_word(s.tier) for s in ranked] == ["listed team", "conference final", "ranked"]


def test_a_decided_final_drops_to_other_and_earlier_rounds_get_no_rule():
    final = bgame("1", final=True, hconf="2", aconf="2")
    lopsided = replace(final, home=replace(final.home, score=80), away=replace(final.away, score=40))
    assert lvl_word(final, P) == "conference final" and lvl_word(lopsided, P) == "other"
    semi = bgame("2", hconf="2", aconf="2")                         # not flagged: a semifinal is an ordinary game
    assert lvl_word(semi, P) == "other"


def test_every_undecided_ncaa_tournament_game_is_one_level_whatever_the_ranks_and_conferences():
    q = replace(P, conferences=("2", "8"), conference_groups=(("2", "8"),))
    a = bgame("1", hs=1, as_=16, hconf="2", aconf="19")
    b = bgame("2", hs=8, as_=9)
    ranks = {"h": 1, "a": 2}
    assert lvl_word(a, q, ranks) == lvl_word(b, q, ranks) == "NCAA tournament"
    pa = score(a, make_channel("1"), [], ranks, q)
    pb = score(b, make_channel("2"), [], {}, q)
    assert pa.tier == pb.tier and pa.leverage == pb.leverage and pa.inputs["listed_conference_teams"] == 0
    assert pa.inputs["home_rank"] == 99 == pa.inputs["away_rank"] and (pa.inputs["home_seed"], pa.inputs["away_seed"]) == (1, 16)
    assert "home_seed" not in score(bgame("3"), make_channel("3"), [], {}, q).inputs
    # the same game in the regular season: the conference bonus and ranks do apply
    reg = bgame("4", hconf="2", aconf="2", home_rank=1, away_rank=2)
    assert score(reg, make_channel("4"), [], {}, q).leverage > pa.leverage
    # a decided one is "other"
    big = replace(a, home=replace(a.home, score=90))
    assert lvl_word(big, q) == "other"


def test_a_listed_team_game_in_the_tournament_stays_a_listed_game():
    g = bgame("1", hs=3, as_=14)
    assert lvl_word(g, P, listed=["Duke"], home_team="Duke") == "listed team"


def test_the_nit_falls_to_the_levels_below():
    games = parsed("ncaaw_ncaa_first_round_20260321.json", NCAAW)
    p = configure_params(NCAAW, {"LISTED_CONFERENCES": "major"}, MemLog())
    nit = next(g for g in games if g.note.startswith("Women's NIT"))
    live = replace(nit, state="in", status_type_id="2", period=1, clock_s=600.0, home_wp=0.5)
    live = replace(live, home=replace(live.home, conference_id="16", rank=99), away=replace(live.away, conference_id="26", rank=99))
    assert lvl_word(live, p) == "other"
    major_nit = replace(live, home=replace(live.home, conference_id="2"))
    assert lvl_word(major_nit, p) == "listed conference"
    ranked_nit = replace(live, home=replace(live.home, rank=12))
    assert lvl_word(ranked_nit, p) == "ranked"


def test_only_listed_never_drops_a_tournament_game_and_a_tournament_game_is_not_a_holder():
    q = replace(P, conferences=("2",), conference_groups=(("2",),), conference_preference="only_listed")
    tour = bgame("1", hs=5, as_=12, hconf="2")
    plain = bgame("2")
    holder = bgame("3", hconf="2", aconf="9")
    docket = {g.event_id: make_channel(g.event_id) for g in (tour, plain, holder)}
    assert {s.event_id for s in rank_candidates([tour, plain], docket, [], {}, q)} == {"1", "2"}   # no holder: all stay
    assert {s.event_id for s in rank_candidates([tour, plain, holder], docket, [], {}, q)} == {"1", "3"}


def test_conference_finals_and_the_tournament_are_shield_eligible_and_the_nit_is_not():
    close = dict(period=2, clock_s=120.0, home_score=60, away_score=60, home_wp=0.5)
    final = bgame("1", final=True, hconf="2", aconf="2", **close)
    tour = bgame("2", hs=4, as_=13, **close)
    other = bgame("3", **close)
    assert score(final, make_channel("1"), [], {}, P).shielded and score(tour, make_channel("2"), [], {}, P).shielded
    assert not score(other, make_channel("3"), [], {}, P).shielded
    late = lambda g: score(g, make_channel(g.event_id), [], {}, P).shielded  # noqa: E731
    assert not late(replace(final, clock_s=400.0))                     # the last 300 s only
    assert not late(replace(final, home=replace(final.home, score=70)))  # decided/not close
    ranked = score(final, make_channel("1"), [], {}, P)
    assert ranked.tier == P.levels.index("conference_finals")


# -- seed upsets --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("hs,as_,home_score,away_score,want", [
    (5, 12, 40, 44, True),        # 12 v 5: the 12 leads
    (5, 12, 44, 40, False),       # the favourite leads
    (5, 12, 42, 42, False),       # tied is not "strictly leading"
    (8, 9, 40, 44, False),        # 9 v 8: a gap of one
    (6, 11, 40, 44, True),        # 11 v 6: the gap's edge (5)
    (7, 11, 40, 44, False),       # a gap of 4
    (12, 5, 44, 40, True),        # the home side is the long shot
])
def test_seed_upset_men_second_half(hs, as_, home_score, away_score, want):
    g = bgame("1", hs=hs, as_=as_, period=2, home_score=home_score, away_score=away_score)
    assert upset(g, {}, P) is want
    assert score(g, make_channel("1"), [], {}, P).upset is want


def test_seed_upset_timing_and_unknown_seeds():
    base = dict(hs=5, as_=12, home_score=40, away_score=44)
    assert not upset(bgame("1", period=1, **base), {}, P)                        # first half
    assert not upset(bgame("1", period=2, status_type_id="23", **base), {}, P)  # halftime
    assert not upset(bgame("1", period=2, state="pre", **base), {}, P)
    assert not upset(bgame("1", period=2, home_score=20, away_score=60, hs=5, as_=12), {}, P)    # decided
    g = bgame("1", period=2, **base)
    assert not upset(replace(g, away=replace(g.away, seed=None)), {}, P)         # a seed unknown
    assert upset(replace(g, ncaa_tournament=True), {}, P)
    assert not upset(replace(g, ncaa_tournament=False), {}, P)                    # not a tournament game: no seed rule


def test_seed_upset_women_from_the_third_period():
    for period, want in ((2, False), (3, True), (4, True)):
        g = bgame("1", NCAAW, hs=5, as_=12, period=period, home_score=40, away_score=44)
        assert upset(g, {}, NCAAW.params) is want


def test_a_seed_upset_adds_the_bonus_and_does_not_need_ranks():
    on = bgame("1", hs=5, as_=12, period=2, home_score=40, away_score=44)
    off = replace(on, home=replace(on.home, score=44), away=replace(on.away, score=40))
    assert score(on, make_channel("1"), [], {}, P).leverage == round(score(off, make_channel("1"), [], {}, P).leverage + P.upset_bonus, 4)
    q = replace(P, use_ranks=False)
    assert score(on, make_channel("1"), [], {}, q).upset
    assert not score(on, make_channel("1"), [], {}, replace(P, team_weighting=False)).upset


def test_seed_upset_levels_by_mode():
    cut = P
    head = replace(P, tournament_upsets="head_start")
    g = bgame("1", hs=5, as_=12, period=2, home_score=40, away_score=44)
    calm = replace(g, home=replace(g.home, score=44), away=replace(g.away, score=40))
    assert lvl_word(g, cut) == "tournament upset" and lvl_word(calm, cut) == "NCAA tournament"
    assert lvl_word(g, head) == "NCAA tournament"


# -- the cut-in --------------------------------------------------------------------------------------------------------------------
def scored(g, p=P, listed=(), home_team="Home"):
    return score(g, make_channel(g.event_id, home_team=home_team), list(listed), {}, p)


def test_the_cut_in_through_the_decider(t0):
    d = Decider(P)
    cur = scored(bgame("1", period=1, clock_s=500.0))
    d.step(t0, [cur])
    upset_game = scored(bgame("2", hs=5, as_=12, period=2, home_score=40, away_score=44))
    assert upset_game.upset and upset_game.tier < cur.tier
    dec = d.step(t0 + timedelta(seconds=30), [upset_game, cur])                 # the dwell (600 s) is not waited
    assert dec.switched and dec.reason == "upset" and dec.pick.event_id == "2"
    # an ordinary tournament game does not cut in: it waits for the dwell
    d2 = Decider(P)
    d2.step(t0, [cur])
    calm = scored(bgame("3", hs=5, as_=12, period=2, home_score=44, away_score=40))
    dec = d2.step(t0 + timedelta(seconds=30), [calm, cur])
    assert not dec.switched and dec.reason == "dwell"
    dec = d2.step(t0 + timedelta(seconds=700), [calm, cur])
    assert dec.switched and dec.reason == "better_tier"


def test_the_cut_in_does_not_take_a_locked_in_game_a_listed_game_or_a_shielded_one(t0):
    up = scored(bgame("2", hs=5, as_=12, period=2, home_score=40, away_score=44, clock_s=900.0))
    # lock-in: the game on screen is in its last two minutes and close
    d = Decider(P)
    d.step(t0, [scored(bgame("1"))])
    locked = scored(bgame("1", period=2, clock_s=90.0, home_score=50, away_score=47))
    dec = d.step(t0 + timedelta(seconds=30), [up, locked])
    assert not dec.switched and dec.reason == "lock_in"
    # a listed team's game on screen is a better level than the upset, so it is the top pick and stays
    d = Decider(P)
    listed = scored(bgame("1"), listed=["Duke"], home_team="Duke")
    d.step(t0, [listed])
    dec = d.step(t0 + timedelta(seconds=30), [listed, up])
    assert not dec.switched and dec.reason == "still_best"
    # a shielded game outranks it
    d = Decider(P)
    shielded = scored(bgame("1", hs=3, as_=14, period=2, clock_s=200.0, home_score=50, away_score=50))
    assert shielded.shielded
    d.step(t0, [shielded])
    dec = d.step(t0 + timedelta(seconds=30), [shielded, up])
    assert not dec.switched and dec.reason == "still_best"


def test_head_start_has_no_cut_in(t0):
    q = replace(P, tournament_upsets="head_start")
    d = Decider(q)
    cur = scored(bgame("1", period=1, clock_s=500.0), q)
    d.step(t0, [cur])
    up = scored(bgame("2", hs=5, as_=12, period=2, home_score=40, away_score=44), q)
    assert up.upset
    dec = d.step(t0 + timedelta(seconds=30), [up, cur])
    assert not dec.switched and dec.reason == "dwell"


def _play(eid, at, **kw):
    kw = {"period": 1, "clock_s": 600.0, "home_wp": 0.5, "home_score": 40, "away_score": 40, **kw}
    return replace(make_game(eid, last_play_id=f"{eid}-{at}", last_play_type="JumpShot", **kw), rules=NCAAM.rules)


def _tourney(eid, at, hs, as_, **kw):
    g = _play(eid, at, **kw)
    return replace(g, ncaa_tournament=True, home=replace(g.home, seed=hs, rank=99), away=replace(g.away, seed=as_, rank=99))


@pytest.mark.parametrize("mode,want", [("cut_in", "upset"), ("head_start", "dwell")])
def test_the_cut_in_through_the_runner(tmp_path, monkeypatch, mode, want):
    posts = []
    monkeypatch.setattr("whiparound.runner.discord_post", lambda http, hook, text: posts.append(text))
    rows = [row("1", "Home", "Away", league="mens-college-basketball"), row("2", "H2", "A2", league="mens-college-basketball")]
    sim = Sim(tmp_path, configured(sport=NCAAM, TOURNAMENT_UPSETS=mode), rows=rows, listed=(), sport=NCAAM)
    sim.runner.webhook = "hook"
    sim.cycle(0, [_play("1", 0)])
    sim.cycle(20, [_play("1", 20), _tourney("2", 20, 5, 12, period=2, home_score=44, away_score=40)])
    assert sim.cycles()[-1]["reason"] == "dwell" and sim.cycles()[-1]["pick"]["tier_word"] in (
        "NCAA tournament", "listed team", "other")
    sim.cycle(40, [_play("1", 40), _tourney("2", 40, 5, 12, period=2, home_score=40, away_score=44)])
    last = sim.cycles()[-1]
    assert last["reason"] == want
    if want == "upset":
        assert last["pick"]["event_id"] == "2" and last["pick"]["tier_word"] == "tournament upset"
        assert last["pick"]["inputs"]["away_seed"] == 12 and last["pick"]["upset"] is True
    alert = [p for p in posts if p.startswith("⚠ Upset alert")]
    assert len(alert) == 1 and "(12) AWY 44 – (5) HOM 40, H2 10:00" in alert[0]       # the long shot first, seeds not ranks
    assert [r for r in sim.log.records if r["event"] == "upset_alert"][0]["home_rank"] == 99


# -- stage 3 off equals stage 3 on when no March game is present --------------------------------------------------------------------
def test_with_no_final_and_no_tournament_game_the_ranking_is_the_one_with_stage_3_off():
    rnd = random.Random(11)
    p_on = configure_params(NCAAM, {"LISTED_CONFERENCES": "major;midmajor"}, MemLog())
    p_off = replace(p_on, march=False)
    ranks = {str(i): i for i in range(1, 26)}
    for trial in range(30):
        games = []
        for i in range(12):
            g = make_game(str(i + 1), period=rnd.choice([1, 2, 3]), clock_s=float(rnd.randrange(0, 1200, 30)),
                          home_score=rnd.randrange(30, 80), away_score=rnd.randrange(30, 80),
                          home_wp=rnd.choice([None, 0.5, 0.9, 0.99]), home_id=str(rnd.randrange(1, 60)),
                          away_id=str(rnd.randrange(1, 60)), status_type_id=rnd.choice(["2", "2", "23"]))
            g = replace(g, rules=NCAAM.rules, home=replace(g.home, conference_id=rnd.choice(["2", "3", "8", "99", ""]),
                                                           rank=rnd.choice([99, 99, 4])),
                        away=replace(g.away, conference_id=rnd.choice(["2", "3", "7", "99", ""])))
            games.append(g)
        docket = {g.event_id: make_channel(g.event_id, home_team=rnd.choice(["Home", "Duke"])) for g in games}
        on = rank_candidates(games, docket, ["Duke"], ranks, p_on)
        off = rank_candidates(games, docket, ["Duke"], ranks, p_off)
        assert [(s.event_id, p_on.tier_word(s.tier), s.leverage, s.shielded, s.upset) for s in on] == \
               [(s.event_id, p_off.tier_word(s.tier), s.leverage, s.shielded, s.upset) for s in off]
        assert [s.inputs for s in on] == [s.inputs for s in off]
