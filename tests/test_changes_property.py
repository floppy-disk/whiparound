"""CHANNEL_CHANGES and COMMERCIAL_CHANGES over a few hundred seeded random multi-cycle scenarios, each replayed through the
Runner under several settings. No new dependency: `random.Random(seed)`. The scenarios are scoreboards, so every variant sees
the same games, plays and video breaks; only the decisions differ."""
import random

from sim import Sim, configured, fb
from whiparound.leverage import Params

SEEDS = range(300)
WPS = [0.5, 0.5, 0.55, 0.6, 0.7, 0.8, 0.9, 0.975]


def scenario(seed):
    """(times, scoreboard per cycle, video break per cycle): four games, two with a listed team, drifting over 60-120 cycles
    of 20 s (20-40 minutes: long enough to outlast `fewer`'s 900 s stay). Games go live and end, reach a scheduled stop, post fresh or stale plays, and the game on screen is in a video
    break about a third of the cycles."""
    rnd = random.Random(seed)
    games = {eid: {"live": rnd.random() < 0.8, "period": rnd.randint(1, 4), "wp": rnd.choice(WPS), "stop": False,
                   "margin": rnd.choice([0, 3, 7, 10]), "rank": rnd.choice([99, 99, 8]), "fresh": True, "play": "Rush"}
             for eid in "1234"}
    times = [20 * k for k in range(rnd.randint(60, 120))]
    boards, breaks = [], []
    for t in times:
        for g in games.values():
            if rnd.random() < 0.12:
                g["live"] = not g["live"] if rnd.random() < 0.5 else g["live"]
            if rnd.random() < 0.10:
                g["wp"] = rnd.choice(WPS)
            if rnd.random() < 0.06:
                g["period"] = min(4, g["period"] + 1)
            if rnd.random() < 0.15:
                g["stop"] = g["period"] == 2 and not g["stop"]
            g["fresh"] = rnd.random() < 0.85
            g["play"] = rnd.choice(["Rush", "Rush", "Rush", "Pass", "Timeout", "End Period"])
        boards.append([fb(eid, t, period=g["period"], wp=g["wp"], stop=g["stop"], play=g["play"], fresh=g["fresh"],
                          home_score=10 + g["margin"], away_score=10, home_rank=g["rank"], away_id="y" + eid,
                          home_id="h" + eid)
                       for eid, g in games.items() if g["live"]])
        breaks.append(rnd.random() < 0.33)
    return times, boards, breaks


def calm_scenario(seed):
    """Four live games that only drift in margin, win probability and rank (no stops, no breaks, no stale plays), over
    120-160 cycles of 20 s (40-53 minutes). With nothing else moving the changer, what is left is the switch for a better
    game, and it can come after the 900 s stay of `fewer`."""
    rnd = random.Random(10_000 + seed)
    games = {eid: {"period": 2, "wp": rnd.choice(WPS), "margin": rnd.choice([0, 3, 7, 10]), "rank": rnd.choice([99, 99, 8])}
             for eid in "1234"}
    times = [20 * k for k in range(rnd.randint(120, 160))]
    boards = []
    for t in times:
        for g in games.values():
            if rnd.random() < 0.03:
                g["wp"] = rnd.choice(WPS)
            if rnd.random() < 0.03:
                g["margin"] = rnd.choice([0, 3, 7, 10, 14])
            if rnd.random() < 0.004:
                g["period"] = min(4, g["period"] + 1)
        boards.append([fb(eid, t, period=g["period"], wp=g["wp"], home_score=10 + g["margin"], away_score=10,
                          home_rank=g["rank"], away_id="y" + eid, home_id="h" + eid) for eid, g in games.items()])
    return times, boards, [False] * len(times)


def replay(tmp_path, params, seed, scenario=scenario):
    times, boards, breaks = scenario(seed)
    sim = Sim(tmp_path, params)
    for t, board, brk in zip(times, boards, breaks):
        sim.cycle(t, board, brk)
    return times, sim


def decisions(sim):
    return [(c["reason"], c["pick"]["event_id"] if c["pick"] else None, c["switched"]) for c in sim.cycles()]


