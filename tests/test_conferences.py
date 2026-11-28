"""LISTED_CONFERENCES and its three behaviours (college football only)."""
import json
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from conftest import make_channel, make_game
from whiparound.conferences import (MAJOR, ONLY_LISTED, PREFER_CLOSE_GAME, PREFER_CONFERENCE, parse_conference_preference,
                                    parse_head_start, parse_listed_conferences, resolve_conferences)
from whiparound.decider import Decider
from whiparound.espn import parse_scoreboard
from whiparound.leverage import (Params, PlayState, conference_count, leverage, params_dict, rank_candidates, score,
                                  shield_eligible)
from whiparound.log import JsonlLog
from whiparound.preferences import parse_preference_order
from whiparound.runner import Runner, configure_params, main
from whiparound.sport import NCAAF, NHL

REAL = Path(__file__).with_name("fixtures") / "scoreboard_conferences.json"
SEC, ACC = "8", "1"
PITT = "Pittsburgh Panthers"


def real():
    return {g.event_id: g for g in parse_scoreboard(json.loads(REAL.read_text()))}


def conf_params(listed="SEC", pref=PREFER_CONFERENCE, head=0.30, order=None, base=Params()):
    p = replace(base, conferences=parse_listed_conferences(listed), conference_preference=pref, conference_head_start=head)
    return replace(p, preference_order=parse_preference_order(order)) if order is not None else p


# -- parsing ------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("raw", [None, "", "  ", " , "])
def test_unset_or_empty_lists_nothing(raw):
    assert parse_listed_conferences(raw) == ()


def test_short_names_full_names_and_ids_case_and_spaces():
    assert parse_listed_conferences("sec") == ("8",)
    assert parse_listed_conferences(" Southeastern Conference , ACC ") == ("8", "1")
    assert parse_listed_conferences("BIG TEN,big 12") == ("5", "4")
    assert parse_listed_conferences("Mountain   West") == ("17",)
    assert parse_listed_conferences("Mountain West Conference, 18, 151") == ("17", "18", "151")
    assert parse_listed_conferences("29") == ("29",)                       # any numeric id, in the table or not
    assert parse_listed_conferences("FBS Independents,CUSA,MAC,Sun Belt,American,Pac-12") == ("18", "12", "15", "37", "151", "9")


def test_major_is_acc_big12_bigten_sec_and_mixes_without_repeats():
    assert MAJOR == ("1", "4", "5", "8") and parse_listed_conferences("major") == MAJOR
    assert parse_listed_conferences("major,Mountain West") == ("1", "4", "5", "8", "17")
    assert parse_listed_conferences("SEC,major,8") == ("8", "1", "4", "5")


def test_unknown_conference_names_the_accepted_short_names():
    with pytest.raises(ValueError) as e:
        parse_listed_conferences("SEC,Ivy")
    msg = str(e.value)
    assert "Ivy" in msg and "LISTED_CONFERENCES" in msg
    for name in ("ACC", "Big 12", "Big Ten", "SEC", "Pac-12", "CUSA", "MAC", "Mountain West", "FBS Independents", "Sun Belt",
                 "American", "major"):
        assert name in msg


def test_preference_and_head_start_parse():
    assert parse_conference_preference(None) == PREFER_CONFERENCE == parse_conference_preference(" ")
    assert parse_conference_preference(" Only_Listed ") == ONLY_LISTED
    with pytest.raises(ValueError) as e:
        parse_conference_preference("everything")
    for w in ("prefer_conference", "prefer_close_game", "only_listed"):
        assert w in str(e.value)
    assert parse_head_start(None) == 0.30 and parse_head_start("0") == 0.0 and parse_head_start(" 0.5 ") == 0.5
    for bad in ("-0.1", "abc", "nan", "inf", "-inf"):
        with pytest.raises(ValueError, match="CONFERENCE_HEAD_START"):
            parse_head_start(bad)


def test_resolve_reads_preference_and_head_start_only_when_conferences_are_listed():
    s = resolve_conferences("SEC", "only_listed", "0.5")
    assert (s.ids, s.preference, s.head_start, s.stray) == (("8",), ONLY_LISTED, 0.5, ())
    s = resolve_conferences(None, "garbage", "-3")          # not read, so not an error
    assert s.ids == () and s.stray == ("CONFERENCE_PREFERENCE", "CONFERENCE_HEAD_START")
    assert resolve_conferences("", "", "").stray == ()
    with pytest.raises(ValueError):
        resolve_conferences("SEC", "garbage", None)
    with pytest.raises(ValueError):
        resolve_conferences("SEC", None, "-3")


