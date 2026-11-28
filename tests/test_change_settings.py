"""CHANNEL_CHANGES and COMMERCIAL_CHANGES at start-up: the nine pairings, the `start` log line, the parsing and the exit."""
import json
from itertools import product

import pytest

from sim import MemLog, Sim, configured
from whiparound.changes import parse_setting
from whiparound.leverage import Params, params_dict
from whiparound.log import JsonlLog
from whiparound.runner import configure_params, main
from whiparound.sport import NCAAF, NHL

CHANNEL = {"fewer": (900.0, 3), "normal": (600.0, 0), "more": (300.0, 0)}              # dwell_s, keep_listed_until_period
COMMERCIAL = {"never": (False, 0.0), "normal": (True, 180.0), "more": (True, 0.0)}      # ad_break_hop, hop_arrival_wait_s


# -- 8: all nine pairings start, and the start line carries them ------------------------------------------------------
@pytest.mark.parametrize("sport", [NCAAF, NHL], ids=lambda s: s.key)
@pytest.mark.parametrize("channel,commercial", list(product(CHANNEL, COMMERCIAL)))
def test_every_pairing_starts_and_the_start_line_carries_both_values_and_their_numbers(tmp_path, sport, channel, commercial):
    params = configured(channel, commercial, sport=sport)
    sim = Sim(tmp_path, params, sport=sport)
    sim.runner.stop.set()                                  # write the start line and stop, as the loop does on a signal
    sim.runner.run()
    (start,) = [r for r in sim.log.records if r["event"] == "start"]
    p = start["params"]
    assert (p["channel_changes"], p["dwell_s"], p["keep_listed_until_period"]) == (channel, *CHANNEL[channel])
    assert (p["commercial_changes"], p["ad_break_hop"], p["hop_arrival_wait_s"]) == (commercial, *COMMERCIAL[commercial])
    json.dumps(start)                                       # JSON-safe, as the log needs
    assert params_dict(params) == p


@pytest.mark.parametrize("env", [{}, {"PREFERENCE_ORDER": "none"}, {"PREFERENCE_ORDER": "ranked_teams,listed_teams"},
                                 {"TEAM_WEIGHTING": "0"}])
def test_both_settings_are_in_effect_under_every_preference_order(tmp_path, env):
    p = configured("fewer", "never", **env)
    assert (p.dwell_s, p.keep_listed_until_period, p.ad_break_hop) == (900.0, 3, False)


def test_a_process_started_with_neither_set_runs_normal_normal(tmp_path):
    p = configure_params(NCAAF, {}, MemLog())
    assert (p.channel_changes, p.commercial_changes) == ("normal", "normal")
    assert (p.dwell_s, p.keep_listed_until_period, p.ad_break_hop, p.hop_arrival_wait_s) == (600.0, 0, True, 180.0)


def test_params_built_directly_are_the_behaviour_before_the_settings_existed():
    p = Params()
    assert (p.dwell_s, p.keep_listed_until_period, p.ad_break_hop, p.hop_arrival_wait_s) == (600.0, 0, True, 0.0)
    assert (p.channel_changes, p.commercial_changes) == ("", "")


# -- 9: parsing ---------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("raw,want", [("fewer", "fewer"), ("  Fewer ", "fewer"), ("MORE", "more"), ("\tnormal\n", "normal"),
                                      (None, "normal"), ("", "normal"), ("   ", "normal")])
def test_case_and_spaces_do_not_matter_and_unset_or_empty_is_normal(raw, want):
    assert parse_setting("CHANNEL_CHANGES", raw, ("fewer", "normal", "more")) == want
    env = {"CHANNEL_CHANGES": raw} if raw is not None else {}
    assert configure_params(NCAAF, env, MemLog()).channel_changes == want


def test_commercial_changes_parses_the_same_way():
    for raw, want in [("NEVER", "never"), (" more ", "more"), ("", "normal"), (None, "normal")]:
        env = {"COMMERCIAL_CHANGES": raw} if raw is not None else {}
        assert configure_params(NCAAF, env, MemLog()).commercial_changes == want


@pytest.mark.parametrize("name,value,allowed", [("CHANNEL_CHANGES", "sometimes", "fewer, normal, more"),
                                                ("CHANNEL_CHANGES", "never", "fewer, normal, more"),
                                                ("COMMERCIAL_CHANGES", "fewer", "never, normal, more"),
                                                ("COMMERCIAL_CHANGES", "off", "never, normal, more")])
def test_a_bad_value_raises_before_anything_is_logged_and_names_the_setting_and_the_three_values(tmp_path, name, value, allowed):
    path = tmp_path / "l.jsonl"
    with pytest.raises(ValueError) as e:
        configure_params(NCAAF, {name: value, "TEAM_WEIGHTING": "0", "LISTED_CONFERENCES": "SEC"}, JsonlLog(path))
    assert name in str(e.value) and allowed in str(e.value) and repr(value) in str(e.value)
    assert not path.exists()                                 # not even the `deprecated` line the TEAM_WEIGHTING would earn


@pytest.mark.parametrize("name,value,allowed", [("CHANNEL_CHANGES", "sometimes", "fewer, normal, more"),
                                                ("COMMERCIAL_CHANGES", "sometimes", "never, normal, more")])
def test_main_exits_2_with_the_message_on_stderr(monkeypatch, tmp_path, capsys, name, value, allowed):
    monkeypatch.setenv("LOG_PATH", str(tmp_path / "x.jsonl"))
    monkeypatch.setenv(name, value)
    assert main() == 2
    err = capsys.readouterr().err
    assert name in err and allowed in err
    assert not (tmp_path / "x.jsonl").exists()
