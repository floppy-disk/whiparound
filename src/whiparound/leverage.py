"""Leverage, decided, tier: the printed formula (spec Q17). Pure functions; every number is a Params field, and how a
sport counts time (period length, regulation periods, the stop) rides on each Game as `game.rules`."""
import math
from collections.abc import Collection
from dataclasses import asdict, dataclass, field

from .docket import Channel
from .espn import Game
from .conferences import DEFAULT_HEAD_START, ONLY_LISTED, PREFER_CLOSE_GAME, PREFER_CONFERENCE
from .preferences import DEFAULT_ORDER

# The numbering with PREFERENCE_ORDER unset (the numbers in older logs). The code derives the live numbering from
# `Params.levels`; these three are only the default case, kept as names for it.
TIER_LISTED, TIER_RANKED, TIER_REST = 0, 1, 2

# The words of a level, as the `tier_word` log field and the Discord text say them. The rest is "other".
LEVEL_WORDS = {"listed_teams": "listed team", "ranked_teams": "ranked", "upsets": "upset",
               "listed_conferences": "listed conference", "tournament_upset": "tournament upset",
               "ncaa_tournament": "NCAA tournament", "conference_finals": "conference final"}
# Levels that are always active when team weighting is on; `listed_conferences` joins them only through
# `Params.conference_level` (conferences listed, a preference that makes it a level).
ACTIVE_WORDS = ("listed_teams", "ranked_teams", "upsets")
# What the numbering is when team weighting is off: the two always-active levels, so "other" stays 2 as it was.
BASE_LEVELS = ("listed_teams", "ranked_teams")