# -- start-up: configure_params and main --------------------------------------------------------------------------------
def lines(path):
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


def test_nothing_set_nothing_logged_and_params_unchanged(tmp_path):
    path = tmp_path / "l.jsonl"
    normal = dict(dwell_s=600.0, keep_listed_until_period=0, ad_break_hop=True, hop_arrival_wait_s=180.0,
                  channel_changes="normal", commercial_changes="normal")   # CHANNEL_CHANGES / COMMERCIAL_CHANGES unset
    assert configure_params(NCAAF, {}, JsonlLog(path)) == replace(Params(), **normal)
    assert configure_params(NCAAF, {}, JsonlLog(path)) == replace(NCAAF.params, **normal)
    assert not path.exists()
    assert NCAAF.params.conferences == ()


def test_listed_conferences_in_effect_are_applied_and_logged(tmp_path):
    path = tmp_path / "l.jsonl"
    p = configure_params(NCAAF, {"LISTED_CONFERENCES": "major", "CONFERENCE_PREFERENCE": "prefer_close_game",
                                 "CONFERENCE_HEAD_START": "0.4"}, JsonlLog(path))
    assert p.conferences == MAJOR and p.conference_preference == PREFER_CLOSE_GAME and p.conference_head_start == 0.4
    (line,) = lines(path)
    assert line["event"] == "conference_config" and line["in_effect"] is True
    assert line["conferences"] == list(MAJOR) and line["preference"] == "prefer_close_game" and line["reason"]
    json.dumps(params_dict(p))


def test_hockey_ignores_the_settings_and_says_so(tmp_path):
    path = tmp_path / "l.jsonl"
    p = configure_params(NHL, {"LISTED_CONFERENCES": "major", "CONFERENCE_PREFERENCE": "only_listed"}, JsonlLog(path))
    assert p == NHL.params and p.conferences == ()
    (line,) = lines(path)
    assert line["event"] == "conference_config" and line["in_effect"] is False and "nhl" in line["reason"].lower()


@pytest.mark.parametrize("env", [{"PREFERENCE_ORDER": "none"}, {"TEAM_WEIGHTING": "0"}])
def test_none_and_the_old_name_ignore_the_conferences_and_say_so(tmp_path, env):
    path = tmp_path / "l.jsonl"
    p = configure_params(NCAAF, {"LISTED_CONFERENCES": "SEC", **env}, JsonlLog(path))
    assert p.conferences == () and p.team_weighting is False and p.levels == ("listed_teams", "ranked_teams")
    cc = [x for x in lines(path) if x["event"] == "conference_config"]
    assert len(cc) == 1 and cc[0]["in_effect"] is False and "none" in cc[0]["reason"]


def test_preference_or_head_start_without_conferences_is_ignored_and_said_once(tmp_path):
    path = tmp_path / "l.jsonl"
    p = configure_params(NCAAF, {"CONFERENCE_PREFERENCE": "only_listed", "CONFERENCE_HEAD_START": "0.5"}, JsonlLog(path))
    assert p == NCAAF.params
    (line,) = lines(path)
    assert line["event"] == "conference_config" and line["in_effect"] is False
    assert "CONFERENCE_PREFERENCE" in line["reason"] and "CONFERENCE_HEAD_START" in line["reason"]


@pytest.mark.parametrize("env,word", [({"LISTED_CONFERENCES": "Ivy"}, "SEC"),
                                      ({"LISTED_CONFERENCES": "SEC", "CONFERENCE_PREFERENCE": "x"}, "only_listed"),
                                      ({"LISTED_CONFERENCES": "SEC", "CONFERENCE_HEAD_START": "-1"}, "CONFERENCE_HEAD_START"),
                                      ({"LISTED_CONFERENCES": "SEC", "CONFERENCE_HEAD_START": "lots"}, "CONFERENCE_HEAD_START")])
