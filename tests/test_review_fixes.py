"""Fixes after the review of the whole branch: tournament cut-in vs shield and flapping, conference-final detection,
malformed input, conference aliases, the standings guard, post-season games that are not the tournament."""
import copy
import json
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from conftest import make_channel, make_game
from sim import MemLog, Sim, configured, row
from whiparound.conferences import MENS_BASKETBALL, WOMENS_BASKETBALL, parse_conference_groups, parse_listed_conferences
from whiparound.decider import Decider
from whiparound.espn import parse_scoreboard
from whiparound.leverage import Params, score
from whiparound.runner import configure_params, needs_standings
from whiparound.sport import NBA, NCAAF, NCAAM, NCAAW, NHL

FIX = Path(__file__).parent / "fixtures" / "basketball"
P = NCAAM.params


def load(name):
    return json.loads((FIX / name).read_text())


def tgame(eid, hs, as_, home_score, away_score, **kw):
    kw = {"period": 2, "clock_s": 900.0, "home_wp": 0.5, **kw}
    g = replace(make_game(eid, home_score=home_score, away_score=away_score, **kw), rules=NCAAM.rules)
    return replace(g, ncaa_tournament=True, home=replace(g.home, seed=hs, rank=99), away=replace(g.away, seed=as_, rank=99))


def scored(g, p=P):
    return score(g, make_channel(g.event_id), [], {}, p)


# -- A: the tournament cut-in leaves a shielded game alone -------------------------------------------------------------------------
def test_the_tournament_cut_in_does_not_leave_a_shielded_game(t0):
    cur = scored(tgame("1", 8, 9, 60, 58, clock_s=180.0))                       # 8 v 9, 60-58, 3:00 left
    up = scored(tgame("2", 5, 12, 55, 58, clock_s=280.0))                       # a 12 leads a 5, 58-55, 4:40 left
    assert cur.shielded and up.shielded and up.upset and up.tier < cur.tier
    d = Decider(P)
    d.step(t0, [cur])
    dec = d.step(t0 + timedelta(seconds=30), [up, cur])
    assert not dec.switched and dec.reason != "upset" and dec.reason == "dwell"
    # the ordinary rules then decide: after the dwell it is a better level
    dec = d.step(t0 + timedelta(seconds=700), [up, cur])
    assert dec.switched and dec.reason == "better_tier"
    # an unshielded game on screen is still cut in on
    d = Decider(P)
    calm = scored(tgame("1", 8, 9, 60, 58, clock_s=900.0))
    assert not calm.shielded
    d.step(t0, [calm])
    assert d.step(t0 + timedelta(seconds=30), [up, calm]).reason == "upset"


def test_the_football_upset_cut_in_is_untouched_by_the_shield_rule(t0):
    p = replace(Params(), preference_order=("upsets", "listed_teams", "ranked_teams"))
    ranked_close = score(make_game("1", period=4, clock_s=200.0, home_score=21, away_score=20, home_wp=0.5),
                         make_channel("1"), [], {"h": 3, "a": 40}, p)
    upset_game = score(make_game("2", period=4, clock_s=200.0, home_score=10, away_score=13, home_wp=0.5, home_id="u",
                                 away_id="v"), make_channel("2"), [], {"u": 2}, p)
    assert ranked_close.shielded and upset_game.shielded and upset_game.upset and upset_game.tier < ranked_close.tier
    d = Decider(p)
    d.step(t0, [ranked_close])
    dec = d.step(t0 + timedelta(seconds=30), [upset_game, ranked_close])
    assert dec.switched and dec.reason == "upset"            # as before: this branch never looked at the shield