@dataclass(frozen=True)
class Params:
    base_weight: float = 0.4          # leverage = closeness * (base + (1-base) * progress)
    both_ranked_bonus: float = 0.15
    overtime_bonus: float = 0.25
    decided_wp: float = 0.97
    decided_margin_any: int = 25
    decided_margin_late: int = 17
    decided_min_margin: int = 0       # below this margin a game is never decided (NHL 2: a pulled goalie keeps a one-goal game live)
    decided_late_s: float = 600.0
    fallback_base: float = 8.0        # closeness without win probability: 1 - margin / (base + slope * progress)
    fallback_slope: float = 24.0
    # Win probability when ESPN gives none. "none": the margin fallback above (NCAAF). "poisson": the hockey model below
    # (NHL: ESPN publishes no hockey win probability). `goals_per_60` is each team's scoring rate; the runner overwrites
    # it from the standings every RANKINGS_REFRESH_S.
    wp_model: str = "none"
    goals_per_60: float = 3.0
    top_rank: int = 25
    both_ranked_rank: int = 25        # the both-ranked bonus needs both sides at least this good (NHL: 4)
    ranked_needs_both: bool = False   # tier RANKED needs either side ranked (NCAAF) or both sides (NHL)
    # TEAM_WEIGHTING=0: the listed teams and the ranks count for nothing. Every game is tier REST with no listed index, no
    # both-ranked bonus and no upset alert; the late-close shield then protects any close, undecided late game.
    team_weighting: bool = True
    # PREFERENCE_ORDER, parsed (preferences.py): the order of the words that make a level. `upsets` is in it only if it
    # was written; `()` is `none`. A tuple of str, so `params_dict` stays JSON-safe. Read through `levels`, not directly.
    preference_order: tuple[str, ...] = DEFAULT_ORDER
    # USE_RANKS=0 (the human, 2026-11-03): the AP poll / playoff spots count for nothing — no "ranked" tier, no both-ranked
    # bonus, no upset alert — while the listed teams still do. The standings are still read for the NHL scoring rate.
    use_ranks: bool = True
    # March (the two college basketball profiles, `Sport.march`): `ncaa_tournament` and `conference_finals` are levels, and a
    # seed upset exists. False everywhere else: nothing below is read and the level numbering is the old one.
    march: bool = False
    tournament_upsets: str = "cut_in"      # TOURNAMENT_UPSETS: cut_in (own level above ncaa_tournament, cuts in) | head_start (bonus only)
    tournament_upset_seed_gap: int = 5     # the worse seed, strictly leading, is at least this many seeds worse
    # LISTED_CONFERENCES (college football only; `runner.configure_params` leaves it () for hockey and for `none`):
    # ESPN conference ids, as strings. () = the feature is off and nothing below is read.
    conferences: tuple[str, ...] = ()
    # LISTED_CONFERENCES with `;`: one tuple per group, in the order written. `conferences` stays the flat union (the count, the
    # both-teams bonus, `prefer_close_game` and `only_listed` read it); the groups matter only where conferences are a level.
    # () with `conferences` set means one group, which is what the setting was before groups.
    conference_groups: tuple[tuple[str, ...], ...] = ()
    conference_preference: str = PREFER_CONFERENCE      # prefer_conference | prefer_close_game | only_listed
    conference_head_start: float = DEFAULT_HEAD_START   # prefer_close_game only: leverage added at count 2, half at count 1
    both_conference_bonus: float = 0.15                 # prefer_conference / only_listed: added when both teams are listed
    dwell_s: float = 600.0              # CHANNEL_CHANGES sets this: fewer 900, normal 600, more 300
    hysteresis: float = 0.15
    lock_in_s: float = 180.0
    lock_in_margin: int = 8
    # Late-close shield (2026-10-17): a listed or ranked game in the 4th quarter/OT and
    # within one score outranks every other listed or ranked game, including one that just kicked off. An unranked game is
    # never shielded: it stays in its own tier. Among shielded games, tiers then leverage as usual.
    shield_period: int = 4
    shield_margin: int = 8            # "close" = within one score, as the lock-in rule counts it
    # Basketball: the shield also needs this few seconds left (or overtime). 0 = off: the period test alone, as football and
    # hockey have it. A men's second half is 20 minutes; the shield is the last 5.
    shield_late_s: float = 0.0
    # Upset alert: a ranked favourite trailing a much lower-ranked (or unranked) team from the second half on.
    upset_period: int = 3
    upset_rank_gap: int = 10
    upset_bonus: float = 0.20
    # Break hop: when the game on screen is in a commercial break, hop to the best game in play, same tier or better.
    hop_in_play_s: float = 90.0   # 2026-10-17 21:20Z: 40 s found no destination during a 2-min ad; snaps are 30-45 s apart       # a play change within this many seconds = in play
    hop_after_s: float = 30.0     # 2026-10-17 21:20Z: 60 s hopped ~45 s into the ad         # after an ESPN break signal on the current game, no play change this long = in a break
    hop_min_interval_s: float = 180.0  # at most one hop per this
    hop_min_stay_s: float = 90.0        # 2026-10-17 21:43Z: hopped and re-ranked back 20 s later; an ad pod is >= 90 s
    # COMMERCIAL_CHANGES (changes.py) governs the ad-break hop only, never the hop at a scheduled stop. The defaults below are
    # the behaviour before the setting existed: the hop is on and fires at once on arriving at a game.
    ad_break_hop: bool = True            # False (`never`): the ad-break hop does not fire
    hop_arrival_wait_s: float = 0.0      # the ad-break hop waits until the changer has been on the game this long (`normal`: 180)
    # CHANNEL_CHANGES=fewer: before this period a game in which a listed team plays is not decided by win probability alone.
    # 0 = off. Football's period 3 is the second half; hockey's is the third period.
    keep_listed_until_period: int = 0
    # The period `keep_listed_until_period` takes under CHANNEL_CHANGES=fewer (changes.py): a per-sport value. 3 = football's
    # second half and hockey's third period; men's college basketball's second half is period 2.
    fewer_keep_period: int = 3
    # The two settings as written (see changes.py), for the `start` log line. "" = Params built directly, not through the
    # environment.
    channel_changes: str = ""
    commercial_changes: str = ""
    # Per-signal wait before a play gap counts as a break (a score is followed by the PAT and kickoff before the ad).
    hop_after_by_signal: dict = field(default_factory=lambda: {"score": 75.0, "halftime": 0.0})
    hop_break_types: tuple[str, ...] = ("Timeout", "End Period", "End of Half", "End of Game")
    # A game whose status says "scheduled stop" is *resumed* once it is in play at least this long after the stop began (ESPN
    # posts the second-half kickoff as a play while the status still says halftime). Measured in the owner's logs: "in play"
    # cycles cluster in the first 2 minutes of a stop (the last play of the half) and the last 2 (the kickoff).
    stop_resume_min_s: float = 300.0
    # A resumed game stops being resumed when it has not been in play this long while its status still says stop (one stray
    # play late in a stop must not hold the changer on a halftime show). Measured: after a real restart ESPN's status left the
    # stop within 1 to 8 twenty-second cycles of the first play.
    stop_resume_lost_s: float = 240.0

    @property
    def conference_level(self) -> bool:
        """`listed_conferences` is a level: conferences are listed, the preference is `prefer_conference` or
        `only_listed` (not `prefer_close_game`, which only adds leverage), and team weighting is on."""
        return self.team_weighting and bool(self.conferences) and self.conference_preference in (PREFER_CONFERENCE, ONLY_LISTED)

    @property
    def groups(self) -> tuple[tuple[str, ...], ...]:
        """The conference groups in effect: `conference_groups`, or the flat `conferences` as one group."""
        return self.conference_groups or ((self.conferences,) if self.conferences else ())

    @property
    def levels(self) -> tuple[str, ...]:
        """The active words in order; a game's `tier` is its position here, and `rest_tier` (= len) is "everyone else".
        With team weighting off the numbering is the default one, so "other" stays 2."""
        if not self.team_weighting:
            return BASE_LEVELS
        active = (ACTIVE_WORDS + (("listed_conferences",) if self.conference_level else ())
                  + (("ncaa_tournament", "conference_finals") if self.march else ()))
        out: list[str] = []
        for w in self.preference_order:
            if w not in active:
                continue
            if w == "ncaa_tournament" and self.tournament_cut_in:
                out.append("tournament_upset")      # directly above the NCAA Tournament level
            if w == "listed_conferences" and len(self.groups) > 1:
                out.extend(f"{w}:{n}" for n in range(1, len(self.groups) + 1))   # one level per group, in the order written
            else:
                out.append(w)
        return tuple(out)

    @property
    def rest_tier(self) -> int:
        return len(self.levels)

    @property
    def tournament_cut_in(self) -> bool:
        """A seed upset in an NCAA Tournament game has its own level and may cut in on the dwell (TOURNAMENT_UPSETS=cut_in)."""
        return self.team_weighting and self.march and self.tournament_upsets == "cut_in"

    @property
    def upsets_active(self) -> bool:
        """`upsets` was written in the order: an upset may cut in on the dwell (decider.py)."""
        return self.team_weighting and "upsets" in self.preference_order

    def tier_word(self, t: int) -> str:
        levels = self.levels
        if not 0 <= t < len(levels):
            return "other"
        word, _, group = levels[t].partition(":")
        return f"{LEVEL_WORDS[word]} {group}" if group else LEVEL_WORDS[word]