def test_main_exits_2_naming_what_is_accepted(monkeypatch, tmp_path, capsys, env, word):
    monkeypatch.setenv("LOG_PATH", str(tmp_path / "x.jsonl"))
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert main() == 2
    assert word in capsys.readouterr().err
    assert not (tmp_path / "x.jsonl").exists() or "conference_config" not in (tmp_path / "x.jsonl").read_text()


# -- the real sample: counts ---------------------------------------------------------------------------------------------
def test_real_sample_counts():
    g = real()
    both_sec, fcs, acc_sec, ind = g["401856753"], g["401856746"], g["401856761"], g["401858314"]
    sec = conf_params("SEC")
    assert [conference_count(x, sec) for x in (both_sec, fcs, acc_sec, ind)] == [2, 1, 1, 0]       # ids 8/8, 8/29, 1/8, 18/1
    major = conf_params("major")
    assert [conference_count(x, major) for x in (both_sec, fcs, acc_sec, ind)] == [2, 1, 2, 1]     # 8/1: two conferences = 2
    assert conference_count(ind, conf_params("18")) == 1 and conference_count(ind, conf_params("FBS Independents,ACC")) == 2
    assert conference_count(ind, conf_params("SEC")) == 0 and conference_count(fcs, conf_params("29")) == 1
    assert conference_count(both_sec, Params()) == 0                                                # nothing listed


def test_count_is_zero_when_weighting_is_off_or_no_id():
    g = real()["401856753"]
    assert conference_count(g, replace(conf_params("SEC"), team_weighting=False)) == 0
    assert conference_count(make_game("1"), conf_params("SEC")) == 0


def test_inputs_carry_listed_conference_teams():
    g = real()["401856746"]
    s = score(replace(g, state="in"), make_channel("1"), [], {}, conf_params("SEC"))
    assert s.inputs["listed_conference_teams"] == 1
    assert score(replace(g, state="in"), make_channel("1"), [], {}, Params()).inputs["listed_conference_teams"] == 0


# -- levels: when `listed_conferences` takes a number -------------------------------------------------------------------
def test_the_conference_word_takes_a_number_only_when_all_conditions_hold():
    base = ("listed_teams", "ranked_teams")
    assert Params().levels == base                                                       # nothing listed
    assert conf_params("SEC", PREFER_CONFERENCE).levels == base + ("listed_conferences",)
    assert conf_params("SEC", ONLY_LISTED).levels == base + ("listed_conferences",)
    assert conf_params("SEC", PREFER_CLOSE_GAME).levels == base                          # a head start, not a level
    off = replace(conf_params("SEC"), team_weighting=False, preference_order=())
    assert off.levels == base and off.rest_tier == 2                                     # none
    assert conf_params("SEC").rest_tier == 3 and conf_params("SEC").tier_word(2) == "listed conference"
    assert Params().tier_word(2) == "other"
    # from the sport's own params: hockey never has conferences, so its numbering is the default one
    assert NHL.params.levels == base


def test_order_numbers_the_conference_level():
    p = conf_params("SEC", order="listed_conferences,listed_teams,ranked_teams")
    assert p.levels == ("listed_conferences", "listed_teams", "ranked_teams")
    p = conf_params("SEC", order="upsets,listed_conferences")
    assert p.levels == ("upsets", "listed_conferences", "listed_teams", "ranked_teams")


# -- the worked example (the user's complaint) --------------------------------------------------------------------------
def example(a_over=None, b_over=None):
    """A: two teams of an unlisted conference, tied, 5:00 left in the 4th. B: two unranked teams of a listed conference,
    17-10 midway through the 2nd. No listed or ranked team in either."""
    a = {**dict(period=4, clock_s=300.0, home_wp=0.5), **(a_over or {})}
    b = {**dict(period=2, clock_s=450.0, home_score=17, away_score=10, home_wp=0.75), **(b_over or {})}
    gs = [make_game("1", **a), make_game("2", **b)]
    gs[0] = replace(gs[0], home=replace(gs[0].home, conference_id="15"), away=replace(gs[0].away, conference_id="15"))
    gs[1] = replace(gs[1], home=replace(gs[1].home, conference_id=SEC), away=replace(gs[1].away, conference_id=SEC))
    docket = {"1": make_channel("1", home_team="Ohio", away_team="Akron"),
              "2": make_channel("2", home_team="Auburn", away_team="Vanderbilt")}
    return docket, gs


