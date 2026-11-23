"""LISTED_CONFERENCES, CONFERENCE_PREFERENCE, CONFERENCE_HEAD_START: parsing only, no I/O (`runner.configure_params` applies it).

The ids are ESPN's `team.conferenceId` in the college-football scoreboard, measured 2026-11-22 from ESPN's own data.
They are not documented by ESPN and may change; the numeric form of the setting is there for that day."""
import math
from dataclasses import dataclass

PREFER_CONFERENCE, PREFER_CLOSE_GAME, ONLY_LISTED = "prefer_conference", "prefer_close_game", "only_listed"
PREFERENCES = (PREFER_CONFERENCE, PREFER_CLOSE_GAME, ONLY_LISTED)
DEFAULT_HEAD_START = 0.30

# (id, short name, full name). A short name and a full name are the same word where ESPN has only one.
CONFERENCES = (
    ("1", "ACC", "Atlantic Coast Conference"),
    ("4", "Big 12", "Big 12 Conference"),
    ("5", "Big Ten", "Big Ten Conference"),
    ("8", "SEC", "Southeastern Conference"),
    ("9", "Pac-12", "Pac-12 Conference"),
    ("12", "CUSA", "Conference USA"),
    ("15", "MAC", "Mid-American Conference"),
    ("17", "Mountain West", "Mountain West Conference"),
    ("18", "FBS Independents", "FBS Independents"),
    ("37", "Sun Belt", "Sun Belt Conference"),
    ("151", "American", "American Conference"),
)
MAJOR = ("1", "4", "5", "8")   # ACC, Big 12, Big Ten, SEC

_BY_NAME = {}
for _id, _short, _full in CONFERENCES:
    _BY_NAME[" ".join(_short.lower().split())] = _id
    _BY_NAME[" ".join(_full.lower().split())] = _id


def _accepted() -> str:
    return (", ".join(short for _, short, _ in CONFERENCES)
            + ", major (ACC, Big 12, Big Ten, SEC), the full names, or a numeric ESPN conference id")


def parse_listed_conferences(raw: str | None) -> tuple[str, ...]:
    """Comma list of short names, full names, numeric ids and `major`, case-insensitive; empty or unset is `()` (off).
    The result is the ids as strings, each once, in the order first written. An unknown name raises."""
    out: list[str] = []
    for token in (raw or "").split(","):
        word = " ".join(token.lower().split())
        if not word:
            continue
        if word == "major":
            ids = MAJOR
        elif word.isascii() and word.isdigit():
            ids = (str(int(word)),)
        elif word in _BY_NAME:
            ids = (_BY_NAME[word],)
        else:
            raise ValueError(f"unknown conference {token.strip()!r} in LISTED_CONFERENCES: accepted: {_accepted()}")
        out.extend(i for i in ids if i not in out)
    return tuple(out)


def parse_conference_preference(raw: str | None) -> str:
    word = (raw or "").strip().lower() or PREFER_CONFERENCE
    if word not in PREFERENCES:
        raise ValueError(f"unknown CONFERENCE_PREFERENCE {raw!r}: expected one of {', '.join(PREFERENCES)}")
    return word


def parse_head_start(raw: str | None) -> float:
    text = (raw or "").strip()
    if not text:
        return DEFAULT_HEAD_START
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f"CONFERENCE_HEAD_START {raw!r} is not a number: expected a number, 0 or more") from None
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"CONFERENCE_HEAD_START {raw!r} is not allowed: expected a number, 0 or more")
    return value


@dataclass(frozen=True)
class ConferenceSettings:
    ids: tuple[str, ...]            # () when none are listed: the feature is off
    preference: str
    head_start: float
    stray: tuple[str, ...]          # CONFERENCE_PREFERENCE / CONFERENCE_HEAD_START set while no conference is listed


def resolve_conferences(listed_raw: str | None, preference_raw: str | None, head_start_raw: str | None) -> ConferenceSettings:
    """The preference and the head start are read only when conferences are listed (else they are `stray`, ignored)."""
    ids = parse_listed_conferences(listed_raw)
    if not ids:
        stray = tuple(name for name, raw in (("CONFERENCE_PREFERENCE", preference_raw),
                                             ("CONFERENCE_HEAD_START", head_start_raw)) if (raw or "").strip())
        return ConferenceSettings((), PREFER_CONFERENCE, DEFAULT_HEAD_START, stray)
    return ConferenceSettings(ids, parse_conference_preference(preference_raw), parse_head_start(head_start_raw), ())