@dataclass(frozen=True)
class PlayState:
    in_play: bool
    in_break: bool


@dataclass(frozen=True)
class Scored:
    game: Game
    channel: Channel
    tier: int
    leverage: float
    closeness: float
    progress: float
    decided: bool
    listed_index: int
    inputs: dict = field(default_factory=dict)
    shielded: bool = False
    upset: bool = False

    @property
    def event_id(self) -> str:
        return self.game.event_id


def late_close(g: Game, game_tier: int, p: Params, eligible: bool | None = None) -> bool:
    """Listed or ranked, in the last period or overtime, within one score (a decided game is not): the shield.
    `eligible` says whether the game has a listed team or passes `tier_ranked` (and is undecided); `score` computes it
    from the game, so the order of preferences cannot move it. Without it, the level stands in: any level but "other".
    With team weighting off every game is "other", so the test is replaced by the one thing it also did: a decided
    game is not shielded."""
    if eligible is None:
        eligible = game_tier != p.rest_tier if p.team_weighting else not decided(g, p)
    return (eligible and g.state == "in" and not g.halftime and g.period >= p.shield_period
            and g.margin <= p.shield_margin
            and (p.shield_late_s <= 0 or g.overtime or seconds_remaining(g) <= p.shield_late_s))


def progress(g: Game) -> float:
    if g.state == "pre":
        return 0.0
    if g.state == "post":
        return 1.0
    r = g.rules
    if g.halftime and r.break_midgame:
        return 0.5
    if g.overtime:
        return 1.0
    if g.period <= 0:
        return 0.0
    # An every-period stop (NHL intermission) is the end of the period just played: its clock reads 0.
    clock = 0.0 if g.halftime else min(max(g.clock_s, 0.0), r.period_s)
    return min(1.0, ((g.period - 1) + (r.period_s - clock) / r.period_s) / r.regulation_periods)