def order(docket, gs, p, listed=()):
    return [s.event_id for s in rank_candidates(gs, docket, list(listed), {}, p)]


def test_the_example_numbers_are_the_complaints():
    docket, gs = example()
    a, b = (score(g, docket[g.event_id], [], {}, Params()) for g in gs)
    assert round(a.leverage, 2) == 0.95 and round(b.leverage, 2) == 0.31 and not a.shielded and not b.shielded


def test_off_the_closer_game_wins():
    docket, gs = example()
    assert order(docket, gs, Params()) == ["1", "2"]


def test_prefer_conference_puts_the_listed_conference_game_first_until_it_is_decided():
    docket, gs = example()
    p = conf_params("SEC", PREFER_CONFERENCE)
    assert order(docket, gs, p) == ["2", "1"]
    docket, gs = example(b_over=dict(home_score=45, away_score=10, home_wp=0.995))
    assert order(docket, gs, p) == ["1", "2"]                                        # decided: everyone else again


def test_prefer_close_game_head_start():
    docket, gs = example()
    assert order(docket, gs, conf_params("SEC", PREFER_CLOSE_GAME)) == ["1", "2"]               # 0.31 + 0.30 < 0.95
    assert order(docket, gs, conf_params("SEC", PREFER_CLOSE_GAME, head=0.8)) == ["2", "1"]      # large enough
    docket, gs = example(a_over=dict(home_wp=0.8, period=3, clock_s=300.0))                       # A and B nearly level
    near = order(docket, gs, conf_params("SEC", PREFER_CLOSE_GAME))
    a, b = (score(g, docket[g.event_id], [], {}, Params()) for g in gs)
    assert abs(a.leverage - b.leverage) < 0.30 and near == ["2", "1"]


def test_head_start_is_half_for_one_team_and_zero_when_none_listed():
    g = replace(make_game("1", home_wp=0.5), home=replace(make_game("1").home, conference_id=SEC))
    base = leverage(g, {}, Params())
    p = conf_params("SEC", PREFER_CLOSE_GAME, head=0.30)
    assert leverage(g, {}, p) == round(base + 0.15, 4)
    both = replace(g, away=replace(g.away, conference_id=SEC))
    assert leverage(both, {}, p) == round(leverage(both, {}, Params()) + 0.30, 4)
    assert leverage(g, {}, conf_params("ACC", PREFER_CLOSE_GAME)) == base


def test_both_conference_bonus_in_the_level_and_across_two_listed_conferences():
    p = conf_params("major", PREFER_CONFERENCE)
    one, two_same, two_cross = real()["401856746"], real()["401856753"], real()["401856761"]
    plain = make_game("1", home_wp=0.5)
    def conf(g, home_id, away_id):
        return replace(g, home=replace(g.home, conference_id=home_id), away=replace(g.away, conference_id=away_id))
    base = leverage(plain, {}, Params())
    assert leverage(conf(plain, SEC, "29"), {}, p) == base                       # count 1: level only, no bonus
    assert leverage(conf(plain, SEC, SEC), {}, p) == round(base + 0.15, 4)      # count 2
    assert leverage(conf(plain, SEC, ACC), {}, p) == round(base + 0.15, 4)      # two different listed conferences: 2
    assert conference_count(two_cross, p) == 2 and conference_count(one, p) == 1 and conference_count(two_same, p) == 2
    assert p.both_conference_bonus == 0.15 == p.both_ranked_bonus
    # in whatever level the game lands: a listed team's game with two listed-conference teams gets it too
    ch = make_channel("1", home_team="A", away_team=PITT)
    s = score(conf(plain, SEC, SEC), ch, [PITT], {}, p)
    assert s.tier == 0 and s.leverage == round(base + 0.15, 4)


def test_count_two_beats_count_one_inside_the_level():
    p = conf_params("SEC", PREFER_CONFERENCE)
    docket = {"1": make_channel("1"), "2": make_channel("2")}
    def g(eid, ids):
        x = make_game(eid, period=2, clock_s=450.0, home_wp=0.5)
        return replace(x, home=replace(x.home, conference_id=ids[0]), away=replace(x.away, conference_id=ids[1]))
    one, two = g("1", (SEC, "29")), g("2", (SEC, SEC))
    s1, s2 = (score(x, docket[x.event_id], [], {}, p) for x in (one, two))
    assert s1.tier == s2.tier == 2 and s2.leverage - s1.leverage == pytest.approx(0.15)
    assert order(docket, [one, two], p) == ["2", "1"]