# -- B: the tournament cut-in does not flap -------------------------------------------------------------------------------------------
def test_a_second_tournament_cut_in_waits_for_the_minimum_stay(t0):
    a1, a2 = scored(tgame("1", 5, 12, 55, 58)), scored(tgame("2", 5, 12, 58, 55))
    b1, b2 = scored(tgame("1", 5, 12, 58, 55)), scored(tgame("2", 5, 12, 55, 58))
    assert a1.upset and not a2.upset and b2.upset and not b1.upset
    d = Decider(P)
    steady = scored(tgame("9", 1, 16, 50, 50))
    d.step(t0, [steady])
    assert d.step(t0 + timedelta(seconds=10), [a1, a2, steady]).reason == "upset" and d.current == "1"
    dec = d.step(t0 + timedelta(seconds=70), [b2, b1, steady])                  # the lead changed hands a minute later
    assert not dec.switched and dec.reason == "dwell"
    dec = d.step(t0 + timedelta(seconds=10 + 599), [b2, b1, steady])
    assert not dec.switched
    dec = d.step(t0 + timedelta(seconds=10 + 600), [b2, b1, steady])
    assert dec.switched and dec.reason == "upset"


def test_two_games_trading_a_lead_out_of_phase_give_a_few_switches_not_eleven(tmp_path):
    rows = [row("1", "H1", "A1", league="mens-college-basketball"), row("2", "H2", "A2", league="mens-college-basketball")]
    sim = Sim(tmp_path, configured(sport=NCAAM), rows=rows, listed=(), sport=NCAAM)

    def play(eid, at, hs, as_, home_score, away_score):
        g = tgame(eid, hs, as_, home_score, away_score, last_play_id=f"{eid}-{at}", last_play_type="JumpShot")
        return g

    for i in range(13):
        at = 60 * i
        lead1 = i % 2 == 0
        sim.cycle(at, [play("1", at, 5, 12, 55, 58) if lead1 else play("1", at, 5, 12, 58, 55),
                       play("2", at, 5, 12, 58, 55) if lead1 else play("2", at, 5, 12, 55, 58)])
    cuts = [(60 * i, c) for i, c in enumerate(sim.cycles()) if c["reason"] == "upset"]
    assert 1 <= len(cuts) <= 2, [t for t, _ in cuts]
    assert all(b - a >= 600 for (a, _), (b, _) in zip(cuts, cuts[1:]))
    switches = [c for c in sim.cycles() if c["switched"]]
    assert len(switches) <= 4


# -- C: conference-final detection --------------------------------------------------------------------------------------------------------
def final_event(note, date="2026-03-14T20:00Z", *, extra=None, conf=("2", "2"), slug="regular-season"):
    return {"id": "1", "name": "A at B", "shortName": "A VS B", "date": date, "season": {"slug": slug},
            "status": {"period": 1, "clock": 600.0, "type": {"id": "2", "state": "in"}},
            "competitions": [{"type": {"abbreviation": "TRNMNT"}, "tournamentId": "3",
                              "notes": [{"headline": h} for h in ([note] if isinstance(note, str) else note)],
                              "competitors": [{"homeAway": "home", "score": "1", "team": {"id": "1", "conferenceId": conf[0]}},
                                              {"homeAway": "away", "score": "0", "team": {"id": "2", "conferenceId": conf[1]}}],
                              **(extra or {})}]}


def parse_one(ev, sport=NCAAM):
    return parse_scoreboard({"events": [ev]}, sport.rules)[0]


@pytest.mark.parametrize("note,want", [
    ("ACC Tournament - Final", True), ("ACC Tournament - FINAL", True), ("acc tournament - final", True),
    ("MAC Tournament - Finals", True), ("Sun Belt Championship - Championship", True),
    ("Big East - Championship Game", True), ("Big East - championship game", True),
    ("ACC Tournament - Semifinal", False), ("ACC Tournament - Final Four", False), ("ACC Tournament", False),
    ("NIT - Championship Game Preview", False), ("Wildcat Classic", False),
])
def test_round_wording(note, want):
    assert parse_one(final_event(note)).conference_final is want


def test_every_headline_is_examined_and_the_note_stays_the_first():
    g = parse_one(final_event(["Men's Basketball", "ACC Tournament - Final"]))
    assert g.conference_final and g.note == "Men's Basketball"
    assert not parse_one(final_event(["Men's Basketball", "ACC Tournament - Semifinal"])).conference_final
    g = parse_one(final_event(["", "ACC Tournament - Final"]))
    assert g.conference_final and g.note == "ACC Tournament - Final"


