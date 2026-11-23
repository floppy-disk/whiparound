# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). The version in `pyproject.toml` is the single source.

## Unreleased

### Added

- `PREFERENCE_ORDER`: which games come first, as a comma list of `listed_teams`, `ranked_teams`, `listed_conferences` and
  `upsets`. The default is `listed_teams,ranked_teams,listed_conferences`, which with nothing else set gives the ranking,
  decisions and log values of 0.1.0. A game's level is the first word of the order it qualifies for, numbered by position
  (`tier` and `tier_word` in the log, with the new words "upset" and "listed conference"). `upsets` counts only when it is
  written; it also lets an upset in progress that is the top pick cut in at once (new reason `upset`) when its level is
  better than the game on screen's. `none` on its own switches every preference off. The late-close shield is unchanged by the order. `listed_conferences`
  takes a level only while conferences are listed, as described next.
- `LISTED_CONFERENCES` (college football only): conferences whose games you prefer, by short name, full name, numeric ESPN
  id, or `major`. `CONFERENCE_PREFERENCE` chooses how: `prefer_conference` (default; a "listed conference" level and 0.15 more
  leverage when both teams are listed), `prefer_close_game` (no level; `CONFERENCE_HEAD_START`, default 0.30, added to the
  leverage of a game with two listed-conference teams, half of it for one) or `only_listed` (as `prefer_conference`, and
  games with no listed team and no listed-conference team are left out of the ranking while a live listed game that is not at
  its stop exists). A game whose only claim is its conference is not shielded. Ignored, with a `conference_config` log line,
  for the NHL and under `PREFERENCE_ORDER=none`. A `conference_ids_missing` line is logged once if conferences are listed and
  no live game carries a conference id. With no conference listed nothing changes except the new `Scored.inputs` keys.
- The `start` log line carries `preference_order`. `Scored.inputs` (in the `cycle` line) carries `home_conf`, `away_conf`,
  `home_record`, `away_record` and `listed_conference_teams`, from ESPN's `team.conferenceId` and total record.

### Deprecated

- `TEAM_WEIGHTING`: use `PREFERENCE_ORDER=none`. It is still read in this release: `TEAM_WEIGHTING=0` behaves as
  `PREFERENCE_ORDER=none`, and setting the variable to any value writes a `deprecated` log line at start. Setting
  `TEAM_WEIGHTING=0` with a `PREFERENCE_ORDER` other than `none` stops start-up. It will be removed in a later release.

### Changed

- At a scheduled stop (football halftime, hockey intermission) the changer now leaves for the best other game in play,
  whatever its tier, with the new reason `hop_halftime`; before, a listed team's game stayed on screen through its whole
  halftime. This also applies where the changer would otherwise take that game (start, game on screen gone or ended). The game
  waited on is taken back on its first play or when ESPN's status moves on, also after ad-break hops in between. Ad-break
  hops are unchanged, and there is no new setting.

## 0.1.0 - first public release

First public release. It is 0.x on purpose: the ESPN endpoints it reads are undocumented, and the NHL model is new.

### Added

- NCAAF and NHL profiles from one image, chosen with `SPORT`.
- Win probability from ESPN (college football) or a Poisson/Skellam model fed by the league scoring rate (NHL); a
  margin-based fallback when neither is available.
- Tiers: your listed teams, then ranked teams (AP top 25; NHL playoff seeds), then everything else; a decided game drops to
  the last tier. `TEAM_WEIGHTING=0` turns team weighting off; `USE_RANKS=0` keeps listed teams but ignores ranks and playoff seeds.
- Switching rules: dwell, hysteresis, free switch at halftime, intermission and final, lock-in at the end of a close game,
  late-close shield, and an upset alert (log line and optional Discord post).
- Break detection (ffmpeg black and silence detection armed by ESPN signals) and the break hop to a game that is in play.
- In-place switching through Dispatcharr's `change_stream`, so a viewer's connection survives a switch.
- Stream memory: a stream that failed over is moved to the bottom of the changer channel's list for a while.
- Control API: health, state, pin and unpin, logo, and an off-hours slate stream. No authentication; for the Docker network only.
- One JSON log line per cycle with every input, no URLs and no secrets; optional Discord webhook posts.
- `compose.example.yaml`, example team lists, GitHub Actions for tests and for a multi-arch image on GHCR, MIT licence.