def test_the_order_decides_conference_against_listed_and_ranked():
    docket, gs = example()
    docket["3"] = make_channel("3", home_team="Syracuse", away_team=PITT)
    docket["4"] = make_channel("4", home_team="Rice", away_team="Tulsa")
    listed_game = make_game("3", period=2, clock_s=450.0, home_wp=0.5)
    ranked_game = make_game("4", period=2, clock_s=450.0, home_wp=0.5, home_rank=12)
    gs = gs + [listed_game, ranked_game]
    dflt = conf_params("SEC")
    first = conf_params("SEC", order="listed_conferences,listed_teams,ranked_teams")
    assert order(docket, gs, dflt, [PITT])[:3] == ["3", "4", "2"]          # default order: listed, ranked, then conference
    assert order(docket, gs, first, [PITT])[:3] == ["2", "3", "4"]         # conference first
    # an AP-ranked team of an unlisted conference against B
    only = [gs[1], ranked_game]
    assert order(docket, only, dflt) == ["4", "2"] and order(docket, only, first) == ["2", "4"]


# -- the shield ----------------------------------------------------------------------------------------------------------
def test_a_conference_alone_never_shields_and_the_listed_teams_fresh_game_wins():
    p = conf_params("SEC", PREFER_CONFERENCE)
    docket = {"1": make_channel("1", home_team="Auburn", away_team="Vanderbilt"),
              "2": make_channel("2", home_team="Syracuse", away_team=PITT)}
    late = make_game("1", period=4, clock_s=120.0, home_wp=0.5)                       # tied, unranked, late
    late = replace(late, home=replace(late.home, conference_id=SEC), away=replace(late.away, conference_id=SEC))
    kickoff = make_game("2", period=1, clock_s=900.0, home_wp=0.5)                    # a listed team's game just started
    s_late = score(late, docket["1"], [PITT], {}, p)
    assert not s_late.shielded and not shield_eligible(late, docket["1"], [PITT], {}, p)
    assert order(docket, [late, kickoff], p, [PITT]) == ["2", "1"]
    only = conf_params("SEC", ONLY_LISTED)
    assert not score(late, docket["1"], [PITT], {}, only).shielded
    assert order(docket, [late, kickoff], only, [PITT]) == ["2", "1"]


# -- the break hop on the new numbering ----------------------------------------------------------------------------------
def test_ad_break_hop_from_a_conference_game_never_goes_to_everyone_else(t0):
    p = conf_params("SEC", PREFER_CONFERENCE)
    def sc(eid, listed=(), **kw):
        home = kw.pop("home_team", "Home")
        away = kw.pop("away_team", "Away")
        conf = kw.pop("conf", None)
        g = make_game(eid, period=2, clock_s=600.0, home_wp=0.5, **kw)
        if conf:
            g = replace(g, home=replace(g.home, conference_id=conf), away=replace(g.away, conference_id=conf))
        return score(g, make_channel(eid, home_team=home, away_team=away), list(listed), {}, p)
    cur = sc("1", conf=SEC)
    rest = sc("2")
    listed = sc("3", away_team=PITT, listed=[PITT])
    ranked = sc("4", home_rank=10)
    conf2 = sc("5", conf=SEC)
    assert (cur.tier, rest.tier, listed.tier, ranked.tier, conf2.tier) == (2, 3, 0, 1, 2)
    ps = lambda ids: {e: PlayState(e in ids, e == "1") for e in ("1", "2", "3", "4", "5")}
    d = Decider(p)
    d.step(t0, [cur, rest])
    dec = d.step(t0 + timedelta(seconds=200), [cur, rest], ps({"2"}))
    assert dec.reason != "hop" and dec.pick.event_id == "1"                              # only "everyone else" is in play
    for winner, others in (("3", [listed]), ("4", [ranked]), ("5", [conf2])):
        d = Decider(p)
        d.step(t0, [cur, *others, rest])
        dec = d.step(t0 + timedelta(seconds=200), [cur, *others, rest], ps({winner, "2"}))
        assert dec.reason == "hop" and dec.pick.event_id == winner


