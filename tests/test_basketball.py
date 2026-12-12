"""The three basketball profiles (nba, ncaam, ncaaw): values, the clocks, the shield by time left, decided / lock-in / upset
at each sport's numbers, break signals, USE_RANKS, CHANNEL_CHANGES=fewer, the event note, and the real ESPN samples.
Every number asserted is a starting guess from the brief, not a measured result."""
import json
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from conftest import make_channel, make_game
from sim import Sim, configured, MemLog, row
from whiparound.breaks import is_break_signal
from whiparound.decider import Decider
from whiparound.espn import parse_scoreboard
from whiparound.leverage import (Params, decided, late_close, params_dict, progress, score, seconds_remaining, tier,
                                 upset)
from whiparound.runner import configure_params, parse_use_ranks
from whiparound.sport import NBA, NCAAF, NCAAM, NCAAW, NHL, SPORTS, get_sport

FIX = Path(__file__).parent / "fixtures" / "basketball"
ALL = (NBA, NCAAM, NCAAW)


def bb(sport, **kw):
    """A live basketball game under the sport's own rules (no win probability unless given)."""
    kw.setdefault("home_wp", None)
    return replace(make_game(**kw), rules=sport.rules)


def sub(tmp_path, name):
    d = tmp_path / name
    d.mkdir()
    return d


def load(name):
    return json.loads((FIX / name).read_text())


# -- the profiles -----------------------------------------------------------------------------------------------------
def test_get_sport_names_and_unknown_still_raises():
    assert get_sport("nba") is NBA and get_sport(" NCAAM ") is NCAAM and get_sport("ncaaw") is NCAAW
    assert get_sport(None) is NCAAF and get_sport("nhl") is NHL
    assert list(SPORTS) == ["ncaaf", "nhl", "nba", "ncaam", "ncaaw"]
    with pytest.raises(ValueError):
        get_sport("mlb")


@pytest.mark.parametrize("sport,values", [
    (NBA, dict(key="nba", title="NBA CHANGER", channel_word="NBA", scoreboard_params={}, rankings_path=None,
               teamarr_league="nba", period_s=720.0, regulation_periods=4, period_label="Q",
               log_name="nba-changer.jsonl", logo_file="assets/logo-nba.png", has_conferences=False,
               scoreboard_path="/apis/site/v2/sports/basketball/nba/scoreboard",
               standings_url="https://site.web.api.espn.com/apis/v2/sports/basketball/nba/standings")),
    (NCAAM, dict(key="ncaam", title="NCAAM CHANGER", channel_word="NCAAM", scoreboard_params={"groups": "50", "limit": "400"},
                 rankings_path="/apis/site/v2/sports/basketball/mens-college-basketball/rankings",
                 teamarr_league="mens-college-basketball", period_s=1200.0, regulation_periods=2, period_label="H",
                 log_name="ncaam-changer.jsonl", logo_file="assets/logo-ncaam.png", has_conferences=True,
                 scoreboard_path="/apis/site/v2/sports/basketball/mens-college-basketball/scoreboard",
                 standings_url=None)),
    (NCAAW, dict(key="ncaaw", title="NCAAW CHANGER", channel_word="NCAAW", scoreboard_params={"groups": "50", "limit": "400"},
                 rankings_path="/apis/site/v2/sports/basketball/womens-college-basketball/rankings",
                 teamarr_league="womens-college-basketball", period_s=600.0, regulation_periods=4, period_label="Q",
                 log_name="ncaaw-changer.jsonl", logo_file="assets/logo-ncaaw.png", has_conferences=True,
                 scoreboard_path="/apis/site/v2/sports/basketball/womens-college-basketball/scoreboard",
                 standings_url=None)),
])
def test_profile_values(sport, values):
    for name, want in values.items():
        assert getattr(sport, name) == want, name
    assert sport.scoreboard_days_back == 1
    assert (sport.break_status_id, sport.break_midgame) == ("23", True)
    assert sport.end_plays == frozenset({"End Period", "End Game"})
    assert sport.read_notes and not sport.score_is_break_signal
    assert sport.rules.read_notes and sport.rules.period_s == sport.period_s


