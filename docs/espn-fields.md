# ESPN fields whiparound reads

ESPN's site API is public, needs no key, and is **undocumented**. Nothing here is a contract: ESPN can rename a field,
drop one, or change what a status id means without notice. This file lists exactly what the parser takes
(`src/whiparound/espn.py`, `src/whiparound/standings.py`) and what each value becomes, so a change on ESPN's side can be
traced to one line. Anything not listed is ignored. Sample responses the tests parse are in `tests/fixtures/`
(`scoreboard.json`, `standings.json`; basketball: `basketball/`).

Each call is a plain `GET`, no authentication, one connection at a time, connect timeout 5 s, read timeout 10 s.
Errors (network, non-200, not JSON) are logged as `espn_error` and the cycle keeps the previous decision.

## Endpoints

| Sport | Endpoint (host `site.api.espn.com`) | Query | Called |
|---|---|---|---|
| NCAAF scoreboard | `/apis/site/v2/sports/football/college-football/scoreboard` | `groups=80` (FBS), `dates=YYYYMMDD` | every cycle (`CYCLE_S`, 60 s) |
| NCAAF rankings | `/apis/site/v2/sports/football/college-football/rankings` | none | every `RANKINGS_REFRESH_S` (6 h) |
| NHL scoreboard | `/apis/site/v2/sports/hockey/nhl/scoreboard` | `dates=YYYYMMDD` | every cycle |
| NHL standings | `https://site.web.api.espn.com/apis/v2/sports/hockey/nhl/standings` (**a different host**) | none | every `RANKINGS_REFRESH_S` |
| NBA scoreboard | `/apis/site/v2/sports/basketball/nba/scoreboard` | `dates=YYYYMMDD` | every cycle |
| NBA standings | `https://site.web.api.espn.com/apis/v2/sports/basketball/nba/standings` (second host) | none | every `RANKINGS_REFRESH_S`, **only with `USE_RANKS=1`** (the NBA default makes no standings call) |
| NCAAM scoreboard | `/apis/site/v2/sports/basketball/mens-college-basketball/scoreboard` | `groups=50`, `limit=400`, `dates=YYYYMMDD` | every cycle |
| NCAAM rankings | `/apis/site/v2/sports/basketball/mens-college-basketball/rankings` | none | every `RANKINGS_REFRESH_S` |
| NCAAW scoreboard | `/apis/site/v2/sports/basketball/womens-college-basketball/scoreboard` | `groups=50`, `limit=400`, `dates=YYYYMMDD` | every cycle |
| NCAAW rankings | `/apis/site/v2/sports/basketball/womens-college-basketball/rankings` | none | every `RANKINGS_REFRESH_S` |

`dates` is an Eastern-time day (`TZ_ET`, default `America/New_York`). **One day per GET**: a range
(`YYYYMMDD-YYYYMMDD`) answered HTTP 400 on the NHL scoreboard (measured 2026-11-03). For the NHL, where games that start
late run past midnight, the previous Eastern day is fetched as well, but only before 04:00 ET (`sport.py`,
`scoreboard_dates`); when two days are fetched, a game seen on both keeps the later day's copy.

## Scoreboard: `events[]`

Events missing either a `competitors[].homeAway == "home"` or `"away"` entry are skipped. The first element of
`competitions[]` is the game.

