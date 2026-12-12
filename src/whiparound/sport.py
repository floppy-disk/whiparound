"""The sport profile: everything that differs between the changers, in one frozen record.
One image serves all five; `SPORT=ncaaf|nhl|nba|ncaam|ncaaw` picks the profile (default ncaaf, which is what the code did
before profiles).
Every number the runner and the leverage functions need about a sport is a field here or in `Sport.params`."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .breaks import END_PLAYS
from .espn import PeriodRules
from .changes import apply_changes
from .leverage import Params
from .preferences import DEFAULT_ORDER, MARCH_DEFAULT_ORDER

# ESPN NHL play-type names, sampled live 2026-11-02: "Period End", "Period Start",
# "Face Off", "Stoppage", "Goal", "Missed". "Stoppage" is any whistle, so it only arms the video detector.
NHL_END_PLAYS = frozenset({"Period End", "End of Game"})
NHL_HOP_BREAK_TYPES = ("Stoppage", "Period End", "End of Game")


@dataclass(frozen=True)
class Sport:
    key: str
    title: str                       # the slate card
    channel_word: str                # the short name on the logo
    scoreboard_path: str
    scoreboard_params: dict
    scoreboard_days_back: int        # 0: today only. n: also the n previous Eastern days, one GET each, while the clock is
    rankings_path: str | None        # an AP-style poll; None: the sport has none
    standings_url: str | None        # a different host, its own client; None: no standings call
    teamarr_league: str
    period_s: float
    regulation_periods: int
    break_status_id: str             # ESPN status type id of the free-switch stop (halftime / intermission)
    break_midgame: bool              # one stop in the middle (NCAAF) or after every period (NHL)
    period_label: str                # "Q" / "P", for Discord and log text
    end_plays: frozenset
    log_name: str
    logo_file: str
    params: Params
    scoreboard_carry_until_h: int = 4  # with days_back > 0: fetch the previous day(s) only before this Eastern hour
    has_conferences: bool = True       # the scoreboard carries team.conferenceId (False: NHL, NBA)
    score_is_break_signal: bool = True  # False (basketball): a score change does not arm the break detector
    use_ranks_default: bool = True      # USE_RANKS when unset; False for the NBA (the closest game is the default)
    conference_table: str = "football"  # which table LISTED_CONFERENCES names resolve against (conferences.TABLES)
    read_notes: bool = False            # parse the event's note ("NBA Cup - Group Play") onto the Game (basketball)
    march: bool = False                 # conference finals, the NCAA Tournament and seeds (college basketball)
    tournament_id: str = ""             # ESPN's tournamentId of the NCAA Tournament; read only when `march`
    default_order: tuple[str, ...] = DEFAULT_ORDER   # PREFERENCE_ORDER when unset, and the order words left out are added in

    @property
    def rules(self) -> PeriodRules:
        return PeriodRules(self.period_s, self.regulation_periods, self.break_status_id, self.break_midgame,
                           self.read_notes, self.march, self.tournament_id)

    @property
    def ranked_needs_both(self) -> bool:
        """Read from `params`, where the pure tier function can see it."""
        return self.params.ranked_needs_both

    @property
    def hop_break_types(self) -> tuple[str, ...]:
        return self.params.hop_break_types


NCAAF = Sport(
    key="ncaaf", title="NCAAF CHANGER", channel_word="NCAAF",
    scoreboard_path="/apis/site/v2/sports/football/college-football/scoreboard", scoreboard_params={"groups": "80"},
    scoreboard_days_back=0,
    rankings_path="/apis/site/v2/sports/football/college-football/rankings", standings_url=None,
    teamarr_league="college-football",
    period_s=900.0, regulation_periods=4, break_status_id="23", break_midgame=True, period_label="Q",
    end_plays=frozenset(END_PLAYS), log_name="cfb-changer.jsonl", logo_file="assets/logo.png",
    params=apply_changes(Params(), "normal", "normal"),
)

NHL = Sport(
    key="nhl", title="NHL CHANGER", channel_word="NHL",
    scoreboard_path="/apis/site/v2/sports/hockey/nhl/scoreboard", scoreboard_params={},
    scoreboard_days_back=1,   # NHL nights cross midnight ET
    rankings_path=None, standings_url="https://site.web.api.espn.com/apis/v2/sports/hockey/nhl/standings",
    teamarr_league="nhl",
    period_s=1200.0, regulation_periods=3, break_status_id="22", break_midgame=False, period_label="P",
    end_plays=NHL_END_PLAYS, log_name="nhl-changer.jsonl", logo_file="assets/logo-nhl.png",
    has_conferences=False,
    params=apply_changes(Params(
        decided_wp=0.99, decided_min_margin=2,   # 2 up: decided ~4 min out; 3 up: ~15 min; 1 up: never (pulled goalie)
        decided_margin_any=4, decided_margin_late=3, decided_late_s=600.0, lock_in_margin=1,
        shield_period=3, shield_margin=1, upset_period=3, upset_rank_gap=6,
        top_rank=8, both_ranked_rank=4, ranked_needs_both=True,
        hop_after_by_signal={"score": 45.0, "halftime": 0.0}, hop_break_types=NHL_HOP_BREAK_TYPES,
        wp_model="poisson",
    ), "normal", "normal"),
)

# Basketball (stage 1). ESPN play types sampled 2026-12-12: college "OfficialTVTimeOut", "ShortTimeOut", "RegularTimeOut",
# "End Period", "End Game"; the NBA (one game) "Full Timeout", "End Period". The three timeout spellings all contain
# "timeout", which `is_break_signal` and the hop test match. Halftime's status id (23, as football) was not seen live in
# basketball. Every number below is a starting guess, to be tuned from logs.
BASKETBALL_END_PLAYS = frozenset({"End Period", "End Game"})
BASKETBALL_HOP_BREAK_TYPES = ("Timeout", "End Period", "End Game")
_BASKETBALL = dict(
    scoreboard_days_back=1, break_status_id="23", break_midgame=True, end_plays=BASKETBALL_END_PLAYS,
    score_is_break_signal=False, read_notes=True,
)
_BASKETBALL_PARAMS = dict(
    decided_wp=0.97, decided_margin_any=30, decided_margin_late=15, decided_late_s=300.0, lock_in_s=120.0,
    shield_late_s=300.0, shield_margin=6, lock_in_margin=6, upset_rank_gap=10,
    top_rank=25, both_ranked_rank=25, ranked_needs_both=False,
    hop_after_by_signal={"halftime": 0.0}, hop_break_types=BASKETBALL_HOP_BREAK_TYPES,
)

# March (stage 3), college only: the NCAA Tournament is ESPN tournamentId 22 (one season's samples; NIT games are 37).
_COLLEGE = dict(march=True, tournament_id="22", default_order=MARCH_DEFAULT_ORDER)
_COLLEGE_PARAMS = dict(march=True, preference_order=MARCH_DEFAULT_ORDER)

NBA = Sport(
    key="nba", title="NBA CHANGER", channel_word="NBA",
    scoreboard_path="/apis/site/v2/sports/basketball/nba/scoreboard", scoreboard_params={},
    rankings_path=None, standings_url="https://site.web.api.espn.com/apis/v2/sports/basketball/nba/standings",
    teamarr_league="nba", period_s=720.0, regulation_periods=4, period_label="Q",
    log_name="nba-changer.jsonl", logo_file="assets/logo-nba.png",
    has_conferences=False, use_ranks_default=False, **_BASKETBALL,
    params=apply_changes(Params(**{**_BASKETBALL_PARAMS, "lock_in_margin": 5, "shield_period": 4, "shield_margin": 5,
                                   "upset_period": 3, "upset_rank_gap": 6, "top_rank": 6, "both_ranked_rank": 3,
                                   "ranked_needs_both": True, "use_ranks": False}),
                         "normal", "normal"),
)

NCAAM = Sport(
    key="ncaam", title="NCAAM CHANGER", channel_word="NCAAM",
    scoreboard_path="/apis/site/v2/sports/basketball/mens-college-basketball/scoreboard",
    scoreboard_params={"groups": "50", "limit": "400"},
    rankings_path="/apis/site/v2/sports/basketball/mens-college-basketball/rankings", standings_url=None,
    teamarr_league="mens-college-basketball", period_s=1200.0, regulation_periods=2, period_label="H",
    log_name="ncaam-changer.jsonl", logo_file="assets/logo-ncaam.png", conference_table="mens_basketball", **_COLLEGE, **_BASKETBALL,
    params=apply_changes(Params(**{**_BASKETBALL_PARAMS, **_COLLEGE_PARAMS, "shield_period": 2, "upset_period": 2,
                                   "fewer_keep_period": 2}), "normal", "normal"),
)

NCAAW = Sport(
    key="ncaaw", title="NCAAW CHANGER", channel_word="NCAAW",
    scoreboard_path="/apis/site/v2/sports/basketball/womens-college-basketball/scoreboard",
    scoreboard_params={"groups": "50", "limit": "400"},
    rankings_path="/apis/site/v2/sports/basketball/womens-college-basketball/rankings", standings_url=None,
    teamarr_league="womens-college-basketball", period_s=600.0, regulation_periods=4, period_label="Q",
    log_name="ncaaw-changer.jsonl", logo_file="assets/logo-ncaaw.png", conference_table="womens_basketball", **_COLLEGE, **_BASKETBALL,
    params=apply_changes(Params(**{**_BASKETBALL_PARAMS, **_COLLEGE_PARAMS, "shield_period": 4, "upset_period": 3}),
                         "normal", "normal"),
)

# A profile's `params` already carry CHANNEL_CHANGES=normal and COMMERCIAL_CHANGES=normal (see changes.py), so a process
# started with neither set runs exactly the profile; `Params()` on its own is the behaviour before the settings existed.
SPORTS = {s.key: s for s in (NCAAF, NHL, NBA, NCAAM, NCAAW)}


def get_sport(name: str | None) -> Sport:
    """`SPORT` env value -> profile; unset or empty is ncaaf. An unknown name raises, so a typo cannot run as ncaaf."""
    key = (name or "ncaaf").strip().lower() or "ncaaf"
    if key not in SPORTS:
        raise ValueError(f"unknown SPORT {name!r}: expected one of {', '.join(SPORTS)}")
    return SPORTS[key]


def scoreboard_dates(sport: Sport, now: datetime, tz: ZoneInfo) -> list[str]:
    """ESPN `dates` values to fetch this cycle, one GET each: today's Eastern day, plus the previous `days_back` days while
    it is before `scoreboard_carry_until_h` Eastern (NHL games that started at 22:00 run past midnight). ESPN rejects a
    range (`YYYYMMDD-YYYYMMDD` → HTTP 400 on the NHL scoreboard, measured 2026-11-03), so each day is its own call."""
    today = now.astimezone(tz)
    days = [today.strftime("%Y%m%d")]
    if sport.scoreboard_days_back > 0 and today.hour < sport.scoreboard_carry_until_h:
        days = [(today - timedelta(days=n)).strftime("%Y%m%d") for n in range(sport.scoreboard_days_back, 0, -1)] + days
    return days