def seconds_remaining(g: Game) -> float:
    """Regulation seconds left. ESPN's own figure when present; 0 in overtime or after the game."""
    if g.seconds_left is not None:
        return float(max(g.seconds_left, 0))
    r = g.rules
    regulation_s = r.regulation_periods * r.period_s
    if g.state == "post" or g.overtime:
        return 0.0
    if g.halftime and r.break_midgame:
        return regulation_s / 2
    if g.period <= 0:
        return regulation_s
    clock = 0.0 if g.halftime else min(max(g.clock_s, 0.0), r.period_s)
    return (r.regulation_periods - g.period) * r.period_s + clock


POISSON_TERMS = 20   # goals per side summed in the Skellam pmf; 20 more goals in 60 minutes is not a thing


def _poisson(n: int, mu: float) -> float:
    return math.exp(-mu) * mu ** n / math.factorial(n)


def hockey_leader_wp(margin: int, seconds_left: float, lam_per_60: float) -> float:
    """The leading side's chance to win in regulation, as a Poisson race (the NHL has no published win probability).

    Each side scores at `lam_per_60` goals per 60 minutes, so each expects mu = lam * seconds_left / 3600 more goals.
    D = trailer's goals - leader's goals over the rest of regulation is Skellam(mu, mu):
    P(D = k) = sum_j Poisson(j + k; mu) * Poisson(j; mu), j cut at POISSON_TERMS. The leader wins outright if D < margin;
    D == margin ties the game and it goes to overtime, which we call a coin flip. A tie game (margin 0) is 0.5."""
    if margin <= 0:
        return 0.5
    mu = max(lam_per_60, 0.0) * max(seconds_left, 0.0) / 3600.0

    def pmf(k: int) -> float:
        return sum(_poisson(j + k, mu) * _poisson(j, mu) for j in range(POISSON_TERMS + 1))

    p_tie = pmf(margin)
    p_trailer_ahead = sum(pmf(k) for k in range(margin + 1, margin + POISSON_TERMS + 1))
    return min(1.0, max(0.5, 1.0 - p_tie / 2.0 - p_trailer_ahead))


def home_win_prob(g: Game, p: Params | None = None) -> tuple[float | None, str | None]:
    """(home side's win probability, where it came from): ESPN's when it supplied one, else the Poisson model when this
    sport uses it, else (None, None). In overtime or a shootout the model says 0.5; the overtime bonus does the rest."""
    if g.home_wp is not None:
        return g.home_wp, "espn"
    if p is None or p.wp_model != "poisson" or g.state != "in":
        return None, None
    if g.overtime or g.home.score == g.away.score:
        return 0.5, "poisson"
    leader = hockey_leader_wp(g.margin, seconds_remaining(g), p.goals_per_60)
    return (leader if g.home.score > g.away.score else 1.0 - leader), "poisson"


