# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). The version in `pyproject.toml` is the single source.

## Unreleased

### Added

- Three sport profiles, `SPORT=nba`, `ncaam` and `ncaaw` (NBA, men's and women's college basketball), with their own logos,
  example team lists, log files and Teamarr leagues. Their starting numbers are guesses to be tuned from logs; halftime's
  status id in basketball (`23`) is assumed, not seen live. `SPORT=ncaaf` and `SPORT=nhl` are unchanged.
- `Params.shield_late_s` (default 0 = off): when above 0 the late-close shield also needs that many seconds or fewer left, or
  overtime. Basketball sets 300.
- A score change is not a break signal for the basketball profiles (`Sport.score_is_break_signal`); timeouts, the period
  change, the end plays and halftime still are.
- `Params.fewer_keep_period` (default 3): the period `CHANNEL_CHANGES=fewer` keeps a listed game undecided before; 2 for `ncaam`.
- `USE_RANKS` defaults per sport (`Sport.use_ranks_default`): off for the NBA, on elsewhere. With ranks off and no Poisson
  model the standings are never fetched and no standings client is opened. `USE_RANKS=1` on the NBA makes "both teams at
  playoff seed 6 or better" the ranked tier.
- `Game.note`: the event's first `notes[].headline`, parsed for the basketball profiles only; appended in brackets to the Discord
  switch post and written as `note` in the pick's `inputs` when present. A label, no rule.
- The `start` log line's `params` carry six new keys for every sport, each at a value that means "as before" outside the sports that
  use it: `shield_late_s`, `fewer_keep_period`, `conference_groups`, `march`, `tournament_upsets` and `tournament_upset_seed_gap`.
- `LISTED_CONFERENCES` for `ncaam` and `ncaaw`: names resolve against each profile's own Division I table (ACC is id 2 in
  basketball, 1 in football); the two tables differ only in the Summit League (49 men's, 47 women's). `major` per table
  (basketball: ACC, Big 12, Big Ten, SEC, Big East) and a new `midmajor`, basketball only (A10, American, Mountain West, WCC,
  MVC, Pac-12, CAA, Sun Belt); `midmajor` on football is an unknown word and exits with status 2.
- `;` in `LISTED_CONFERENCES` separates groups, each its own level in the order written (`major;midmajor`); a game's level is
  the best group either team is in; `tier_word` reads "listed conference 1", "listed conference 2" with more than one group.
  `Params.conferences` stays the flat union and `Params.conference_groups` holds the groups. One group is the old behaviour. An
  empty group or a conference in two groups exits with status 2. The `conference_config` line gains `groups`.

- March, `ncaam` and `ncaaw` only: `Game.conference_final`, `Game.ncaa_tournament` and `Side.seed`, parsed from `TRNMNT`
  events, the round after the last " - " of the note, the same conference on both sides, and tournament id 22 (in those games the
  scoreboard's rank number is the seed, and `Side.rank` is 99). New `PREFERENCE_ORDER` words `ncaa_tournament` and
  `conference_finals`, default order `listed_teams, ncaa_tournament, conference_finals, ranked_teams, listed_conferences` for the two
  profiles (a profile value now: `Sport.default_order`); on every other profile the two words are accepted and ignored, with a
  `preference_words_ignored` line at start. A seed upset (worse seed 5 or more worse, strictly leading, from `upset_period`) sets the
  `upset` flag; the alert names seeds. `TOURNAMENT_UPSETS=cut_in|head_start` (default `cut_in`; read only for these profiles, a bad
  value exits with status 2). No live March game has been seen: all of it is from one season's samples.
- Pick `inputs` carry `home_seed` and `away_seed` for NCAA Tournament games.

- Conference aliases for the two basketball tables (not football): `MAAC` and `Metro Atlantic Athletic Conference` (13), `Atlantic 10`
  and `A-10` (3), `WAC` and `Western Athletic Conference` (30), `ASUN` (46), `America East` (1), `C-USA` (11). Case-insensitive, and the
  same id as the short name, so listing both in two groups is the usual duplicate error.

### Changed

- Three deliberate differences for football and hockey (their ranking and switching are otherwise unchanged): the `conference_config`
  log line, when conferences are in effect, gains a `groups` key; `PREFERENCE_ORDER` accepts `ncaa_tournament` and `conference_finals`
  and ignores them with one `preference_words_ignored` log line, where before any unknown word was a start-up error; and
  `LISTED_CONFERENCES` accepts `;` groups.
- The seed-upset cut-in (NCAA Tournament) does not take the changer off a shielded game, and fires again only after the minimum stay
  (`dwell_s`) since the last such cut-in. Football's `upsets` cut-in is unchanged.
- A conference final is recognised by any note headline, whose round (case-insensitive) is `Final`, `Finals`, `Championship` or
  `Championship Game`, and only for games dated in February or March. Notes, season and competition type of an odd shape are treated
  as absent. In a post-season game that is not the NCAA Tournament, `curatedRank` is neither a poll rank nor a seed.
- The NBA standings are not fetched when team weighting is off (`PREFERENCE_ORDER=none`), even with `USE_RANKS=1`; hockey still fetches.
- The college basketball profiles' level numbering now contains the March levels (the default order changed); `ncaaf`, `nhl` and
  `nba` numbering is unchanged.
- `NBA.params` itself carries `use_ranks=False`, so a runner built from the profile matches the default container.

## 0.2.0 - 2026-12-07

### Added

- The `cycle` log line carries `in_play_all`: every ranked game in play that cycle (`hop.in_play` stays the top 5).
  Log only.
- `PREFERENCE_ORDER`: which games come first, as a comma list of `listed_teams`, `ranked_teams`, `listed_conferences` and
  `upsets`. The default is `listed_teams,ranked_teams,listed_conferences`, which with nothing else set gives the
  ranking and log values of 0.1.0. A game's level is the first word of the order it qualifies for, numbered by position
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
- `CHANNEL_CHANGES` (`fewer`, `normal`, `more`): how readily the changer leaves a game for a better one. It sets the dwell
  (`Params.dwell_s`: 900, 600 or 300 s) and, under `fewer`, new `Params.keep_listed_until_period` keeps a listed team's game
  from being called decided on win probability alone before period 3 (football's second half, hockey's third period); the
  margin rules still decide it, and so does the win probability once the game's status says the scheduled stop (halftime,
  the intermission), so such a game is left at its stop and not returned to at the kickoff. Games with no listed team, and `PREFERENCE_ORDER=none`, are not affected. 900 and 300 are
  guesses, not tried with a viewer.
