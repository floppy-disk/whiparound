"""PREFERENCE_ORDER: which kinds of game come first. Pure parsing, no I/O; `runner.configure_params` applies it.

Words: `listed_teams`, `ranked_teams`, `listed_conferences`, `upsets`. A game's level is the first word in the order it
qualifies for. `none` alone means no preferences at all (what the older `TEAM_WEIGHTING=0` did)."""
from dataclasses import dataclass

WORDS = ("listed_teams", "ranked_teams", "listed_conferences", "upsets")
DEFAULT_ORDER = ("listed_teams", "ranked_teams", "listed_conferences")   # `upsets` counts only when it is written
NONE = "none"


def _allowed() -> str:
    return ", ".join(WORDS) + f", or {NONE} on its own"


def parse_preference_order(raw: str | None) -> tuple[str, ...]:
    """Unset or empty: the default order. A word left out goes after the given ones in default order, except `upsets`,
    which counts only if written. `none` alone: `()`. An unknown or repeated word, or `none` with another word, raises."""
    words = [w.strip().lower() for w in (raw or "").split(",")]
    words = [w for w in words if w]
    if not words:
        return DEFAULT_ORDER
    if NONE in words:
        if words != [NONE]:
            raise ValueError(f"PREFERENCE_ORDER {raw!r}: {NONE!r} means no preferences and cannot be combined with other "
                             f"words; allowed: {_allowed()}")
        return ()
    for w in words:
        if w not in WORDS:
            raise ValueError(f"unknown word {w!r} in PREFERENCE_ORDER {raw!r}: allowed: {_allowed()}")
    for w in WORDS:
        if words.count(w) > 1:
            raise ValueError(f"repeated word {w!r} in PREFERENCE_ORDER {raw!r}: allowed: {_allowed()}")
    return tuple(words) + tuple(w for w in DEFAULT_ORDER if w not in words)


@dataclass(frozen=True)
class Preferences:
    order: tuple[str, ...]
    team_weighting: bool            # False for `none`, however it was asked for
    deprecated: dict | None         # fields of the `deprecated` log line to write at start, or None


def resolve_preferences(order_raw: str | None, team_weighting_raw: str | None) -> Preferences:
    """`PREFERENCE_ORDER` plus the retired `TEAM_WEIGHTING`. `TEAM_WEIGHTING=0` is `PREFERENCE_ORDER=none`; it contradicts
    any other explicit order, which stops start-up. Setting TEAM_WEIGHTING at all earns the `deprecated` line."""
    order = parse_preference_order(order_raw)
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
    return Preferences(order=order, team_weighting=not off and order != (), deprecated=deprecated)