def leader_wp(g: Game, p: Params | None = None) -> float | None:
    home, _ = home_win_prob(g, p)
    if home is None:
        return None
    home = min(max(home, 0.0), 1.0)
    return max(home, 1.0 - home)


def closeness(g: Game, p: Params) -> float:
    wp = leader_wp(g, p)
    if wp is not None:
        return max(0.0, 1.0 - 2.0 * (wp - 0.5))
    return max(0.0, 1.0 - g.margin / (p.fallback_base + p.fallback_slope * progress(g)))


def both_ranked(g: Game, ranks: dict[str, int], p: Params) -> bool:
    """Both sides at least `both_ranked_rank` (the bonus's bar; the tier's bar is top_rank)."""
    return _grank(g, g.home, ranks, p) <= p.both_ranked_rank and _grank(g, g.away, ranks, p) <= p.both_ranked_rank


def tier_ranked(g: Game, ranks: dict[str, int], p: Params) -> bool:
    """The RANKED tier: either side within top_rank (NCAAF: either team in the AP 25), or, when the sport says
    `ranked_needs_both`, both sides (NHL: both teams in a playoff spot)."""
    home, away = _grank(g, g.home, ranks, p) <= p.top_rank, _grank(g, g.away, ranks, p) <= p.top_rank
    return (home and away) if p.ranked_needs_both else (home or away)


def either_ranked(g: Game, ranks: dict[str, int], p: Params) -> bool:
    return _grank(g, g.home, ranks, p) <= p.top_rank or _grank(g, g.away, ranks, p) <= p.top_rank


def _grank(g: Game, side, ranks: dict[str, int], p: Params) -> int:
    """`_rank` for a side of game `g`: in an NCAA Tournament game ranks count for nothing (the scoreboard's number there is
    the seed, and the AP poll is not used)."""
    return 99 if g.ncaa_tournament else _rank(side, ranks, p)


def _seed_upset(g: Game, p: Params) -> bool:
    """Both seeds known, the worse seed at least `tournament_upset_seed_gap` worse and strictly ahead."""
    hs, as_ = g.home.seed, g.away.seed
    if hs is None or as_ is None or abs(hs - as_) < p.tournament_upset_seed_gap:
        return False
    worse, better = (g.home, g.away) if hs > as_ else (g.away, g.home)
    return worse.score > better.score


def _rank(side, ranks: dict[str, int], p: Params) -> int:
    """The weekly AP poll (NHL: playoff seed) first, the scoreboard's own curatedRank second. 99 for all when team
    weighting is off."""
    if not p.team_weighting or not p.use_ranks:
        return 99
    return ranks.get(side.team_id) or side.rank


def upset(g: Game, ranks: dict[str, int], p: Params, listed: bool = False) -> bool:
    """Live, second half or later, not decided, and the rank favourite (ranked <= top_rank, the other side unranked or at
    least upset_rank_gap spots worse) is strictly trailing. `listed`: a listed team plays (see `decided`)."""
    if g.state != "in" or g.halftime or g.period < p.upset_period or decided(g, p, listed):
        return False
    if g.ncaa_tournament:    # a seed upset; the poll plays no part in these games
        return p.team_weighting and p.march and _seed_upset(g, p)
    home, away = _rank(g.home, ranks, p), _rank(g.away, ranks, p)
    fav, other = (g.home, g.away) if home < away else (g.away, g.home)
    fav_rank, other_rank = min(home, away), max(home, away)
    if fav_rank > p.top_rank or (other_rank != 99 and other_rank - fav_rank < p.upset_rank_gap):
        return False
    return fav.score < other.score


