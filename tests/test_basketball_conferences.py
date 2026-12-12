"""Stage 2: the basketball conference tables, `major` and `midmajor`, and `;` groups (one level per group)."""
import json
import random
from dataclasses import replace
from pathlib import Path

import pytest

from conftest import make_channel, make_game
from sim import MemLog
from whiparound.conferences import (BASKETBALL_MAJOR, BASKETBALL_MIDMAJOR, FOOTBALL, MAJOR, MENS_BASKETBALL, TABLES,
                                    WOMENS_BASKETBALL, parse_conference_groups, parse_listed_conferences,
                                    resolve_conferences)
from whiparound.espn import parse_scoreboard
from whiparound.leverage import Params, conference_count, decided, params_dict, rank_candidates, score, tier
from whiparound.log import JsonlLog
from whiparound.runner import configure_params
from whiparound.sport import NBA, NCAAF, NCAAM, NCAAW, NHL

FIX = Path(__file__).parent / "fixtures"


def table_from(name):
    data = json.loads((FIX / "basketball" / name).read_text())["conferences"]
    return {c["groupId"]: (c["shortName"], c["name"]) for c in data if c["groupId"] != "50"}


# -- the tables -------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("table,sample", [(MENS_BASKETBALL, "ncaam_conferences.json"),
                                          (WOMENS_BASKETBALL, "ncaaw_conferences.json")])
def test_the_tables_are_the_samples_without_group_50(table, sample):
    want = table_from(sample)
    assert {i: (short, full) for i, short, full in table.entries} == want
    assert len(table.entries) == len(want) == 32 and "50" not in want


def test_the_two_tables_differ_only_in_the_summit_league():
    men, women = table_from("ncaam_conferences.json"), table_from("ncaaw_conferences.json")
    assert {k for k in men if men[k] != women.get(k)} == {"49"} and women["47"] == men["49"]
    assert parse_listed_conferences("Summit", MENS_BASKETBALL) == ("49",)
    assert parse_listed_conferences("Summit League", WOMENS_BASKETBALL) == ("47",)
    assert "47" not in dict((i, 0) for i, _, _ in MENS_BASKETBALL.entries)


def test_names_resolve_against_the_profiles_own_table_only():
    assert parse_listed_conferences("ACC") == ("1",)
    assert parse_listed_conferences("ACC", MENS_BASKETBALL) == ("2",) == parse_listed_conferences("ACC", WOMENS_BASKETBALL)
    assert parse_listed_conferences("Pac-12") == ("9",) and parse_listed_conferences("Pac-12", MENS_BASKETBALL) == ("21",)
    assert parse_listed_conferences("Big East, A10, Atlantic Coast Conference", MENS_BASKETBALL) == ("4", "3", "2")
    with pytest.raises(ValueError, match="Big East"):
        parse_listed_conferences("Big East")                          # not a football conference
    with pytest.raises(ValueError, match="FBS Independents"):
        parse_listed_conferences("FBS Independents", MENS_BASKETBALL)
    assert [configure_params(s, {"LISTED_CONFERENCES": "ACC"}, MemLog()).conferences
            for s in (NCAAF, NCAAM, NCAAW)] == [("1",), ("2",), ("2",)]
    assert [s.conference_table for s in (NCAAF, NHL, NBA, NCAAM, NCAAW)] == [
        "football", "football", "football", "mens_basketball", "womens_basketball"]
    assert TABLES["football"] is FOOTBALL


def test_football_table_and_major_are_untouched():
    assert MAJOR == ("1", "4", "5", "8") and FOOTBALL.major == MAJOR
    assert parse_listed_conferences("major,Mountain West") == ("1", "4", "5", "8", "17")