def test_params_built_directly_and_normal_more_decide_identically(tmp_path):
    """`Params()` is the behaviour before the settings existed; CHANNEL_CHANGES=normal with COMMERCIAL_CHANGES=more is the same."""
    more = configured(channel="normal", commercial="more")
    hops = 0
    for seed in SEEDS:
        _, a = replay(tmp_path, Params(), seed)
        _, b = replay(tmp_path, more, seed)
        assert decisions(a) == decisions(b), seed
        hops += sum(1 for r, _, _ in decisions(a) if r == "hop")
    assert hops >= 50, hops                      # the scenarios do exercise the ad-break hop


def test_never_no_decision_is_an_ad_break_hop_but_the_scheduled_stop_hop_still_happens(tmp_path):
    never = configured(commercial="never")
    reasons = set()
    for seed in SEEDS:
        _, sim = replay(tmp_path, never, seed)
        reasons |= {r for r, _, _ in decisions(sim)}
    assert "hop" not in reasons
    assert {"hop_halftime", "hop_rerank"} <= reasons, reasons


def test_normal_no_ad_break_hop_within_180_s_of_arriving_on_the_game_it_leaves(tmp_path):
    normal = configured(commercial="normal")
    hops = waits = 0
    for seed in SEEDS:
        times, sim = replay(tmp_path, normal, seed)
        arrived, on_screen = {}, None
        for t, c in zip(times, sim.cycles()):
            if c["reason"] == "hop":
                hops += 1
                assert t - arrived[on_screen] >= 180, (seed, t, on_screen, arrived[on_screen])
            waits += c["hop"]["ad_hop_blocked_by"] == "on_game_wait"
            now_on = c["pick"]["event_id"] if c["pick"] else None
            if c["switched"] and now_on is not None:
                arrived[now_on] = t
            on_screen = now_on
    assert hops >= 20 and waits >= 20, (hops, waits)      # both the hop and the wait occur in the scenarios


def test_a_switch_for_a_better_game_comes_at_least_the_dwell_after_arriving(tmp_path):
    """Whatever the value: 900, 600 or 300 s on the game before a `leverage` or `better_tier` switch. The count of switches
    checked and of cycles held by the dwell is asserted too, so the test cannot pass without reaching the stay (the first
    version's 25-45 cycle scenarios never lasted 900 s, and it passed empty for `fewer`)."""
    for channel, dwell in (("fewer", 900), ("normal", 600), ("more", 300)):
        params = configured(channel=channel)
        assert params.dwell_s == dwell
        checked = held = 0
        for seed in range(100):
            times, sim = replay(tmp_path, params, seed, calm_scenario)
            assert times[-1] >= 2380
            arrived = None
            for t, c in zip(times, sim.cycles()):
                held += c["reason"] == "dwell"
                if c["switched"] and c["reason"] in ("leverage", "better_tier"):
                    checked += 1
                    assert t - arrived >= dwell, (channel, seed, t, arrived)
                if c["switched"]:
                    arrived = t
        assert checked >= 50 and held >= 300, (channel, checked, held)


def test_normal_every_ad_break_hop_is_for_a_break_that_began_at_least_180_s_after_arriving(tmp_path):
    """The break the hop answers is the unbroken run of in-break cycles of the game on screen, counted from the arrival; it
    must have begun after the wait ran out."""
    normal = configured(commercial="normal")
    hops = 0
    for seed in SEEDS:
        times, sim = replay(tmp_path, normal, seed)
        arrived, on_screen, run = {}, None, None
        for t, c in zip(times, sim.cycles()):
            if c["hop"]["current_in_break"]:
                run = t if run is None else run
            else:
                run = None
            if c["reason"] == "hop":
                hops += 1
                assert run - arrived[on_screen] >= 180, (seed, t, run, arrived[on_screen])
            now_on = c["pick"]["event_id"] if c["pick"] else None
            if c["switched"]:
                run = None
                if now_on is not None:
                    arrived[now_on] = t
            on_screen = now_on
    assert hops >= 20, hops