@pytest.mark.parametrize("sport,want", [
    (NBA, dict(lock_in_margin=5, shield_period=4, shield_margin=5, upset_period=3, upset_rank_gap=6, top_rank=6,
               both_ranked_rank=3, ranked_needs_both=True)),
    (NCAAM, dict(lock_in_margin=6, shield_period=2, shield_margin=6, upset_period=2, upset_rank_gap=10, top_rank=25,
                 both_ranked_rank=25, ranked_needs_both=False)),
    (NCAAW, dict(lock_in_margin=6, shield_period=4, shield_margin=6, upset_period=3, upset_rank_gap=10, top_rank=25,
                 both_ranked_rank=25, ranked_needs_both=False)),
])
def test_starting_numbers(sport, want):
    p = sport.params
    for name, value in want.items():
        assert getattr(p, name) == value, name
    assert (p.decided_wp, p.decided_margin_any, p.decided_margin_late, p.decided_late_s) == (0.97, 30, 15, 300.0)
    assert (p.lock_in_s, p.shield_late_s) == (120.0, 300.0)
    assert p.hop_break_types == ("Timeout", "End Period", "End Game")
    assert p.hop_after_by_signal == {"halftime": 0.0}
    assert p.wp_model == "none" and p.team_weighting
    assert p.fewer_keep_period == (2 if sport is NCAAM else 3)
    assert (p.dwell_s, p.keep_listed_until_period) == (600.0, 0)   # CHANNEL_CHANGES=normal


def test_use_ranks_default_is_off_for_the_nba_only():
    assert [s.use_ranks_default for s in (NCAAF, NHL, NBA, NCAAM, NCAAW)] == [True, True, False, True, True]


def test_the_nba_profile_params_themselves_have_ranks_off():
    assert NBA.params.use_ranks is False and NCAAM.params.use_ranks and NCAAW.params.use_ranks


def test_football_and_hockey_keep_their_defaults():
    for sport in (NCAAF, NHL):
        p = sport.params
        assert p.shield_late_s == 0.0 and p.fewer_keep_period == 3
        assert sport.score_is_break_signal and not sport.read_notes and sport.use_ranks_default
    assert NCAAF.rules == make_game().rules and not NHL.rules.read_notes
    assert params_dict(NCAAF.params)["shield_late_s"] == 0.0


# -- the clocks -------------------------------------------------------------------------------------------------------
def test_mens_two_halves_of_1200():
    g = lambda **kw: bb(NCAAM, **kw)  # noqa: E731
    assert (progress(g(period=1, clock_s=1200.0)), seconds_remaining(g(period=1, clock_s=1200.0))) == (0.0, 2400.0)
    assert progress(g(period=1, clock_s=600.0)) == pytest.approx(0.25)
    assert seconds_remaining(g(period=1, clock_s=600.0)) == 1800.0
    half = g(period=1, clock_s=0.0, status_type_id="23")
    assert half.halftime and progress(half) == 0.5 and seconds_remaining(half) == 1200.0
    assert progress(g(period=2, clock_s=300.0)) == pytest.approx(0.875)
    assert seconds_remaining(g(period=2, clock_s=300.0)) == 300.0
    ot = g(period=3, clock_s=200.0)
    assert ot.overtime and progress(ot) == 1.0 and seconds_remaining(ot) == 0.0


@pytest.mark.parametrize("sport,period_s", [(NCAAW, 600.0), (NBA, 720.0)])
def test_four_quarters(sport, period_s):
    g = lambda **kw: bb(sport, **kw)  # noqa: E731
    assert progress(g(period=1, clock_s=period_s)) == 0.0
    assert seconds_remaining(g(period=1, clock_s=period_s)) == 4 * period_s
    assert progress(g(period=3, clock_s=period_s / 2)) == pytest.approx(0.625)
    assert seconds_remaining(g(period=3, clock_s=period_s / 2)) == pytest.approx(1.5 * period_s)
    assert progress(g(period=4, clock_s=0.0)) == pytest.approx(1.0)
    half = g(period=2, clock_s=0.0, status_type_id="23")
    assert half.halftime and progress(half) == 0.5 and seconds_remaining(half) == 2 * period_s
    ot = g(period=5, clock_s=100.0)
    assert ot.overtime and progress(ot) == 1.0 and seconds_remaining(ot) == 0.0