- `COMMERCIAL_CHANGES` (`never`, `normal`, `more`): the ad-break hop only. `never` turns it off; `normal` waits until the changer
  has been on the game 180 s and hops only for a break that began after that wait, never for one that began during it, however
  long it lasts (new `Params.ad_break_hop` and `hop_arrival_wait_s`); `more` has no wait. The hop at a
  scheduled stop is not governed. The `cycle` line's `hop` object gains `ad_hop_blocked_by` (`null`, `on_game_wait`, `break_began_in_wait` or
  `commercial_changes_never`) when the setting is in effect, and the `start` line's `params` carry both values and their numbers.
  A bad value of either setting exits with status 2, naming the three.

### Deprecated

- `TEAM_WEIGHTING`: use `PREFERENCE_ORDER=none`. It is still read in this release: `TEAM_WEIGHTING=0` behaves as
  `PREFERENCE_ORDER=none`, and setting the variable to any value writes a `deprecated` log line at start. Setting
  `TEAM_WEIGHTING=0` with a `PREFERENCE_ORDER` other than `none` stops start-up. It will be removed in a later release.

### Changed

- With nothing set, the ad-break hop now waits until the changer has been on the game 180 s (`COMMERCIAL_CHANGES=normal`).
  Set `COMMERCIAL_CHANGES=more` to remove the wait. The other changes with nothing set are in the bullets below: the hop
  at a scheduled stop, and a resumed game no longer counting as in a break on its status alone.
- At a scheduled stop (football halftime, hockey intermission) the changer now leaves for the best other game in play,
  whatever its tier, with the new reason `hop_halftime`; before, a listed team's game stayed on screen through its whole
  halftime. This also applies where the changer would otherwise take that game (start, game on screen gone or ended), and it
  happens on the first cycle ESPN's status says stop. A game is at its stop while the status says so and it has not resumed:
  ESPN posts the second-half kickoff as a play while the status still says halftime, so a game is resumed once it is in play
  at least `stop_resume_min_s` (new `Params` field, 300 s) after the stop began, until the status moves or it has not been in play for
  `stop_resume_lost_s` (new, 240 s), so one stray play does not hold the changer on a halftime show; the changer then
  returns to it once and does not hop away again. Where the changer has nothing to stay on and the top pick is at its stop,
  it takes the best other game in play, else the best other live game that is not at its stop, else the top pick; a locked-in
  game at its stop gets no exception. The ordinary switches (`better_tier`, `leverage`) do not move to a better game that is
  at its stop: the changer stays (reason `hop_hold`) and goes there when it resumes. While waiting, a re-rank between other
  games needs a better level, an upset alert, or leverage `hysteresis` above the current game; the waited-on game is always
  taken once it is not at its stop. The `hop.hopped_from` field of the `cycle` line names the game being waited on, which may
  be one the changer was never on. Ad-break hops are unchanged by this entry, and the hop at a scheduled stop has no setting.
- A game that has resumed after a scheduled stop (ESPN's status still says halftime) is no longer flagged as in a break on account
  of that status, so the changer no longer leaves it a cycle after returning to it. A timeout, a score, a period end and the
  video detector still count for it. The `hop` object of the `cycle` line carries `halftime_signal_ignored: true` on the cycles
  where that signal alone would have flagged it.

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