def conference_count(g: Game, p: Params) -> int:
    """How many of the game's two teams are in a listed conference (0, 1 or 2). Two different listed conferences count 2,
    as two teams of one do. 0 when nothing is listed, weighting is off, or ESPN gave no conference id."""
    if not p.team_weighting or not p.conferences or g.ncaa_tournament:    # conferences count for nothing in the NCAA Tournament
        return 0
    return (g.home.conference_id in p.conferences) + (g.away.conference_id in p.conferences)


def leverage(g: Game, ranks: dict[str, int], p: Params, listed: bool = False) -> float:
    value = closeness(g, p) * (p.base_weight + (1.0 - p.base_weight) * progress(g))
    if both_ranked(g, ranks, p):
        value += p.both_ranked_bonus
    if g.overtime and g.state == "in":
        value += p.overtime_bonus
    if upset(g, ranks, p, listed):
        value += p.upset_bonus
    count = conference_count(g, p)
    if count:
        if p.conference_preference == PREFER_CLOSE_GAME:
            value += p.conference_head_start * count / 2      # the whole head start at count 2, half at count 1
        elif count == 2:
            value += p.both_conference_bonus
    return round(value, 4)


def decided(g: Game, p: Params, listed: bool = False) -> bool:
    """The game is over as a contest. `listed`: a listed team plays in it (`plays_listed`). Every caller passes the same fact
    for a game, so the tier, the shield, the upset test and `Scored.decided` cannot disagree. With
    `keep_listed_until_period` set (CHANNEL_CHANGES=fewer), a listed team's game is not decided by win probability alone
    before that period and until its status says the scheduled stop (halftime, the intermission); the margin rules still
    apply."""
    if g.margin < p.decided_min_margin:
        return False
    kept = listed and g.period < p.keep_listed_until_period and not g.halftime
    wp = None if kept else leader_wp(g, p)
    if wp is not None and wp >= p.decided_wp:
        return True
    if g.margin >= p.decided_margin_any:
        return True
    return g.margin >= p.decided_margin_late and seconds_remaining(g) < p.decided_late_s


def listed_index(ch: Channel, listed: list[str], p: Params | None = None) -> int:
    """Position of the first listed team playing in this channel; len(listed) when none (always, with weighting off)."""
    best = len(listed)
    if p is not None and not p.team_weighting:
        return best
    for i, team in enumerate(listed):
        if team in (ch.home_team, ch.away_team):
            best = min(best, i)
    return best


def plays_listed(ch: Channel, listed: list[str], p: Params) -> bool:
    """A listed team plays in this channel's game: what the `listed_teams` word means. Never with weighting off."""
    return listed_index(ch, listed, p) < len(listed)


def _qualifies(word: str, g: Game, ch: Channel, listed: list[str], ranks: dict[str, int], p: Params) -> bool:
    if word == "listed_teams":
        return plays_listed(ch, listed, p)
    if word == "ranked_teams":
        return tier_ranked(g, ranks, p)
    if word == "upsets":
        return upset(g, ranks, p, plays_listed(ch, listed, p))
    if word == "listed_conferences":
        return conference_count(g, p) >= 1
    if word == "ncaa_tournament":
        return g.ncaa_tournament
    if word == "tournament_upset":
        return g.ncaa_tournament and upset(g, ranks, p, plays_listed(ch, listed, p))
    if word == "conference_finals":
        return g.conference_final
    if word.startswith("listed_conferences:"):
        # A group's level: either team is in it. Levels are in the order written, so the first match is the best group.
        group = p.groups[int(word.partition(":")[2]) - 1]
        return p.team_weighting and not g.ncaa_tournament and (g.home.conference_id in group or g.away.conference_id in group)
    return False


def tier(g: Game, ch: Channel, listed: list[str], ranks: dict[str, int], p: Params) -> int:
    """The game's level: its position in `p.levels` of the first word it qualifies for; a decided game, or one that
    qualifies for none, is `p.rest_tier`. With nothing set: 0 listed, 1 ranked, 2 other."""
    if not p.team_weighting or decided(g, p, plays_listed(ch, listed, p)):
        return p.rest_tier
    for i, word in enumerate(p.levels):
        if _qualifies(word, g, ch, listed, ranks, p):
            return i
    return p.rest_tier