# -- the words --------------------------------------------------------------------------------------------------------
def test_major_and_midmajor_per_table():
    assert BASKETBALL_MAJOR == ("2", "8", "7", "23", "4") and BASKETBALL_MIDMAJOR == ("3", "62", "44", "29", "18", "21", "10", "27")
    for t in (MENS_BASKETBALL, WOMENS_BASKETBALL):
        assert parse_listed_conferences("major", t) == ("2", "8", "7", "23", "4")
        assert parse_listed_conferences("midmajor", t) == ("3", "62", "44", "29", "18", "21", "10", "27")
        assert parse_listed_conferences("MidMajor, major, 3", t)[:8] == BASKETBALL_MIDMAJOR
    # SEC, Big Ten, ACC, Big 12, Big East; A10, American, Mountain West, WCC, MVC, Pac-12, CAA, Sun Belt
    names = {i: short for i, short, _ in MENS_BASKETBALL.entries}
    assert [names[i] for i in BASKETBALL_MAJOR] == ["ACC", "Big 12", "Big Ten", "SEC", "Big East"]
    assert [names[i] for i in BASKETBALL_MIDMAJOR] == ["A10", "American", "Mountain West", "WCC", "MVC", "Pac-12", "CAA", "Sun Belt"]


def test_midmajor_on_football_is_an_unknown_word_naming_what_is_accepted():
    for sport in (NCAAF,):
        with pytest.raises(ValueError) as e:
            configure_params(sport, {"LISTED_CONFERENCES": "SEC; midmajor"}, MemLog())
        msg = str(e.value)
        assert "midmajor" in msg and "major (ACC, Big 12, Big Ten, SEC)" in msg and "midmajor (" not in msg
    with pytest.raises(ValueError, match=r"midmajor \(A10, American"):
        configure_params(NCAAM, {"LISTED_CONFERENCES": "nope"}, MemLog())    # the basketball message names both words


# -- groups: parsing and errors ---------------------------------------------------------------------------------------------
def test_group_parsing():
    g = lambda raw, t=MENS_BASKETBALL: parse_conference_groups(raw, t)  # noqa: E731
    assert g("major;midmajor") == (BASKETBALL_MAJOR, BASKETBALL_MIDMAJOR)
    assert g("SEC, Big Ten; ACC; midmajor") == (("23", "7"), ("2",), BASKETBALL_MIDMAJOR)
    assert g(" SEC ;  ACC ") == (("23",), ("2",))
    assert g("SEC, SEC, 23") == (("23",),)                           # repeats inside one group collapse, as before
    assert g("SEC,,ACC") == (("23", "2"),) and g("SEC") == (("23",),)
    assert g(None) == () == g("") == g("  ")
    assert parse_listed_conferences("SEC, Big Ten; ACC; midmajor", MENS_BASKETBALL) == ("23", "7", "2") + BASKETBALL_MIDMAJOR
    assert g("SEC; 99", MENS_BASKETBALL) == (("23",), ("99",))       # a numeric id outside the table is allowed, as before
    assert parse_conference_groups("SEC;ACC", FOOTBALL) == (("8",), ("1",))     # groups are not basketball-only


@pytest.mark.parametrize("raw", ["SEC;", ";SEC", "SEC;;ACC", ";", " ; ", "SEC;,", "SEC; , ;ACC"])
def test_an_empty_group_is_a_start_up_error(raw):
    with pytest.raises(ValueError, match="empty"):
        parse_conference_groups(raw, MENS_BASKETBALL)
    with pytest.raises(ValueError):
        configure_params(NCAAM, {"LISTED_CONFERENCES": raw}, MemLog())


@pytest.mark.parametrize("raw", ["SEC;SEC", "major;SEC", "SEC, ACC; ACC", "23;Southeastern Conference", "midmajor;A10"])
def test_a_conference_in_two_groups_is_a_start_up_error(raw):
    with pytest.raises(ValueError, match="one group only"):
        parse_conference_groups(raw, MENS_BASKETBALL)


