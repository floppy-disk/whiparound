"""The `cycle` line lists every ranked game in play, not only the top 5 (log only)."""
from zoneinfo import ZoneInfo

from whiparound.log import JsonlLog
from whiparound.runner import Runner

from test_stop_resume import FakeEspn, P, cycles, game, secs

IDS = [str(n) for n in range(1, 9)]


class EightChannels:
    def managed(self):
        return [{"event_id": eid, "league": "college-football", "dispatcharr_channel_id": 1000 + int(eid), "tvg_id": f"t{eid}",
                 "home_team": f"H{eid}", "away_team": f"A{eid}", "channel_name": f"C{eid}"} for eid in IDS]


def test_in_play_all_lists_games_beyond_the_top_five(tmp_path, t0):
    espn = FakeEspn()
    listed = tmp_path / "listed.txt"
    listed.write_text("\n")
    runner = Runner(espn=espn, teamarr=EightChannels(), dispatcharr=None, discord_http=None, webhook="",
                    log=JsonlLog(tmp_path / "log.jsonl"), params=P, listed_path=listed, channel_id=None, dry_run=True,
                    cycle_s=60, delay_s=0, docket_refresh_s=600, rankings_refresh_s=21600, tz=ZoneInfo("America/New_York"))
    for step in range(3):                       # every game gets a new play each cycle, so all eight are in play
        espn.games = [game(eid, f"p{step}") for eid in IDS]
        runner.cycle(secs(t0, 20 * step))
    last = cycles(tmp_path)[-1]
    assert last["candidates"] == 8
    assert len(last["hop"]["in_play"]) == 5
    assert sorted(last["in_play_all"]) == IDS
    assert set(last["hop"]["in_play"]) <= set(last["in_play_all"])
