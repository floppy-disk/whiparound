import json
from dataclasses import replace
from pathlib import Path

from conftest import make_channel, make_game
from whiparound.espn import Side, _side, parse_scoreboard
from whiparound.leverage import Params, score

FIX = Path(__file__).with_name("fixtures") / "scoreboard.json"
P = Params()


def _comp(**over) -> dict:
    c = {"homeAway": "home", "score": "7", "team": {"id": "1", "abbreviation": "AAA"}}
    c.update(over)
    return c


def test_side_defaults_keep_old_constructor_calls_valid():
    s = Side("1", "A", 3, 99)
    assert s.conference_id == "" and s.record is None


def test_record_comes_from_the_fixture_total_entry():
    games = {g.event_id: g for g in parse_scoreboard(json.loads(FIX.read_text()))}
    live = games["401858488"]
    assert live.home.record == "6-0" and live.away.record == "6-0"


def test_fields_missing_in_the_fixture_give_the_defaults():
    games = {g.event_id: g for g in parse_scoreboard(json.loads(FIX.read_text()))}
    for eid in ("401856720", "401856724", "401856700"):
        for side in (games[eid].home, games[eid].away):
            assert side.conference_id == "" and side.record is None
    assert games["401858488"].home.conference_id == ""      # the fixture has no conferenceId


def test_conference_id_is_read_from_team_and_made_a_string():
    assert _side(_comp(team={"id": "1", "abbreviation": "AAA", "conferenceId": "5"})).conference_id == "5"
    assert _side(_comp(team={"id": "1", "abbreviation": "AAA", "conferenceId": 8})).conference_id == "8"


def test_conference_id_missing_or_null_is_empty():
    assert _side(_comp()).conference_id == ""
    assert _side(_comp(team={"id": "1", "conferenceId": None})).conference_id == ""
    assert _side(_comp(team=None)).conference_id == ""
    assert _side(_comp(team={"id": "1", "conferenceId": ""})).conference_id == ""


def test_record_matches_on_type_never_on_name_or_abbreviation():
    recs = [{"type": "home", "summary": "3-0"},
            {"type": "total", "name": "overall", "abbreviation": "Home", "summary": "6-1"},
            {"type": "road", "abbreviation": "Total", "summary": "1-1"}]
    assert _side(_comp(records=recs)).record == "6-1"
    only_named = [{"name": "overall", "abbreviation": "Total", "summary": "6-1"}]
    assert _side(_comp(records=only_named)).record is None


def test_record_missing_cases():
    assert _side(_comp()).record is None
    assert _side(_comp(records=None)).record is None
    assert _side(_comp(records=[])).record is None
    assert _side(_comp(records=[{"type": "total"}])).record is None
    assert _side(_comp(records=[{"type": "total", "summary": None}])).record is None
    assert _side(_comp(records=["junk", None, {"type": "total", "summary": "2-2"}])).record == "2-2"


def test_scored_inputs_carry_the_four_keys():
    g = make_game("1", home_wp=0.5)
    g = replace(g, home=replace(g.home, conference_id="5", record="6-0"),
                away=replace(g.away, conference_id="8", record="4-2"))
    s = score(g, make_channel("1"), [], {}, P)
    assert (s.inputs["home_conf"], s.inputs["away_conf"]) == ("5", "8")
    assert (s.inputs["home_record"], s.inputs["away_record"]) == ("6-0", "4-2")


def test_scored_inputs_default_values():
    s = score(make_game("1", home_wp=0.5), make_channel("1"), [], {}, P)
    assert s.inputs["home_conf"] == "" and s.inputs["away_conf"] == ""
    assert s.inputs["home_record"] is None and s.inputs["away_record"] is None


def test_the_four_keys_change_nothing_else():
    g = make_game("1", home_wp=0.5)
    h = replace(g, home=replace(g.home, conference_id="5", record="6-0"))
    a, b = score(g, make_channel("1"), [], {}, P), score(h, make_channel("1"), [], {}, P)
    assert (a.tier, a.leverage, a.shielded, a.upset, a.decided) == (b.tier, b.leverage, b.shielded, b.upset, b.decided)


REAL = Path(__file__).with_name("fixtures") / "scoreboard_conferences.json"


def _real() -> dict:
    return {g.event_id: g for g in parse_scoreboard(json.loads(REAL.read_text()))}


def test_real_sample_parses_four_games_and_ignores_the_source_note():
    data = json.loads(REAL.read_text())
    assert "_source" in data
    assert set(_real()) == {"401856753", "401856746", "401856761", "401858314"}


def test_real_sample_final_games_both_sides():
    games = _real()
    sec = games["401856753"]        # Georgia at South Carolina, final, both SEC
    assert sec.state == "post"
    assert (sec.home.abbrev, sec.home.conference_id, sec.home.record) == ("SC", "8", "6-5")
    assert (sec.away.abbrev, sec.away.conference_id, sec.away.record) == ("UGA", "8", "10-1")
    fcs = games["401856746"]        # Chattanooga at Alabama, final, FCS Southern at SEC
    assert fcs.state == "post"
    assert (fcs.home.abbrev, fcs.home.conference_id, fcs.home.record) == ("ALA", "8", "9-2")
    assert (fcs.away.abbrev, fcs.away.conference_id, fcs.away.record) == ("UTC", "29", "7-5")


def test_real_sample_pre_game_both_sides():
    games = _real()
    acc = games["401856761"]        # Louisville at Kentucky, pre-game, ACC at SEC
    assert acc.state == "pre"
    assert (acc.home.abbrev, acc.home.conference_id, acc.home.record) == ("UK", "8", "7-4")
    assert (acc.away.abbrev, acc.away.conference_id, acc.away.record) == ("LOU", "1", "8-3")
    ind = games["401858314"]        # Notre Dame at Syracuse, pre-game, FBS Independents at ACC
    assert ind.state == "pre"
    assert (ind.home.abbrev, ind.home.conference_id, ind.home.record) == ("SYR", "1", "5-6")
    assert (ind.away.abbrev, ind.away.conference_id, ind.away.record) == ("ND", "18", "10-1")


def test_real_sample_conference_ids_are_strings():
    for g in _real().values():
        assert isinstance(g.home.conference_id, str) and isinstance(g.away.conference_id, str)