def test_an_unknown_name_in_a_later_group_is_an_error_and_a_clean_setting_stops_nothing():
    with pytest.raises(ValueError, match="Ivy-ish"):
        parse_conference_groups("SEC; Ivy-ish", MENS_BASKETBALL)
    s = resolve_conferences("SEC; ACC", None, None, MENS_BASKETBALL)
    assert s.ids == ("23", "2") and s.groups == (("23",), ("2",)) and s.stray == ()
    assert resolve_conferences(None, "x", "-1", MENS_BASKETBALL).groups == ()


def test_groups_and_ignored_cases_through_configure_params(tmp_path):
    path = tmp_path / "l.jsonl"
    p = configure_params(NCAAM, {"LISTED_CONFERENCES": "major;midmajor"}, JsonlLog(path))
    assert p.conference_groups == (BASKETBALL_MAJOR, BASKETBALL_MIDMAJOR)
    assert p.conferences == BASKETBALL_MAJOR + BASKETBALL_MIDMAJOR
    line = json.loads(path.read_text().splitlines()[-1])
    assert line["event"] == "conference_config" and line["in_effect"] is True
    assert line["groups"] == [list(BASKETBALL_MAJOR), list(BASKETBALL_MIDMAJOR)]
    # hockey and the NBA ignore conferences, whatever is written, and one line says so
    for sport in (NHL, NBA):
        path = tmp_path / f"{sport.key}.jsonl"
        p = configure_params(sport, {"LISTED_CONFERENCES": "SEC;;;"}, JsonlLog(path))
        assert p.conferences == () and p.conference_groups == ()
        assert json.loads(path.read_text().splitlines()[-1])["in_effect"] is False
    # football, one group: the line gains `groups` with one entry and everything else is as before
    path = tmp_path / "f.jsonl"
    p = configure_params(NCAAF, {"LISTED_CONFERENCES": "major"}, JsonlLog(path))
    assert p.conferences == MAJOR and p.conference_groups == (MAJOR,)
    assert json.loads(path.read_text().splitlines()[-1])["groups"] == [list(MAJOR)]
    json.dumps(params_dict(p))


# -- levels -----------------------------------------------------------------------------------------------------------------
ORDERS = {
    "default": ("listed_teams", "ranked_teams", "listed_conferences"),
    "conf_first": ("listed_conferences", "listed_teams", "ranked_teams"),
    "upsets_between": ("ranked_teams", "listed_conferences", "listed_teams", "upsets"),
}


def conf_params(n_groups, order, preference="prefer_conference"):
    groups = (("a",), ("b",), ("c",))[:n_groups]
    return replace(NCAAM.params, conferences=tuple(i for g in groups for i in g), conference_groups=groups,
                   preference_order=ORDERS[order], conference_preference=preference)


@pytest.mark.parametrize("order", list(ORDERS))
@pytest.mark.parametrize("n", [1, 2, 3])
def test_levels_and_numbering_one_two_and_three_groups(order, n):
    p = conf_params(n, order)
    words = ORDERS[order]
    levels = p.levels
    first = levels.index("listed_conferences") if n == 1 else levels.index("listed_conferences:1")
    assert len(levels) == len(words) + (n - 1)
    assert p.rest_tier == len(levels)
    if n == 1:
        assert p.tier_word(first) == "listed conference"           # unchanged with one group
    else:
        for k in range(n):                                          # contiguous, in the order written, at the word's place
            assert levels[first + k] == f"listed_conferences:{k + 1}"
            assert p.tier_word(first + k) == f"listed conference {k + 1}"
    assert p.tier_word(p.rest_tier) == "other"
    # the other words keep their relative order
    assert [w for w in levels if not w.startswith("listed_conferences")] == [w for w in ORDERS[order] if w != "listed_conferences"]


@pytest.mark.parametrize("preference", ["prefer_close_game"])
def test_prefer_close_game_has_no_level_however_many_groups(preference):
    p = conf_params(3, "default", preference)
    assert p.levels == ("listed_teams", "ranked_teams") and p.rest_tier == 2