| ESPN field | Becomes (`Game`) | Used for |
|---|---|---|
| `events[].id` | `event_id` | the join key to Teamarr's `event_id` (the docket); everything is keyed by it |
| `events[].name`, `.shortName` | `name`, `short_name` | log lines, Discord text, slate card |
| `events[].date` (ISO 8601) | `date` (UTC; epoch 0 if unparseable) | next-kickoff text on the slate |
| `events[].status` (else `competitions[0].status`) `.type.state` | `state` (`pre` / `in` / `post`; default `pre`) | only `in` games are candidates; `post` is progress 1.0 |
| `status.type.id` | `status_type_id` | compared with the sport's break id: `23` = halftime (NCAAF), `22` = end of period (NHL) |
| `status.period` | `period` | progress, overtime (`period` above the regulation count), lock-in, late-close shield, upset window |
| `status.clock` (seconds, float) | `clock_s` | progress and seconds remaining when ESPN gives none |
| `competitors[].homeAway` | picks the `home` and `away` `Side` | |
| `competitors[].score` | `Side.score` (int, 0 if missing) | margin, "decided", score-change break signal |
| `competitors[].team.id` | `Side.team_id` | the key into the AP rankings / NHL standings |
| `competitors[].team.abbreviation` | `Side.abbrev` | Discord text, slate card |
| `competitors[].curatedRank.current` | `Side.rank` (99 = unranked; `0` also counts as unranked) | ranking fallback when the AP/standings lookup has no entry. **In an NCAA Tournament game (college basketball) it is the seed, 1-16**: `Side.seed` takes it, `Side.rank` is 99 and the AP poll is not used for that game. In another `post-season` game (the NIT) it is not read as a rank or a seed at all: nobody has seen what it holds in a men's NIT game |
| `competitors[].team.conferenceId` | `Side.conference_id` (`""` if missing) | logged as `home_conf` / `away_conf`; compared with `LISTED_CONFERENCES` for the conference level, the leverage amounts and the `only_listed` filter (`conference_count` in `leverage.py`). Presence during a live game was not observed when this was written (2026-11-22). The NHL and NBA scoreboards have no conference id. The ids are not the same across sports (ACC is 1 in football, 2 in basketball); `conferences.py` holds one table per scoreboard: football (measured 2026-11-22) and men's / women's college basketball (the conference lists sampled 2026-12-12 in `tests/fixtures/basketball/ncaam_conferences.json` and `ncaaw_conferences.json`, group 50 "Division I" left out; they differ only in the Summit League, 49 and 47). `major` and `midmajor` are lists of these ids |
| `competitors[].records[]`, the entry with `type == "total"` (`summary`) | `Side.record` (`None` if missing) | logged as `home_record` / `away_record` only; no rule reads it. Matched on `type` only, because `name` and `abbreviation` differ between pre-game and final. Presence during a live game was not observed when this was written (2026-11-22). The NHL scoreboard has no `total` record |
| `competitions[0].situation.lastPlay.probability.homeWinPercentage` | `home_wp` | NCAAF win probability (closeness); absent for the NHL, which uses the tool's own Poisson model |
| `competitions[0].situation.lastPlay.probability.secondsLeft` | `seconds_left` | regulation seconds left, preferred over computing it from period and clock |
| `competitions[0].situation.lastPlay.id` | `last_play_id` | play freshness for the break hop: a change means a new play |
| `competitions[0].situation.lastPlay.type.text` | `last_play_type` | break signals (`End Period`, `End of Half`, `End of Game`, any text containing `Timeout`; NHL: `Period End`, `End of Game`) and the hop's break plays |
| `competitions[0].situation.possession` | `possession` | parsed and kept, not used by any rule |
| `events[].season.slug`, `competitions[0].type.abbreviation`, `competitions[0].tournamentId` | `Game.conference_final`, `Game.ncaa_tournament` | **college basketball only** (`PeriodRules.march`): a conference final is `TRNMNT`, `regular-season`, a note headline (any of them) whose round (text after the last " - ", compared without case) is `Final`, `Finals`, `Championship` or `Championship Game`, the game dated in February or March, and both teams with the same non-empty `conferenceId`; an NCAA Tournament game is `post-season` with `tournamentId` equal to the profile's value (22; the Women's NIT is 37). From one season's finished-game samples (2026-03-08 to 2026-03-21); **no live March game has been seen** |
| `competitions[0].notes[]`, the first `headline` that is a non-empty string | `note` (`None` if none) | **basketball profiles only** (`PeriodRules.read_notes`): appended to the Discord switch post in brackets and written as `note` in the pick's `inputs`. A label, no rule reads it. Samples: `NBA Cup - Group Play`, `NBA Cup - Quarterfinals`, `NBA Cup Championship`, `NBA Play-In - East - 7th Place vs 8th Place`, `OVC Championship - Final`, `Women's NIT - 1st Round` |

**Missing win probability.** ESPN sometimes omits `lastPlay.probability` for minutes at a time. For an in-play game with
no value, the last one seen is carried forward (`wp_carried: true` in the log) for up to 15 minutes, and only while the
score and period are unchanged; any change drops it (`carry_wp`).

**Status ids.** Only these ids are interpreted, as "a scheduled stop where the viewer loses nothing by switching":
`23` for the NCAAF and the three basketball profiles and `22` for the NHL profile (`Sport.break_status_id`). Other ids are
carried but not read.

**Basketball (measured 2026-12-12 from samples in `tests/fixtures/basketball/`).** Clocks: NBA 4 x 720 s, men's college
2 x 1200 s, women's college 4 x 600 s. Win probability (`lastPlay.probability.homeWinPercentage`) was present on every live game
sampled; `secondsLeft` is not in it, so the period arithmetic supplies seconds left. Status type ids seen: 1 scheduled, 2 in
progress, 3 final, 22 end of period (women's, between quarters; it is **not** the scheduled stop in basketball). **Halftime was not
seen live in basketball: `23` is assumed, as football.** Play types: college `OfficialTVTimeOut`, `ShortTimeOut`,
`RegularTimeOut`, `End Period`, `End Game`, `JumpShot`, `MadeFreeThrow`, `PersonalFoul`, `Substitution`; NBA `Full Timeout`,
`End Period`, `Jump Shot`, `Free Throw - 1 of 2`, `Substitution` (**one NBA game sampled**). The NBA scoreboard has no `curatedRank`
and no `team.conferenceId`; the college ones have both, and `records[]` with a `total`. A score change is not a break signal in
basketball (`Sport.score_is_break_signal`). The NBA standings sample has `playoffSeed` 1 to 15 per conference and no `gamesPlayed`,
so the scoring rate is `None`.

## Rankings: `rankings[]` (NCAAF, NCAAM, NCAAW)

| ESPN field | Becomes |
|---|---|
| `rankings[]` entry with `type == "ap"` | the poll used; if absent, the rank map is empty |
| `ranks[].team.id` | key |
| `ranks[].current` (1 to 25 only) | value: the team's AP rank |

A team not in the map falls back to the scoreboard's `curatedRank.current`, then to 99 (unranked).

## Standings: `children[].standings.entries[]` (NHL, and the NBA with `USE_RANKS=1`)

| ESPN field | Becomes |
|---|---|
| `entries[].team.id` | key |
| `entries[].stats[]` where `name == "playoffSeed"` (`value`) | the team's rank, standing in for the AP rank in the tier logic; 0 or missing = 99 |
| `stats[]` `name == "pointsFor"`, summed over all teams | goals for |
| `stats[]` `name == "gamesPlayed"`, summed over all teams | games played |

`goals_per_60` = total `pointsFor` / total `gamesPlayed`: the league's goals per team per 60-minute game, the lambda of the
NHL Poisson model. Nothing played yet: the previous value is kept (initially 3.0). The stats are matched by `name`, not
by position.