def shield_eligible(g: Game, ch: Channel, listed: list[str], ranks: dict[str, int], p: Params) -> bool:
    """Undecided, and a listed team plays or `tier_ranked` passes: the same under every order. Never an upset or a
    conference alone."""
    if decided(g, p, plays_listed(ch, listed, p)):
        return False
    if not p.team_weighting:
        return True
    return (_qualifies("listed_teams", g, ch, listed, ranks, p) or _qualifies("ranked_teams", g, ch, listed, ranks, p)
            or g.ncaa_tournament or g.conference_final)


def score(g: Game, ch: Channel, listed: list[str], ranks: dict[str, int], p: Params) -> Scored:
    t = tier(g, ch, listed, ranks, p)
    is_listed = plays_listed(ch, listed, p)
    home_wp, wp_source = home_win_prob(g, p)
    return Scored(
        game=g, channel=ch,
        tier=t,
        leverage=leverage(g, ranks, p, is_listed),
        closeness=round(closeness(g, p), 4),
        progress=round(progress(g), 4),
        decided=decided(g, p, is_listed),
        listed_index=listed_index(ch, listed, p),
        shielded=late_close(g, t, p, shield_eligible(g, ch, listed, ranks, p)),
        upset=upset(g, ranks, p, is_listed),
        inputs={
            "home_wp": home_wp, "wp_source": wp_source, "wp_carried": g.wp_carried, "margin": g.margin, "period": g.period, "clock_s": g.clock_s,
            "seconds_left": seconds_remaining(g), "home_rank": _grank(g, g.home, ranks, p), "away_rank": _grank(g, g.away, ranks, p),
            "home_score": g.home.score, "away_score": g.away.score, "state": g.state, "halftime": g.halftime,
            "listed_conference_teams": conference_count(g, p),
            "home_conf": g.home.conference_id, "away_conf": g.away.conference_id,
            "home_record": g.home.record, "away_record": g.away.record,
            **({"note": g.note} if g.note else {}),
            **({"home_seed": g.home.seed, "away_seed": g.away.seed} if g.ncaa_tournament else {}),
        },
    )


def only_listed_filter(scored: list[Scored], listed: list[str], p: Params, keep: Collection[str] = ()) -> list[Scored]:
    """CONFERENCE_PREFERENCE=only_listed. A holder is a live game (every candidate has a channel) with a listed team or a
    listed-conference team that is not at its scheduled stop. While one exists, every game with neither is dropped,
    decided or not; decided games that have either stay. With no holder everything stays, which is the fallback and is
    why a listed game at its stop lets the halftime hop go elsewhere. Games named in `keep` (the pinned one) stay too,
    so a pin overrides the filter."""
    if p.conference_preference != ONLY_LISTED or not p.conferences or not p.team_weighting:
        return scored

    def claim(s: Scored) -> bool:
        return s.listed_index < len(listed) or conference_count(s.game, p) > 0

    if not any(claim(s) and not s.game.halftime for s in scored):
        return scored
    return [s for s in scored if claim(s) or s.event_id in keep or s.game.ncaa_tournament]   # a tournament game is never dropped


def rank_candidates(games: list[Game], docket: dict[str, Channel], listed: list[str], ranks: dict[str, int],
                    p: Params, keep: Collection[str] = ()) -> list[Scored]:
    """Live games with an event channel, best first: shielded (late and close) first, then tier, leverage, listed order, id."""
    out = []
    for g in games:
        ch = docket.get(g.event_id)
        if ch is None or not g.live:
            continue
        out.append(score(g, ch, listed, ranks, p))
    out = only_listed_filter(out, listed, p, keep)
    out.sort(key=lambda s: (0 if s.shielded else 1, s.tier, -s.leverage, s.listed_index, s.event_id))
    return out


def params_dict(p: Params) -> dict:
    return asdict(p)
