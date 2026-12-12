"""CHANNEL_CHANGES and COMMERCIAL_CHANGES: how readily the changer leaves a game. Pure parsing and the numbers each value
sets, no I/O; `runner.configure_params` applies them once at start.

CHANNEL_CHANGES (leaving for a better game): `fewer`, `normal`, `more`. It sets the dwell and, for `fewer`, keeps a listed
team's game from being called decided on win probability alone before the second half (football) or the third period
(hockey); the period is `Params.fewer_keep_period`, 2 for men's college basketball.

COMMERCIAL_CHANGES (the ad-break hop only; the hop at a scheduled stop is never governed): `never`, `normal`, `more`.
`normal` waits until the changer has been on the game a while before it will hop away in an ad break."""
from dataclasses import replace

from .leverage import Params

CHANNEL = "CHANNEL_CHANGES"
COMMERCIAL = "COMMERCIAL_CHANGES"
CHANNEL_VALUES = ("fewer", "normal", "more")
COMMERCIAL_VALUES = ("never", "normal", "more")

DWELL_S = {"fewer": 900.0, "normal": 600.0, "more": 300.0}
KEEP_LISTED_UNTIL_PERIOD = {"fewer": 3, "normal": 0, "more": 0}
HOP_ARRIVAL_WAIT_S = {"never": 0.0, "normal": 180.0, "more": 0.0}


def parse_setting(name: str, raw: str | None, allowed: tuple[str, ...]) -> str:
    """Unset or empty: `normal`. Case and surrounding spaces do not matter. Anything else raises, naming the setting and the
    allowed values."""
    value = (raw or "").strip().lower()
    if not value:
        return "normal"
    if value not in allowed:
        raise ValueError(f"{name} {raw!r}: allowed: {', '.join(allowed)}")
    return value


def apply_changes(p: Params, channel: str, commercial: str) -> Params:
    """`p` with the two settings (already parsed) applied."""
    keep = p.fewer_keep_period if channel == "fewer" else KEEP_LISTED_UNTIL_PERIOD[channel]
    return replace(p, dwell_s=DWELL_S[channel], keep_listed_until_period=keep,
                   channel_changes=channel,
                   ad_break_hop=commercial != "never", hop_arrival_wait_s=HOP_ARRIVAL_WAIT_S[commercial],
                   commercial_changes=commercial)
