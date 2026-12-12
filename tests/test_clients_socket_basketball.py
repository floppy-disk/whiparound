"""The NBA standings feed against a real local HTTP server: with ranks off (the NBA default) no request ever arrives and
no client is opened; with USE_RANKS=1 exactly one does."""
import threading
from dataclasses import replace
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from conftest import make_game
from sim import Sim, configured, row
from whiparound import runner as runner_mod
from whiparound.http import make_http_client
from whiparound.sport import NBA, NCAAF, NHL
from whiparound.standings import StandingsClient

SAMPLE = Path(__file__).parent / "fixtures" / "basketball" / "nba_standings.json"
PATH = "/apis/v2/sports/basketball/nba/standings"


@pytest.fixture
def standings_server():
    requests = []

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def do_GET(self):
            requests.append(self.path)
            data = SAMPLE.read_bytes() if self.path == PATH else b"{}"
            self.send_response(200 if self.path == PATH else 404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield requests, f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()
    t.join()


def nba_sim(tmp_path, http, **env):
    sim = Sim(tmp_path, configured(sport=NBA, **env), rows=[row("1", "Home", "Away", league="nba")], listed=(), sport=NBA)
    sim.runner.standings = StandingsClient(http, PATH)
    return sim


def game(at):
    return replace(make_game("1", period=2, clock_s=300.0, last_play_id=f"p{at}"), rules=NBA.rules)


def test_the_nba_default_sends_no_standings_request(tmp_path, standings_server):
    requests, url = standings_server
    with make_http_client(url, 5) as http:
        sim = nba_sim(tmp_path, http)
        assert sim.runner.params.use_ranks is False
        for at in (0, 20):
            sim.cycle(at, [game(at)])
        sim.runner.refresh_rankings(sim.runner.ranks_at + timedelta(days=2))
    assert requests == [] and sim.runner.ranks == {}


def test_use_ranks_1_on_the_nba_reads_the_standings_once_per_refresh(tmp_path, standings_server):
    requests, url = standings_server
    with make_http_client(url, 5) as http:
        sim = nba_sim(tmp_path, http, USE_RANKS="1")
        sim.cycle(0, [game(0)])
        sim.cycle(20, [game(20)])        # inside the refresh interval: no second request
    assert requests == [PATH]
    assert min(sim.runner.ranks.values()) == 1 and len(sim.runner.ranks) == 30


@pytest.mark.parametrize("sport,env,opened", [
    (NBA, {}, False), (NBA, {"USE_RANKS": "0"}, False), (NBA, {"USE_RANKS": "1"}, True),
    (NHL, {}, True), (NHL, {"USE_RANKS": "0"}, True),      # hockey needs the scoring rate whatever the ranks say
    (NCAAF, {}, False),
    (NBA, {"USE_RANKS": "1", "PREFERENCE_ORDER": "none"}, False),     # ranks count for nothing with no preferences
    (NBA, {"USE_RANKS": "1", "TEAM_WEIGHTING": "0"}, False),
    (NHL, {"PREFERENCE_ORDER": "none"}, True),
])
def test_main_opens_a_standings_client_only_when_it_will_be_read(monkeypatch, tmp_path, sport, env, opened):
    bases = []
    real = make_http_client

    def recording(base, timeout):
        bases.append(base)
        return real(base, timeout)

    monkeypatch.setattr(runner_mod, "make_http_client", recording)
    monkeypatch.setattr(runner_mod.Runner, "run", lambda self: None)
    for k, v in {"SPORT": sport.key, "LOG_PATH": str(tmp_path / "log.jsonl"), "API_BIND": "127.0.0.1", "API_PORT": "0",
                 "LISTED_TEAMS_FILE": str(tmp_path / "none.txt"), **env}.items():
        monkeypatch.setenv(k, v)
    if "USE_RANKS" not in env:
        monkeypatch.delenv("USE_RANKS", raising=False)
    assert runner_mod.main() == 0
    assert ("https://site.web.api.espn.com" in bases) is opened


def test_nba_with_ranks_on_but_no_preferences_sends_no_standings_request(tmp_path, standings_server):
    requests, url = standings_server
    with make_http_client(url, 5) as http:
        sim = nba_sim(tmp_path, http, USE_RANKS="1", PREFERENCE_ORDER="none")
        assert sim.runner.params.use_ranks is True and sim.runner.params.team_weighting is False
        sim.cycle(0, [game(0)])
        sim.runner.refresh_rankings(sim.runner.ranks_at + timedelta(days=2))
    assert requests == [] and sim.runner.ranks == {}
