"""LISTED_CONFERENCES, CONFERENCE_PREFERENCE, CONFERENCE_HEAD_START: parsing only, no I/O (`runner.configure_params` applies it).

The ids are ESPN's `team.conferenceId`, one table per kind of scoreboard: college football (measured 2026-11-22 from ESPN's
own data), men's and women's college basketball (the `groups` lists, measured 2026-12-12; the two differ only in the Summit
League). They are not documented by ESPN and may change; the numeric form of the setting is there for that day. A profile's
names resolve against its own table only: ACC is id 1 in football and 2 in basketball.

`;` in LISTED_CONFERENCES separates groups: each group is its own level, in the order written."""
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

# Division I basketball (ESPN `groups`, group 50 "Division I" left out). The women's table is the men's with the Summit
# League at 47 instead of 49.
MENS_BASKETBALL_CONFERENCES = (
    ("3", "A10", "Atlantic 10 Conference"),
    ("2", "ACC", "Atlantic Coast Conference"),
    ("1", "Am. East", "America East Conference"),
    ("62", "American", "American Conference"),
    ("46", "Atlantic Sun", "Atlantic Sun Conference"),
    ("8", "Big 12", "Big 12 Conference"),
    ("4", "Big East", "Big East Conference"),
    ("5", "Big Sky", "Big Sky Conference"),
    ("6", "Big South", "Big South Conference"),
    ("7", "Big Ten", "Big Ten Conference"),
    ("9", "Big West", "Big West Conference"),
    ("10", "CAA", "Coastal Athletic Association"),
    ("11", "CUSA", "Conference USA"),
    ("45", "Horizon", "Horizon League"),
    ("12", "Ivy", "Ivy League"),
    ("14", "MAC", "Mid-American Conference"),
    ("16", "MEAC", "Mid-Eastern Athletic Conference"),
    ("13", "Metro", "Metro Conference"),
    ("44", "Mountain West", "Mountain West Conference"),
    ("18", "MVC", "Missouri Valley Conference"),
    ("19", "NEC", "Northeast Conference"),
    ("20", "OVC", "Ohio Valley Conference"),
    ("21", "Pac-12", "Pac-12 Conference"),
    ("22", "Patriot", "Patriot League"),
    ("23", "SEC", "Southeastern Conference"),
    ("24", "SoCon", "Southern Conference"),
    ("25", "Southland", "Southland Conference"),
    ("49", "Summit", "Summit League"),
    ("27", "Sun Belt", "Sun Belt Conference"),
    ("26", "SWAC", "Southwestern Athletic Conference"),
    ("30", "UAC", "United Athletic Conference"),
    ("29", "WCC", "West Coast Conference"),
)
WOMENS_BASKETBALL_CONFERENCES = tuple((("47" if i == "49" else i), short, full) for i, short, full in MENS_BASKETBALL_CONFERENCES)
BASKETBALL_MAJOR = ("2", "8", "7", "23", "4")                          # ACC, Big 12, Big Ten, SEC, Big East
BASKETBALL_MIDMAJOR = ("3", "62", "44", "29", "18", "21", "10", "27")  # A10, American, Mountain West, WCC, MVC, Pac-12, CAA, Sun Belt


@dataclass(frozen=True)
class ConferenceTable:
    """One kind of scoreboard's conference ids and the words (`major`, `midmajor`) built from them."""
    name: str
    entries: tuple[tuple[str, str, str], ...]
    major: tuple[str, ...]
    major_names: str
    midmajor: tuple[str, ...] = ()           # () : the word does not exist for this table
    midmajor_names: str = ""
    aliases: tuple[tuple[str, str], ...] = ()    # (name people type, id): resolves exactly like the short name

    @property
    def by_name(self) -> dict[str, str]:
        out = {}
        for _id, short, full in self.entries:
            out[" ".join(short.lower().split())] = _id
            out[" ".join(full.lower().split())] = _id
        for name, _id in self.aliases:
            out[" ".join(name.lower().split())] = _id
        return out

    def accepted(self) -> str:
        words = f", major ({self.major_names})"
        if self.midmajor:
            words += f", midmajor ({self.midmajor_names})"
        aliases = f", the aliases {', '.join(name for name, _ in self.aliases)}" if self.aliases else ""
        return (", ".join(short for _, short, _ in self.entries) + words + aliases
                + ", the full names, or a numeric ESPN conference id")


# Names people type for the basketball tables. ESPN's list calls 13 "Metro" and 30 "UAC"; its March notes say "MAAC" and "WAC".
BASKETBALL_ALIASES = (("MAAC", "13"), ("Metro Atlantic Athletic Conference", "13"), ("Atlantic 10", "3"), ("A-10", "3"),
                      ("WAC", "30"), ("Western Athletic Conference", "30"), ("ASUN", "46"), ("America East", "1"),
                      ("C-USA", "11"))