@pytest.mark.parametrize("sport", [NCAAW, NBA])
def test_status_22_between_quarters_is_not_the_scheduled_stop(sport):
    end_q1 = bb(sport, period=1, clock_s=0.0, status_type_id="22")
    assert not end_q1.halftime
    assert progress(end_q1) == pytest.approx(0.25) and seconds_remaining(end_q1) == 3 * sport.period_s
    end_q3 = bb(sport, period=3, clock_s=0.0, status_type_id="22")
    assert not end_q3.halftime and progress(end_q3) == pytest.approx(0.75)


# -- the shield by time left --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("sport,period,margin", [(NBA, 4, 5), (NCAAM, 2, 6), (NCAAW, 4, 6)])
def test_shield_needs_the_last_300_seconds(sport, period, margin):
    p = sport.params
    at = lambda clock, ahead=margin: late_close(  # noqa: E731
        bb(sport, period=period, clock_s=clock, home_score=50 + ahead, away_score=50), 0, p, True)
    assert at(300.0) and at(10.0)                    # inside the last 300 s, the edge included
    assert not at(300.5) and not at(600.0)           # outside
    assert not at(120.0, margin + 1)                 # a point past the margin edge
    assert at(120.0, margin)                         # the margin edge itself
    assert not late_close(bb(sport, period=period, clock_s=120.0, status_type_id="23"), 0, p, True)   # halftime
    assert not late_close(bb(sport, period=period - 1, clock_s=100.0), 0, p, True)                    # an earlier period
    ot = bb(sport, period=sport.regulation_periods + 1, clock_s=240.0, home_score=50, away_score=50)
    assert late_close(ot, 0, p, True)                                                                  # overtime: always
    assert not late_close(bb(sport, period=period, clock_s=100.0, state="post"), 0, p, True)
    assert not late_close(bb(sport, period=period, clock_s=100.0), 0, p, False)                       # not eligible


def test_shield_late_s_zero_is_the_period_test_alone():
    p = replace(NBA.params, shield_late_s=0.0)
    assert late_close(bb(NBA, period=4, clock_s=700.0, home_score=52, away_score=50), 0, p, True)
    assert not late_close(bb(NBA, period=4, clock_s=700.0, home_score=52, away_score=50), 0, NBA.params, True)
    # football and hockey never set it
    q4 = make_game(period=4, clock_s=800.0, home_score=21, away_score=20)
    assert late_close(q4, 0, NCAAF.params, True)
    third = replace(make_game(period=3, clock_s=1100.0, home_score=2, away_score=2), rules=NHL.rules)
    assert late_close(third, 0, NHL.params, True)


# -- decided, lock-in, upset -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("sport,period", [(NBA, 4), (NCAAM, 2), (NCAAW, 4)])
def test_decided_edges(sport, period):
    p = sport.params
    mk = lambda margin, clock, wp=0.5: bb(sport, period=period, clock_s=clock, home_score=50 + margin,  # noqa: E731
                                          away_score=50, home_wp=wp)
    assert decided(mk(0, 200.0, 0.97), p) and not decided(mk(0, 200.0, 0.969), p)          # win probability
    assert decided(mk(0, 200.0, 0.03), p)                                                  # the away side leads
    assert decided(mk(30, 600.0), p) and not decided(mk(29, 600.0), p)                    # margin at any time
    assert decided(mk(15, 299.0), p) and not decided(mk(14, 299.0), p)                    # margin late
    assert not decided(mk(15, 300.0), p) and not decided(mk(15, 600.0), p)                # 300 s is not "under" 300 s


@pytest.mark.parametrize("sport,period,margin", [(NBA, 4, 5), (NCAAM, 2, 6), (NCAAW, 4, 6)])
def test_lock_in_edges(sport, period, margin, t0):
    p = sport.params
    ch = make_channel("1")

    def scored(eid, **kw):
        return score(bb(sport, **{"event_id": eid, **kw}), make_channel(eid), [], {}, p)

    def held(clock, ahead):
        d = Decider(p)
        d.step(t0, [scored("1", period=period, clock_s=500.0, home_wp=0.5)])
        cur = scored("1", period=period, clock_s=clock, home_score=50 + ahead, away_score=50, home_wp=0.55)
        better = scored("2", period=sport.regulation_periods + 1, clock_s=0.0, home_wp=0.5)
        assert better.leverage - cur.leverage >= 0.15
        dec = d.step(t0 + timedelta(seconds=900), [better, cur])
        return dec.reason == "lock_in" and not dec.switched
    assert ch.event_id == "1"
    assert held(119.0, margin) and not held(119.0, margin + 1) and not held(120.0, margin)