@pytest.mark.parametrize("date,want", [("2026-02-28T20:00Z", True), ("2026-03-14T20:00Z", True), ("2026-03-31T20:00Z", True),
                                       ("2026-11-22T20:00Z", False), ("2026-12-20T20:00Z", False),
                                       ("2026-01-30T20:00Z", False), ("2026-04-02T20:00Z", False), ("", False)])
def test_a_conference_final_is_played_in_february_or_march(date, want):
    assert parse_one(final_event("Maui Invitational - Final", date)).conference_final is want


def test_the_real_samples_count_exactly_as_before():
    men = parse_scoreboard(load("ncaam_conf_finals_20260314.json"), NCAAM.rules)
    assert sum(g.conference_final for g in men) == 11 and len(men) == 17
    assert sum(g.conference_final for g in parse_scoreboard(load("ncaaw_conf_finals_20260308.json"), NCAAW.rules)) == 8
    assert not any(g.conference_final for g in parse_scoreboard(load("ncaam_conf_semis_20260313.json"), NCAAM.rules))


# -- D: odd input -------------------------------------------------------------------------------------------------------------------------
BAD = {
    "notes_string": lambda ev: ev["competitions"][0].__setitem__("notes", "ACC Tournament - Final"),
    "notes_number": lambda ev: ev["competitions"][0].__setitem__("notes", 7),
    "notes_dict": lambda ev: ev["competitions"][0].__setitem__("notes", {"headline": "ACC Tournament - Final"}),
    "notes_items": lambda ev: ev["competitions"][0].__setitem__("notes", [None, 3, "x", {"headline": 5}]),
    "season_list": lambda ev: ev.__setitem__("season", ["post-season"]),
    "season_string": lambda ev: ev.__setitem__("season", "regular-season"),
    "season_none": lambda ev: ev.__setitem__("season", None),
    "type_string": lambda ev: ev["competitions"][0].__setitem__("type", "TRNMNT"),
    "type_list": lambda ev: ev["competitions"][0].__setitem__("type", ["TRNMNT"]),
    "competitions_dict": lambda ev: ev.__setitem__("competitions", {"x": 1}),
    "date_number": lambda ev: ev.__setitem__("date", 20260314),
}


@pytest.mark.parametrize("name", list(BAD))
@pytest.mark.parametrize("sport", [NCAAM, NBA, NCAAF])
def test_odd_input_is_treated_as_absent_and_the_other_events_still_parse(name, sport):
    ev = final_event("ACC Tournament - Final")
    BAD[name](ev)
    good = final_event("ACC Tournament - Final")
    good["id"] = "2"
    games = parse_scoreboard({"events": [ev, good, "junk", None]}, sport.rules)
    by_id = {g.event_id: g for g in games}
    assert "2" in by_id
    if sport is NCAAM:
        assert by_id["2"].conference_final and by_id["2"].note == "ACC Tournament - Final"
        if "1" in by_id:
            assert not by_id["1"].conference_final
    else:
        assert not by_id["2"].conference_final


# -- E: aliases ---------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("table", [MENS_BASKETBALL, WOMENS_BASKETBALL])
@pytest.mark.parametrize("raw,want", [
    ("MAAC", "13"), ("maac", "13"), ("Metro Atlantic Athletic Conference", "13"), ("Atlantic 10", "3"), ("A-10", "3"),
    ("a-10", "3"), ("WAC", "30"), ("Western Athletic Conference", "30"), ("ASUN", "46"), ("America East", "1"),
    ("C-USA", "11"), ("c-usa", "11"),
])
def test_aliases_resolve_to_the_same_id_as_the_short_name(table, raw, want):
    assert parse_listed_conferences(raw, table) == (want,)
    assert parse_listed_conferences(f" {raw.upper()} , SEC", table)[0] == want