FOOTBALL = ConferenceTable("football", CONFERENCES, MAJOR, "ACC, Big 12, Big Ten, SEC")
MENS_BASKETBALL = ConferenceTable("men's basketball", MENS_BASKETBALL_CONFERENCES, BASKETBALL_MAJOR,
                                  "ACC, Big 12, Big Ten, SEC, Big East", BASKETBALL_MIDMAJOR,
                                  "A10, American, Mountain West, WCC, MVC, Pac-12, CAA, Sun Belt", BASKETBALL_ALIASES)
WOMENS_BASKETBALL = ConferenceTable("women's basketball", WOMENS_BASKETBALL_CONFERENCES, BASKETBALL_MAJOR,
                                    "ACC, Big 12, Big Ten, SEC, Big East", BASKETBALL_MIDMAJOR,
                                    "A10, American, Mountain West, WCC, MVC, Pac-12, CAA, Sun Belt", BASKETBALL_ALIASES)
TABLES = {"football": FOOTBALL, "mens_basketball": MENS_BASKETBALL, "womens_basketball": WOMENS_BASKETBALL}


def _accepted() -> str:
    return FOOTBALL.accepted()


def _parse_group(raw: str, table: ConferenceTable) -> list[str]:
    by_name = table.by_name
    out: list[str] = []
    for token in raw.split(","):
        word = " ".join(token.lower().split())
        if not word:
            continue
        if word == "major":
            ids = table.major
        elif word == "midmajor" and table.midmajor:
            ids = table.midmajor
        elif word.isascii() and word.isdigit():
            ids = (str(int(word)),)
        elif word in by_name:
            ids = (by_name[word],)
        else:
            raise ValueError(f"unknown conference {token.strip()!r} in LISTED_CONFERENCES: accepted: {table.accepted()}")
        out.extend(i for i in ids if i not in out)
    return out


def parse_conference_groups(raw: str | None, table: ConferenceTable = FOOTBALL) -> tuple[tuple[str, ...], ...]:
    """LISTED_CONFERENCES as groups: `;` separates them, each a comma list of short names, full names, numeric ids, `major`
    and (basketball only) `midmajor`, case-insensitive. Empty or unset is `()` (off). Within a group each id counts once, in
    the order first written. An empty group (`SEC;`, `;ACC`, `SEC;;ACC`) or a conference in two groups raises, as does an
    unknown name. One group (no `;`) is what the setting always meant."""
    text = (raw or "")
    if not text.strip():
        return ()
    parts = text.split(";")
    groups = [_parse_group(part, table) for part in parts]
    if len(parts) > 1:
        for n, group in enumerate(groups, 1):
            if not group:
                raise ValueError(f"LISTED_CONFERENCES {raw!r}: group {n} is empty; separate groups with ';' and name at least "
                                 f"one conference in each")
        seen: dict[str, int] = {}
        for n, group in enumerate(groups, 1):
            for i in group:
                if i in seen and seen[i] != n:
                    raise ValueError(f"LISTED_CONFERENCES {raw!r}: conference id {i} is in groups {seen[i]} and {n}; a "
                                     f"conference may be in one group only")
                seen[i] = n
    return tuple(tuple(g) for g in groups if g)


def parse_listed_conferences(raw: str | None, table: ConferenceTable = FOOTBALL) -> tuple[str, ...]:
    """The flat union of the groups, in the order first written; `()` when off. Unknown names raise."""
    out: list[str] = []
    for group in parse_conference_groups(raw, table):
        out.extend(i for i in group if i not in out)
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
    ids: tuple[str, ...]            # the flat union of the groups; () when none are listed: the feature is off
    preference: str
    head_start: float
    stray: tuple[str, ...]          # CONFERENCE_PREFERENCE / CONFERENCE_HEAD_START set while no conference is listed
    groups: tuple[tuple[str, ...], ...] = ()   # one tuple per `;` group, in the order written


def resolve_conferences(listed_raw: str | None, preference_raw: str | None, head_start_raw: str | None,
                        table: ConferenceTable = FOOTBALL) -> ConferenceSettings:
    """The preference and the head start are read only when conferences are listed (else they are `stray`, ignored)."""
    groups = parse_conference_groups(listed_raw, table)
    ids = tuple(dict.fromkeys(i for g in groups for i in g))
    if not ids:
        stray = tuple(name for name, raw in (("CONFERENCE_PREFERENCE", preference_raw),
                                             ("CONFERENCE_HEAD_START", head_start_raw)) if (raw or "").strip())
        return ConferenceSettings((), PREFER_CONFERENCE, DEFAULT_HEAD_START, stray)
    return ConferenceSettings(ids, parse_conference_preference(preference_raw), parse_head_start(head_start_raw), (), groups)