# -- only_listed: the filter ----------------------------------------------------------------------------------------------
ONLY = conf_params("SEC", ONLY_LISTED)


def test_only_listed_hides_everyone_else_while_a_holder_exists():
    docket, gs = example()
    assert order(docket, gs, ONLY) == ["2"]
    docket, gs = example(b_over=dict(home_score=45, away_score=10, home_wp=0.995))
    assert order(docket, gs, ONLY) == ["2"]                                   # decided, still live, still held
    docket, gs = example()
    assert order(docket, gs[:1], ONLY) == ["1"]                                # A alone: the fallback


def test_only_listed_a_listed_team_holds_too_and_a_holder_needs_a_channel():
    docket, gs = example()
    docket["1"] = make_channel("1", home_team="Ohio", away_team=PITT)
    assert order(docket, gs, ONLY, [PITT]) == ["1", "2"] or order(docket, gs, ONLY, [PITT]) == ["2", "1"]
    docket.pop("2")                                                           # B has no channel: it holds nothing
    assert order(docket, gs, ONLY) == ["1"]


def test_only_listed_a_game_at_its_stop_holds_nothing_so_the_others_are_ranked_again():
    docket, gs = example()
    b = replace(gs[1], status_type_id="23", period=2, clock_s=0.0)
    assert b.halftime
    assert order(docket, [gs[0], b], ONLY) == ["2", "1"]                       # B first, A back in the list
    assert order(docket, [gs[0], replace(b, status_type_id="2")], ONLY) == ["2"]


def test_the_other_preferences_do_not_filter():
    docket, gs = example()
    for pref in (PREFER_CONFERENCE, PREFER_CLOSE_GAME):
        assert len(order(docket, gs, conf_params("SEC", pref))) == 2


# -- the runner ---------------------------------------------------------------------------------------------------------
def sided(g, home_conf, away_conf):
    return replace(g, home=replace(g.home, conference_id=home_conf), away=replace(g.away, conference_id=away_conf))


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
                 "home_team": "Ohio", "away_team": "Akron", "channel_name": "A"},
                {"event_id": "2", "league": "college-football", "dispatcharr_channel_id": 1002, "tvg_id": "t2",
                 "home_team": "Auburn", "away_team": "Vanderbilt", "channel_name": "B"}]


def make_runner(tmp_path, espn, params):
    listed = tmp_path / "listed.txt"
    listed.write_text("Nobody\n")
    return Runner(espn=espn, teamarr=FakeTeamarr(), dispatcharr=None, discord_http=None, webhook="",
                  log=JsonlLog(tmp_path / "log.jsonl"), params=params, listed_path=listed, channel_id=None, dry_run=True,
                  cycle_s=60, delay_s=0, docket_refresh_s=600, rankings_refresh_s=21600, tz=ZoneInfo("America/New_York"))


def cycles(tmp_path):
    return [x for x in lines(tmp_path / "log.jsonl") if x["event"] == "cycle"]


def test_only_listed_halftime_sequence_through_the_runner(tmp_path, t0):
    espn = FakeEspn()
    r = make_runner(tmp_path, espn, ONLY)
    def a_game(n):   # the unlisted game A, always in play (a new play each cycle)
        return make_game("1", period=4, clock_s=300.0, home_wp=0.5, last_play_id=f"a{n}", last_play_type="Rush")
    def b_game(n, stop=False):
        g = make_game("2", period=2, clock_s=0.0 if stop else 450.0, home_score=17, away_score=10, home_wp=0.75,
                      status_type_id="23" if stop else "2", last_play_id=f"b{n}",
                      last_play_type="End of Half" if stop else "Rush")      # at the stop the last play is the break play
        return sided(g, SEC, SEC)
    # 1: B is live, A is hidden; the changer goes to B
    espn.games = [sided(a_game(1), "15", "15"), b_game(1)]
    r.cycle(t0)
    c = cycles(tmp_path)[-1]
    assert c["pick"]["event_id"] == "2" and c["candidates"] == 1 and c["reason"] == "initial"
    # 2: B reaches its stop; A is ranked again and the halftime hop takes it
    espn.games = [sided(a_game(2), "15", "15"), b_game(2, stop=True)]
    r.cycle(t0 + timedelta(seconds=60))
    c = cycles(tmp_path)[-1]
    assert c["candidates"] == 2 and c["reason"] == "hop_halftime" and c["pick"]["event_id"] == "1"
    # 3: B's status moves on: A leaves the ranking and the changer is back on B
    espn.games = [sided(a_game(3), "15", "15"), b_game(3)]
    r.cycle(t0 + timedelta(seconds=120))
    c = cycles(tmp_path)[-1]
    assert c["candidates"] == 1 and c["pick"]["event_id"] == "2" and c["switched"] and c["previous"] == "1"
    assert r.decider.current == "2"