def test_only_listed_makes_levels_as_prefer_conference_does():
    assert conf_params(2, "default", "only_listed").levels == conf_params(2, "default").levels


def conf_game(home_conf, away_conf, eid="1", **kw):
    g = make_game(eid, **{"period": 1, "clock_s": 600.0, "home_wp": 0.5, **kw})
    return replace(g, home=replace(g.home, conference_id=home_conf), away=replace(g.away, conference_id=away_conf))


def lvl(g, p):
    return tier(g, make_channel(g.event_id), [], {}, p)


def test_a_game_takes_the_best_group_either_team_is_in():
    p = conf_params(3, "default")                      # levels: listed, ranked, conf 1, conf 2, conf 3, other
    assert [p.tier_word(lvl(conf_game(h, a), p)) for h, a in
            (("a", "x"), ("x", "b"), ("c", "x"), ("b", "c"), ("c", "a"), ("x", "y"), ("", ""))] == [
        "listed conference 1", "listed conference 2", "listed conference 3", "listed conference 2",
        "listed conference 1", "other", "other"]
    assert lvl(conf_game("a", "x"), p) == 2 and lvl(conf_game("c", "x"), p) == 4 and lvl(conf_game("x", "y"), p) == 5


def test_a_game_with_teams_in_two_groups_counts_both_teams_for_the_bonus_and_takes_the_better_level():
    p = conf_params(2, "default")
    mixed, same, one = conf_game("a", "b"), conf_game("b", "b"), conf_game("b", "x")
    assert conference_count(mixed, p) == 2 and conference_count(one, p) == 1       # the flat union counts across groups
    assert lvl(mixed, p) == 2 and lvl(same, p) == 3 and lvl(one, p) == 3
    lev = lambda g: score(g, make_channel("1"), [], {}, p).leverage  # noqa: E731
    assert lev(mixed) == lev(same) > lev(one)                                       # both-teams bonus, whichever groups
    # prefer_close_game adds the head start by the flat count, with no level
    pc = conf_params(2, "default", "prefer_close_game")
    assert lvl(mixed, pc) == 2 and score(mixed, make_channel("1"), [], {}, pc).leverage > score(one, make_channel("1"), [], {}, pc).leverage


def test_a_listed_team_and_a_ranked_game_still_come_before_a_conference_level():
    p = conf_params(2, "default")
    ranked = conf_game("a", "x", home_rank=5)
    assert lvl(ranked, p) == 1
    listed = score(conf_game("a", "x"), make_channel("1", home_team="Duke"), ["Duke"], {}, p)
    assert listed.tier == 0 and not listed.shielded


def test_no_conference_level_is_shielded_and_only_listed_uses_the_flat_union():
    p = conf_params(2, "default", "only_listed")
    close_late = conf_game("b", "x", period=2, clock_s=100.0, home_score=60, away_score=60)
    close_late = replace(close_late, rules=NCAAM.rules)
    assert score(close_late, make_channel("1"), [], {}, p).shielded is False
    assert score(close_late, make_channel("1", home_team="Duke"), ["Duke"], {}, p).shielded is True    # the same game, listed
    games = [replace(conf_game("b", "x", eid="1"), state="in"), replace(conf_game("x", "y", eid="2"), state="in")]
    ranked = rank_candidates(games, {g.event_id: make_channel(g.event_id) for g in games}, [], {}, p)
    assert [s.event_id for s in ranked] == ["1"]                   # a group-2 team is a holder; the game with none is dropped


def test_params_built_directly_with_only_the_flat_tuple_are_one_group():
    p = replace(NCAAF.params, conferences=("8", "5"))
    assert p.groups == (("8", "5"),) and p.levels == ("listed_teams", "ranked_teams", "listed_conferences")
    assert replace(NCAAF.params).groups == ()