@pytest.mark.parametrize("sport,period,gap,top", [(NBA, 3, 6, 3), (NCAAM, 2, 10, 5), (NCAAW, 3, 10, 5)])
def test_upset_edges(sport, period, gap, top):
    p = replace(sport.params, use_ranks=True)
    # the favourite (home "h") trails by two
    mk = lambda per=period, **kw: bb(sport, period=per, clock_s=300.0, home_score=48, away_score=50,  # noqa: E731
                                     home_id="h", away_id="a", **kw)
    assert upset(mk(), {"h": top, "a": top + gap}, p)
    assert not upset(mk(), {"h": top, "a": top + gap - 1}, p)                  # one spot short of the gap
    assert upset(mk(), {"h": top}, p)                                          # the other side unranked
    assert not upset(mk(per=period - 1), {"h": top, "a": top + gap}, p)        # an earlier period
    assert not upset(mk(status_type_id="23"), {"h": top, "a": top + gap}, p)  # at halftime
    assert not upset(bb(sport, period=period, home_score=51, away_score=50, home_id="h", away_id="a"),
                     {"h": top, "a": top + gap}, p)                           # the favourite leads
    assert not upset(mk(), {"h": p.top_rank + 1}, p)                          # not a favourite at all


def test_nba_ranked_tier_needs_both_teams_in_the_top_six_when_ranks_are_on():
    on = replace(NBA.params, use_ranks=True)
    off = NBA.params
    ch = make_channel("1")
    g = bb(NBA, period=2, clock_s=300.0, home_score=50, away_score=50, home_id="h", away_id="a", home_wp=0.5)
    both, one = {"h": 6, "a": 1}, {"h": 6, "a": 7}
    assert tier(g, ch, [], both, on) == 1 and tier(g, ch, [], one, on) == 2       # level 0 is a listed team: ranked, then "other"
    assert on.tier_word(1) == "ranked" and on.tier_word(2) == "other"
    assert tier(g, ch, [], both, off) == 2                                          # off: nothing is ranked
    bonus = lambda ranks: score(g, ch, [], ranks, on).leverage  # noqa: E731   # the both-ranked bonus needs both at seed 3 or better
    assert bonus({"h": 3, "a": 2}) > bonus(both) == bonus(one)


# -- USE_RANKS ---------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("raw,default,want", [(None, True, True), (None, False, False), ("", False, False),
                                              ("  ", True, True), ("0", True, False), ("0", False, False),
                                              ("1", False, True), ("1", True, True), (" 1 ", False, True)])
def test_parse_use_ranks(raw, default, want):
    assert parse_use_ranks(raw, default) is want


@pytest.mark.parametrize("env,nba,ncaam,ncaaw,ncaaf,nhl", [
    ({}, False, True, True, True, True),
    ({"USE_RANKS": "0"}, False, False, False, False, False),
    ({"USE_RANKS": "1"}, True, True, True, True, True),
])
def test_use_ranks_per_sport_through_configure_params(env, nba, ncaam, ncaaw, ncaaf, nhl):
    got = [configure_params(s, env, MemLog()).use_ranks for s in (NBA, NCAAM, NCAAW, NCAAF, NHL)]
    assert got == [nba, ncaam, ncaaw, ncaaf, nhl]


# -- a basket is not a break ----------------------------------------------------------------------------------------------
def test_a_made_basket_does_not_arm_a_break_but_football_still_does():
    before = bb(NBA, period=2, clock_s=400.0, home_score=50, away_score=50, last_play_type="Jump Shot")
    after = replace(before, home=replace(before.home, score=52), last_play_type="Made Layup")
    assert is_break_signal(before, after, NBA.end_plays, score_signal=NBA.score_is_break_signal) is None
    assert is_break_signal(before, after, NBA.end_plays) == "score"
    foot = make_game(period=2)
    foot_after = replace(foot, home=replace(foot.home, score=28))
    assert is_break_signal(foot, foot_after, NCAAF.end_plays, score_signal=NCAAF.score_is_break_signal) == "score"


@pytest.mark.parametrize("sport,play", [(NCAAM, "OfficialTVTimeOut"), (NCAAM, "ShortTimeOut"), (NCAAW, "RegularTimeOut"),
                                        (NBA, "Full Timeout")])