def test_a_fallback_game_is_cut_at_once_when_a_listed_game_goes_live(tmp_path, t0):
    espn = FakeEspn()
    r = make_runner(tmp_path, espn, ONLY)
    a = sided(make_game("1", period=4, clock_s=300.0, home_wp=0.5, last_play_id="a"), "15", "15")
    espn.games = [a]
    r.cycle(t0)
    assert cycles(tmp_path)[-1]["pick"]["event_id"] == "1"
    b = sided(make_game("2", period=1, clock_s=800.0, home_wp=0.5, last_play_id="b"), SEC, SEC)
    espn.games = [a, b]
    r.cycle(t0 + timedelta(seconds=60))                                       # well inside the dwell
    c = cycles(tmp_path)[-1]
    assert c["reason"] == "current_gone" and c["pick"]["event_id"] == "2" and c["switched"]


def upset_game(eid, **kw):
    return make_game(eid, period=3, clock_s=600.0, home_score=7, away_score=10, home_rank=3, home_wp=0.4, **kw)


def test_a_hidden_game_raises_no_upset_alert(tmp_path, t0):
    espn = FakeEspn()
    r = make_runner(tmp_path, espn, ONLY)
    b = sided(make_game("2", period=2, clock_s=450.0, home_wp=0.75), SEC, SEC)
    a = sided(upset_game("1"), "15", "15")
    espn.games = [a, b]
    r.cycle(t0)
    assert not [x for x in lines(tmp_path / "log.jsonl") if x["event"] == "upset_alert"]
    # B ends: A is the fallback and the alert fires
    espn.games = [a]
    r.cycle(t0 + timedelta(seconds=60))
    assert [x["event_id"] for x in lines(tmp_path / "log.jsonl") if x["event"] == "upset_alert"] == ["1"]


def test_conference_ids_missing_is_logged_once(tmp_path, t0):
    espn = FakeEspn()
    r = make_runner(tmp_path, espn, conf_params("SEC"))
    espn.games = [make_game("1", home_wp=0.5), make_game("2", home_wp=0.5)]       # live, no conference id anywhere
    for n in range(3):
        r.cycle(t0 + timedelta(seconds=60 * n))
    missing = [x for x in lines(tmp_path / "log.jsonl") if x["event"] == "conference_ids_missing"]
    assert len(missing) == 1 and missing[0]["live"] == 2


def test_conference_ids_missing_not_logged_when_some_carry_one_or_nothing_is_live_or_feature_off(tmp_path, t0):
    espn = FakeEspn()
    r = make_runner(tmp_path, espn, conf_params("SEC"))
    espn.games = [make_game("1", home_wp=0.5), sided(make_game("2", home_wp=0.5), "15", "15")]
    r.cycle(t0)
    espn.games = [make_game("1", state="pre")]
    r.cycle(t0 + timedelta(seconds=60))
    r2 = make_runner(tmp_path, espn, Params())
    espn.games = [make_game("1", home_wp=0.5)]
    r2.cycle(t0)
    assert not [x for x in lines(tmp_path / "log.jsonl") if x["event"] == "conference_ids_missing"]


def test_default_cycle_values_are_unchanged_with_nothing_listed(tmp_path, t0):
    espn = FakeEspn()
    r = make_runner(tmp_path, espn, Params())
    espn.games = [sided(make_game("1", home_wp=0.5), SEC, SEC), make_game("2", home_wp=0.5)]
    r.cycle(t0)
    c = cycles(tmp_path)[-1]
    assert c["pick"]["tier"] == 2 + 0 and c["pick"]["tier_word"] == "other" and c["candidates"] == 2
    assert c["pick"]["inputs"]["listed_conference_teams"] == 0