# -- the real sample ----------------------------------------------------------------------------------------------------------
def test_the_2026_02_28_sample_ranked_with_major_semicolon_midmajor():
    p = configure_params(NCAAM, {"LISTED_CONFERENCES": "major;midmajor"}, MemLog())
    games = parse_scoreboard(json.loads((FIX / "basketball" / "ncaam_regular_20260228.json").read_text()), NCAAM.rules)
    live = [replace(g, state="in", status_type_id="2", period=1, clock_s=900.0) for g in games]
    docket = {g.event_id: make_channel(g.event_id) for g in live}
    # a top-25 Saturday: with ranks on, every undecided game here is a ranked game (level 1) and the groups never matter
    with_ranks = rank_candidates(live, docket, [], {}, p)
    lv = p.levels     # stage 3 put the two March levels into the college default order, so the numbers are read off `levels`
    assert {s.tier for s in with_ranks if not s.decided} == {lv.index("ranked_teams")}
    p = replace(p, use_ranks=False)                      # USE_RANKS=0: the conference levels decide
    ranked = rank_candidates(live, docket, [], {}, p)
    assert len(ranked) == len(live)
    assert [w for w in lv if w not in ("tournament_upset", "ncaa_tournament", "conference_finals")] == [
        "listed_teams", "ranked_teams", "listed_conferences:1", "listed_conferences:2"]
    conf1, conf2 = lv.index("listed_conferences:1"), lv.index("listed_conferences:2")
    major, mid = set(BASKETBALL_MAJOR), set(BASKETBALL_MIDMAJOR)
    seen = set()
    for s in ranked:
        g = s.game
        confs = {g.home.conference_id, g.away.conference_id}
        if decided(g, p):
            want = p.rest_tier
        elif confs & major:
            want = conf1
        elif confs & mid:
            want = conf2
        else:
            want = p.rest_tier
        assert s.tier == want, (g.short_name, confs)
        seen.add(s.tier)
    assert {conf1, conf2, p.rest_tier} <= seen


# -- football with one group is today, record for record -------------------------------------------------------------------------
IDS = ["8", "5", "1", "4", "9", "12", "15", "17", "37", "151", "999", ""]


def seeded_games(n=40):
    r = random.Random(7)
    out = []
    for i in range(n):
        g = make_game(str(i + 1), period=r.choice([1, 2, 3, 4, 5]), clock_s=float(r.randrange(0, 900, 30)),
                      home_score=r.randrange(0, 45), away_score=r.randrange(0, 45),
                      home_wp=r.choice([None, 0.5, 0.8, 0.99]), home_rank=r.choice([99, 99, 5, 20]),
                      away_rank=r.choice([99, 99, 12]))
        g = replace(g, home=replace(g.home, conference_id=r.choice(IDS)), away=replace(g.away, conference_id=r.choice(IDS)))
        out.append(replace(g, state="in", status_type_id="2"))
    return out


@pytest.mark.parametrize("preference", ["prefer_conference", "prefer_close_game", "only_listed"])
def test_football_with_one_group_equals_the_frozen_pre_group_ranking(preference):
    """The expected values were produced by the code as it was before conference groups (and before the basketball tables)."""
    frozen = json.loads((FIX / "football_conference_frozen.json").read_text())[preference]
    p = configure_params(NCAAF, {"LISTED_CONFERENCES": "SEC, Big Ten", "CONFERENCE_PREFERENCE": preference}, MemLog())
    games = seeded_games()
    ranked = rank_candidates(games, {g.event_id: make_channel(g.event_id) for g in games}, [], {}, p)
    assert [[s.event_id, s.tier, s.leverage, s.shielded, s.upset] for s in ranked] == frozen
    # and the pre-group representation of the same setting (no groups tuple) ranks identically
    flat = replace(p, conference_groups=())
    again = rank_candidates(games, {g.event_id: make_channel(g.event_id) for g in games}, [], {}, flat)
    assert [(s.event_id, s.tier, s.leverage) for s in again] == [(s.event_id, s.tier, s.leverage) for s in ranked]