def test_every_timeout_spelling_arms_a_break(sport, play):
    cur = bb(sport, period=2, clock_s=400.0, last_play_type=play)
    assert is_break_signal(cur, cur, sport.end_plays, score_signal=False) == "timeout"
    assert any(t.lower() in play.lower() for t in sport.params.hop_break_types)


@pytest.mark.parametrize("sport", ALL)
def test_end_plays_halftime_and_the_period_change_still_signal(sport):
    cur = bb(sport, period=1, clock_s=0.0, last_play_type="End Period")
    assert is_break_signal(cur, cur, sport.end_plays, score_signal=False) == "end_period"
    over = replace(cur, last_play_type="End Game")
    assert is_break_signal(over, over, sport.end_plays, score_signal=False) == "end_period"
    half = bb(sport, period=1, clock_s=0.0, status_type_id="23", last_play_type="Jump Shot")
    assert is_break_signal(half, half, sport.end_plays, score_signal=False) == "halftime"
    nxt = replace(cur, period=2, last_play_type="Jump Shot")
    assert is_break_signal(replace(cur, last_play_type="Jump Shot"), nxt, sport.end_plays, score_signal=False) == "period_end"
    assert is_break_signal(cur, replace(cur, last_play_type="Jump Shot"), sport.end_plays, score_signal=False) is None


def _bball(eid, at, sport, *, home=50, away=50, play="JumpShot", period=1, clock=600.0, **kw):
    kw.setdefault("home_wp", 0.5)
    return replace(make_game(eid, period=period, clock_s=clock, home_score=home, away_score=away, last_play_type=play,
                             last_play_id=f"{eid}-{at}", **kw), rules=sport.rules)


def test_through_the_runner_a_basket_does_not_arm_and_a_timeout_does(tmp_path):
    rows = [row("1", "Home", "Away", league="mens-college-basketball")]
    sim = Sim(tmp_path, configured(sport=NCAAM), rows=rows, listed=("Away",), sport=NCAAM)
    sim.cycle(0, [_bball("1", 0, NCAAM)])
    sim.cycle(20, [_bball("1", 20, NCAAM, home=52)])                 # a basket
    assert sim.cycles()[-1]["breaks"]["armed"] is False
    sim.cycle(40, [_bball("1", 40, NCAAM, home=52, play="OfficialTVTimeOut")])
    last = sim.cycles()[-1]["breaks"]
    assert last["armed"] is True and last["armed_reason"] == "timeout"
    # the same basket under football's rules arms a break
    foot = Sim(sub(tmp_path, "f"), configured(), rows=[row("1", "Home", "Away")], listed=("Away",))
    foot.cycle(0, [make_game("1", period=2, clock_s=400.0, last_play_id="a", last_play_type="Rush")])
    foot.cycle(20, [make_game("1", period=2, clock_s=400.0, home_score=28, last_play_id="b", last_play_type="Rush")])
    assert foot.cycles()[-1]["breaks"]["armed_reason"] == "score"


# -- CHANNEL_CHANGES=fewer ---------------------------------------------------------------------------------------------
def _fewer(tmp_path, sport, league, channel, period, status="2"):
    sim = Sim(tmp_path, configured(channel=channel, sport=sport), rows=[row("1", "Home", "Away", league=league)],
              listed=("Away",), sport=sport)
    g = bb(sport, event_id="1", period=period, clock_s=600.0, home_score=52, away_score=50, home_wp=0.99,
           status_type_id=status, last_play_id="p1", last_play_type="JumpShot")
    sim.cycle(0, [g])
    return sim.cycles()[-1]["pick"]


def test_fewer_on_ncaam_keeps_a_listed_game_in_the_first_half_only(tmp_path):
    league = "mens-college-basketball"
    first = _fewer(sub(tmp_path, "a"), NCAAM, league, "fewer", 1)
    second = _fewer(sub(tmp_path, "b"), NCAAM, league, "fewer", 2)
    normal = _fewer(sub(tmp_path, "c"), NCAAM, league, "normal", 1)
    assert first["decided"] is False and first["tier_word"] == "listed team"
    assert second["decided"] is True and second["tier_word"] == "other"
    assert normal["decided"] is True


def test_fewer_on_ncaaw_and_nba_keeps_through_the_second_quarter_and_not_the_third(tmp_path):
    for sport, league in ((NCAAW, "womens-college-basketball"), (NBA, "nba")):
        out = {}
        for period in (2, 3):
            out[period] = _fewer(sub(tmp_path, f"{sport.key}{period}"), sport, league, "fewer", period)["decided"]
        assert out == {2: False, 3: True}, sport.key


