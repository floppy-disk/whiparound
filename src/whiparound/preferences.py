"""PREFERENCE_ORDER: which kinds of game come first. Pure parsing, no I/O; `runner.configure_params` applies it.

Words: `listed_teams`, `ranked_teams`, `listed_conferences`, `upsets`; and, for the two college basketball profiles only,
`ncaa_tournament` and `conference_finals` (accepted everywhere, ignored with a log line where the sport cannot have them). A
game's level is the first word in the order it qualifies for. `none` alone means no preferences at all (what the older
`TEAM_WEIGHTING=0` did)."""
from dataclasses import dataclass

WORDS = ("listed_teams", "ranked_teams", "listed_conferences", "upsets")
DEFAULT_ORDER = ("listed_teams", "ranked_teams", "listed_conferences")   # `upsets` counts only when it is written
MARCH_WORDS = ("ncaa_tournament", "conference_finals")
# The two college basketball profiles' default (`Sport.default_order`): a listed team's game, then the NCAA Tournament, then a
# conference final, then ranked teams and listed conferences.
MARCH_DEFAULT_ORDER = ("listed_teams", "ncaa_tournament", "conference_finals", "ranked_teams", "listed_conferences")
NONE = "none"
CUT_IN, HEAD_START = "cut_in", "head_start"
TOURNAMENT_UPSETS_VALUES = (CUT_IN, HEAD_START)


def _allowed(march: bool = False) -> str:
    return ", ".join(WORDS + (MARCH_WORDS if march else ())) + f", or {NONE} on its own"


def parse_tournament_upsets(raw: str | None) -> str:
    """`TOURNAMENT_UPSETS`: unset or empty is `cut_in`; anything but `cut_in` or `head_start` raises."""
    value = (raw or "").strip().lower() or CUT_IN
    if value not in TOURNAMENT_UPSETS_VALUES:
        raise ValueError(f"unknown TOURNAMENT_UPSETS {raw!r}: expected one of {', '.join(TOURNAMENT_UPSETS_VALUES)}")
    return value


def parse_preference_order(raw: str | None, default: tuple[str, ...] = DEFAULT_ORDER, march: bool = False,
                           ignored: list | None = None) -> tuple[str, ...]:
    """Unset or empty: `default`. A word left out goes after the given ones in default order, except `upsets`, which counts
    only if written. `none` alone: `()`. An unknown or repeated word, or `none` with another word, raises. `march`: the
    profile has the two March words; where it does not, they are accepted and dropped (appended to `ignored` when given)."""
    words = [w.strip().lower() for w in (raw or "").split(",")]
    words = [w for w in words if w]
    if not words:
        return default
    if NONE in words:
        if words != [NONE]:
            raise ValueError(f"PREFERENCE_ORDER {raw!r}: {NONE!r} means no preferences and cannot be combined with other "
                             f"words; allowed: {_allowed(march)}")
        return ()
    for w in words:
        if w not in WORDS + MARCH_WORDS:
            raise ValueError(f"unknown word {w!r} in PREFERENCE_ORDER {raw!r}: allowed: {_allowed(march)}")
    for w in WORDS + MARCH_WORDS:
        if words.count(w) > 1:
            raise ValueError(f"repeated word {w!r} in PREFERENCE_ORDER {raw!r}: allowed: {_allowed(march)}")
    if not march:
        if ignored is not None:
            ignored.extend(w for w in words if w in MARCH_WORDS)
        words = [w for w in words if w not in MARCH_WORDS]
    return tuple(words) + tuple(w for w in default if w not in words)


@dataclass(frozen=True)
class Preferences:
    order: tuple[str, ...]
    team_weighting: bool            # False for `none`, however it was asked for
    deprecated: dict | None         # fields of the `deprecated` log line to write at start, or None
    ignored: tuple[str, ...] = ()   # March words written for a sport that cannot have them: dropped, one log line at start


def resolve_preferences(order_raw: str | None, team_weighting_raw: str | None, default: tuple[str, ...] = DEFAULT_ORDER,
                        march: bool = False) -> Preferences:
    """`PREFERENCE_ORDER` plus the retired `TEAM_WEIGHTING`. `TEAM_WEIGHTING=0` is `PREFERENCE_ORDER=none`; it contradicts
    any other explicit order, which stops start-up. Setting TEAM_WEIGHTING at all earns the `deprecated` line."""
    ignored: list[str] = []
    order = parse_preference_order(order_raw, default, march, ignored)
    off = team_weighting_raw is not None and team_weighting_raw.strip() == "0"
    deprecated = None
    if team_weighting_raw is not None:
        deprecated = {"setting": "TEAM_WEIGHTING", "use": "PREFERENCE_ORDER=none",
                      "note": "TEAM_WEIGHTING is still read in this release and will be removed in a later one"}
    if off:
        if (order_raw or "").strip() and order != ():
            raise ValueError(f"TEAM_WEIGHTING=0 (the same as PREFERENCE_ORDER=none) contradicts PREFERENCE_ORDER={order_raw!r}: "
                             f"set only PREFERENCE_ORDER=none, or drop TEAM_WEIGHTING")
        order = ()
    return Preferences(order=order, team_weighting=not off and order != (), deprecated=deprecated,
                       ignored=tuple(ignored) if order != () else ())