def test_an_alias_and_its_short_name_are_the_same_conference_across_groups():
    for a, b in (("MAAC", "Metro"), ("Atlantic 10", "A10"), ("A-10", "Atlantic 10 Conference"), ("WAC", "UAC"),
                 ("America East", "Am. East"), ("C-USA", "CUSA")):
        with pytest.raises(ValueError, match="one group only"):
            parse_conference_groups(f"{a}; {b}", MENS_BASKETBALL)
    assert parse_listed_conferences("MAAC, Metro, A-10, A10", MENS_BASKETBALL) == ("13", "3")
    assert configure_params(NCAAM, {"LISTED_CONFERENCES": "MAAC; major"}, MemLog()).conference_groups[0] == ("13",)


def test_football_has_no_aliases_and_the_message_names_them_for_basketball():
    for word in ("MAAC", "A-10", "WAC", "C-USA", "ASUN", "America East", "Atlantic 10"):
        with pytest.raises(ValueError) as e:
            configure_params(NCAAF, {"LISTED_CONFERENCES": word}, MemLog())
        assert "aliases" not in str(e.value)
    with pytest.raises(ValueError) as e:
        configure_params(NCAAM, {"LISTED_CONFERENCES": "nope"}, MemLog())
    msg = str(e.value)
    assert "the aliases MAAC" in msg and "C-USA" in msg and "A10, ACC" in msg and "midmajor (A10, American" in msg


# -- F: the standings guard ---------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("sport,env,want", [
    (NBA, {}, False), (NBA, {"USE_RANKS": "1"}, True),
    (NBA, {"USE_RANKS": "1", "PREFERENCE_ORDER": "none"}, False),
    (NBA, {"USE_RANKS": "1", "TEAM_WEIGHTING": "0"}, False),
    (NHL, {}, True), (NHL, {"PREFERENCE_ORDER": "none"}, True), (NHL, {"USE_RANKS": "0"}, True),
    (NHL, {"USE_RANKS": "0", "PREFERENCE_ORDER": "none"}, True), (NHL, {"TEAM_WEIGHTING": "0"}, True),
])
def test_needs_standings_asks_the_configured_params(sport, env, want):
    assert needs_standings(configure_params(sport, env, MemLog())) is want


# -- G: a post-season game that is not the tournament -------------------------------------------------------------------------------------
def test_a_non_tournament_post_season_game_has_no_poll_rank_and_no_seed():
    raw = load("ncaam_ncaa_first_round_20260320.json")
    ev = copy.deepcopy(raw["events"][0])
    ev["competitions"][0]["tournamentId"] = 37                       # the NIT's id: a men's NIT game, curatedRank 1 and 16
    g = parse_scoreboard({"events": [ev]}, NCAAM.rules)[0]
    assert not g.ncaa_tournament and g.home.seed is None and g.away.seed is None
    assert g.home.rank == 99 == g.away.rank
    live = replace(g, state="in", status_type_id="2", period=1, clock_s=600.0, home_wp=0.5)
    live = replace(live, home=replace(live.home, score=50), away=replace(live.away, score=50))
    ch = make_channel(g.event_id)
    assert P.tier_word(score(live, ch, [], {}, P).tier) == "other"            # not "ranked" off a field that may be a seed
    ranked = score(live, ch, [], {live.home.team_id: 4}, P)                   # the AP poll still applies to it
    assert P.tier_word(ranked.tier) == "ranked"
    # the NCAA Tournament game itself, and a regular-season game, are as before
    real = parse_scoreboard({"events": [raw["events"][0]]}, NCAAM.rules)[0]
    assert real.ncaa_tournament and real.home.rank == 99 and {real.home.seed, real.away.seed} == {1, 16}
    reg = parse_scoreboard(load("ncaam_regular_20260228.json"), NCAAM.rules)[0]
    assert (reg.home.rank, reg.away.rank) == (1, 11)
    nit = [g for g in parse_scoreboard(load("ncaaw_ncaa_first_round_20260321.json"), NCAAW.rules) if "NIT" in (g.note or "")]
    assert len(nit) == 2 and all(g.home.rank == 99 == g.away.rank and g.home.seed is None for g in nit)