def test_fewer_on_football_and_hockey_is_still_period_three():
    for sport in (NCAAF, NHL):
        assert configure_params(sport, {"CHANNEL_CHANGES": "fewer"}, MemLog()).keep_listed_until_period == 3
    assert configure_params(NCAAM, {"CHANNEL_CHANGES": "fewer"}, MemLog()).keep_listed_until_period == 2
    assert configure_params(NBA, {"CHANNEL_CHANGES": "fewer"}, MemLog()).keep_listed_until_period == 3
    assert configure_params(NCAAM, {}, MemLog()).keep_listed_until_period == 0


# -- the note ---------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name,notes", [
    ("nba_cup_group_20261120.json", {"NBA Cup - Group Play"}),
    ("nba_cup_quarterfinal_20261205.json", {"NBA Cup - Quarterfinals"}),
    ("nba_cup_championship_live.json", {"NBA Cup Championship"}),
    ("nba_playin_20260415.json", {"NBA Play-In - East - 7th Place vs 8th Place",
                                  "NBA Play-In - West - 9th Place vs 10th Place"}),
])
def test_the_note_is_parsed_from_the_nba_samples_and_not_for_football(name, notes):
    data = load(name)
    assert {g.note for g in parse_scoreboard(data, NBA.rules)} == notes
    assert {g.note for g in parse_scoreboard(data, NCAAF.rules)} == {None}
    assert {g.note for g in parse_scoreboard(data)} == {None}


def test_a_game_with_no_notes_has_no_note():
    assert {g.note for g in parse_scoreboard(load("nba_regular_20261202.json"), NBA.rules)} == {None}
    assert {g.note for g in parse_scoreboard({"events": [{"id": "1", "competitions": [{"notes": [{}, {"headline": " "}],
        "competitors": [{"homeAway": "home", "team": {"id": "1"}}, {"homeAway": "away", "team": {"id": "2"}}]}]}]},
        NBA.rules)} == {None}


def test_the_note_reaches_the_post_and_the_pick_inputs_and_is_absent_without_one(tmp_path, monkeypatch):
    posts = []
    monkeypatch.setattr("whiparound.runner.discord_post", lambda http, hook, text: posts.append(text))
    live = parse_scoreboard(load("nba_cup_championship_live.json"), NBA.rules)[0]
    rows = [row(live.event_id, "Boston Celtics", "San Antonio Spurs", league="nba")]
    sim = Sim(sub(tmp_path, "a"), configured(sport=NBA), rows=rows, listed=(), sport=NBA)
    sim.runner.webhook = "hook"
    sim.cycle(0, [live])
    pick = sim.cycles()[-1]["pick"]
    assert pick["inputs"]["note"] == "NBA Cup Championship"
    assert posts and posts[-1].startswith("→ SA VS BOS") and " [NBA Cup Championship]" in posts[-1]
    assert posts[-1].endswith(" [NBA Cup Championship] [dry run]")
    # no note: the key is absent and the post is as before
    plain = replace(live, note=None)
    sim2 = Sim(sub(tmp_path, "b"), configured(sport=NBA), rows=rows, listed=(), sport=NBA)
    sim2.runner.webhook = "hook"
    sim2.cycle(0, [plain])
    assert "note" not in sim2.cycles()[-1]["pick"]["inputs"]
    assert posts[-1].endswith(" [dry run]") and "[NBA Cup" not in posts[-1]
    # football: never parsed, never present
    foot = make_game("1", period=2, last_play_id="x")
    assert foot.note is None and "note" not in score(foot, make_channel("1"), [], {}, NCAAF.params).inputs


# -- NBA without ranks makes no standings call ---------------------------------------------------------------------------
class CountingStandings:
    def __init__(self):
        self.calls = 0

    def standings(self):
        self.calls += 1
        from whiparound.standings import parse_standings
        return parse_standings(load("nba_standings.json"))