def test_hockey_ranking_is_the_same_with_the_conference_settings_ignored(tmp_path):
    p = configure_params(NHL, {"LISTED_CONFERENCES": "major", "CONFERENCE_PREFERENCE": "only_listed"}, JsonlLog(tmp_path / "l"))
    docket, gs = example()
    gs = [sided(g, SEC, SEC) for g in gs]
    assert order(docket, gs, p) == order(docket, gs, NHL.params) == ["1", "2"]
    assert [s.tier for s in rank_candidates(gs, docket, [], {}, p)] == [s.tier for s in rank_candidates(gs, docket, [], {}, NHL.params)]


# -- a pin overrides the only_listed filter -------------------------------------------------------------------------------
def test_rank_candidates_keeps_the_named_games_the_filter_would_drop():
    docket, gs = example()
    assert order(docket, gs, ONLY) == ["2"]
    got = [s.event_id for s in rank_candidates(gs, docket, [], {}, ONLY, keep={"1"})]
    assert sorted(got) == ["1", "2"]
    assert [s.event_id for s in rank_candidates(gs, docket, [], {}, ONLY, keep={"9"})] == ["2"]      # not a game in play: no effect


def test_a_pinned_game_the_filter_would_drop_is_taken(tmp_path, t0):
    espn = FakeEspn()
    r = make_runner(tmp_path, espn, ONLY)
    a = sided(make_game("1", period=4, clock_s=300.0, home_wp=0.5, last_play_id="a"), "15", "15")
    b = sided(make_game("2", period=2, clock_s=450.0, home_wp=0.75, last_play_id="b"), SEC, SEC)
    espn.games = [a, b]
    r.cycle(t0)
    assert cycles(tmp_path)[-1]["pick"]["event_id"] == "2" and cycles(tmp_path)[-1]["candidates"] == 1
    r.pin("1", 30)
    r.cycle(t0 + timedelta(seconds=60))
    c = cycles(tmp_path)[-1]
    assert c["pick"]["event_id"] == "1" and c["reason"] == "pinned" and c["candidates"] == 2
    r.unpin()
    r.cycle(t0 + timedelta(seconds=120))
    assert cycles(tmp_path)[-1]["candidates"] == 1                              # the filter is back


# -- settings that are ignored are not validated ------------------------------------------------------------------------
@pytest.mark.parametrize("sport,env", [(NHL, {}), (NCAAF, {"PREFERENCE_ORDER": "none"}), (NCAAF, {"TEAM_WEIGHTING": "0"})])
def test_a_typo_in_an_ignored_conference_setting_does_not_stop_start_up(tmp_path, sport, env):
    path = tmp_path / "l.jsonl"
    bad = {"LISTED_CONFERENCES": "Big10", "CONFERENCE_PREFERENCE": "everything", "CONFERENCE_HEAD_START": "-1", **env}
    p = configure_params(sport, bad, JsonlLog(path))
    assert p.conferences == () and not p.conference_level
    cc = [x for x in lines(path) if x["event"] == "conference_config"]
    assert len(cc) == 1 and cc[0]["in_effect"] is False and "ignored" in cc[0]["reason"]
    assert cc[0]["conferences"] == []


def test_a_typo_still_stops_start_up_where_the_settings_are_in_effect(tmp_path):
    with pytest.raises(ValueError, match="Big10"):
        configure_params(NCAAF, {"LISTED_CONFERENCES": "Big10"}, JsonlLog(tmp_path / "l.jsonl"))
    with pytest.raises(ValueError):
        configure_params(NCAAF, {"LISTED_CONFERENCES": "SEC", "CONFERENCE_PREFERENCE": "x"}, JsonlLog(tmp_path / "l.jsonl"))


def test_main_for_hockey_starts_with_a_typo_in_the_ignored_setting(monkeypatch, tmp_path):
    import whiparound.runner as runner_mod
    monkeypatch.setenv("LOG_PATH", str(tmp_path / "x.jsonl"))
    monkeypatch.setenv("SPORT", "nhl")
    monkeypatch.setenv("LISTED_CONFERENCES", "Big10")
    monkeypatch.setenv("DRY_RUN", "1")
    class Stop(Exception):
        pass
    def boom(*a, **k):
        raise Stop
    monkeypatch.setattr(runner_mod, "Runner", boom)      # get past start-up validation, then stop before any network client is used
    with pytest.raises(Stop):
        main()