def test_nba_default_never_fetches_standings_and_use_ranks_1_does(tmp_path):
    rows = [row("1", "Home", "Away", league="nba")]
    off = Sim(sub(tmp_path, "a"), configured(sport=NBA), rows=rows, listed=(), sport=NBA)
    off.runner.standings = standings = CountingStandings()
    off.cycle(0, [_bball("1", 0, NBA)])
    off.runner.refresh_rankings(off.runner.ranks_at + timedelta(days=1))
    assert standings.calls == 0 and off.runner.ranks == {}
    assert not [r for r in off.log.records if r["event"] in ("rankings", "espn_error")]
    on = Sim(sub(tmp_path, "b"), configured(sport=NBA, USE_RANKS="1"), rows=rows, listed=(), sport=NBA)
    on.runner.standings = standings = CountingStandings()
    on.cycle(0, [_bball("1", 0, NBA)])
    assert standings.calls == 1
    seeds = on.runner.ranks
    assert seeds and min(seeds.values()) == 1 and max(seeds.values()) <= 15
    rk = [r for r in on.log.records if r["event"] == "rankings"][0]
    assert rk["source"] == "standings" and rk["ranked"] == sum(1 for v in seeds.values() if v <= 6)


# -- the real samples --------------------------------------------------------------------------------------------------------
SCOREBOARDS = [
    (NBA, ["nba_cup_championship_live.json", "nba_cup_group_20261120.json", "nba_cup_quarterfinal_20261205.json",
          "nba_playin_20260415.json", "nba_regular_20261202.json"]),
    (NCAAM, ["ncaam_conf_finals_20260314.json", "ncaam_conf_semis_20260313.json", "ncaam_ncaa_first_round_20260320.json",
            "ncaam_regular_20260228.json", "ncaam_today_live.json"]),
    (NCAAW, ["ncaaw_conf_finals_20260308.json", "ncaaw_ncaa_first_round_20260321.json", "ncaaw_today_live.json"]),
]


@pytest.mark.parametrize("sport,name", [(s, n) for s, names in SCOREBOARDS for n in names])
def test_every_scoreboard_sample_parses(sport, name):
    data = load(name)
    games = parse_scoreboard(data, sport.rules)
    assert len(games) == len(data["events"]) > 0
    for g in games:
        assert g.event_id and g.home.team_id and g.away.team_id and g.state in ("pre", "in", "post")
        assert g.state != "in" or g.status_type_id in ("2", "22", "23")
        assert 1 <= g.period or g.state == "pre"
        assert g.period <= sport.regulation_periods or g.state == "post" or g.overtime
    live = [g for g in games if g.live]
    assert all(g.home_wp is not None and 0.0 <= g.home_wp <= 1.0 for g in live)
    if name.endswith("_live.json"):
        assert live


def test_the_live_samples_give_progress_and_seconds_left_in_range():
    for sport, name in ((NBA, "nba_cup_championship_live.json"), (NCAAM, "ncaam_today_live.json"),
                        (NCAAW, "ncaaw_today_live.json")):
        for g in parse_scoreboard(load(name), sport.rules):
            if g.live:
                assert 0.0 <= progress(g) <= 1.0
                assert 0.0 <= seconds_remaining(g) <= sport.regulation_periods * sport.period_s
                assert score(g, make_channel(g.event_id), [], {}, sport.params).inputs["home_wp"] == g.home_wp


def test_the_samples_carry_college_ranks_and_the_ap_poll_parses():
    from whiparound.espn import parse_rankings
    for sport, scoreboard, poll in ((NCAAM, "ncaam_regular_20260228.json", "ncaam_rankings_ap.json"),
                                    (NCAAW, "ncaaw_today_live.json", "ncaaw_rankings_ap.json")):
        ranks = parse_rankings(load(poll))
        assert len(ranks) == 25 and all(1 <= r <= 25 for r in ranks.values()) and min(ranks.values()) == 1
        games = parse_scoreboard(load(scoreboard), sport.rules)
        assert any(g.home.conference_id and g.home.record for g in games)
    men = parse_scoreboard(load("ncaam_regular_20260228.json"), NCAAM.rules)
    assert any(g.home.rank < 99 or g.away.rank < 99 for g in men)


def test_the_nba_standings_sample_gives_playoff_seeds_and_no_rate():
    from whiparound.standings import parse_standings
    s = parse_standings(load("nba_standings.json"))
    assert len(s.ranks) == 30 and s.goals_per_60 is None
    assert all(1 <= v <= 15 for v in s.ranks.values())         # two conferences, seeds 1-15 in each
    assert sorted(s.ranks.values()) == sorted(list(range(1, 16)) * 2)
