# whiparound

**whiparound: an auto-switching live sports channel for Dispatcharr (college football, NHL, NBA, men's and women's college basketball).**

> **Disclaimer.** This is a third-party tool for Dispatcharr, used at your own risk. The Dispatcharr team does not review or
> audit third-party projects and is not liable for them; verify what you run. This tool is not affiliated with or endorsed by
> Dispatcharr. It reads undocumented public ESPN endpoints that may change or go away without notice.

whiparound keeps one Live TV channel in [Dispatcharr](https://github.com/Dispatcharr/Dispatcharr) on the game that matters
most right now. Every minute it asks ESPN which games are live, picks the highest-leverage one that already has a Teamarr
event channel (your listed teams first, then ranked or playoff-position teams, then anyone), and points the changer channel
at that game's streams. If someone is watching, it cuts the running stream in place, so the viewer's connection survives.
There is no LLM anywhere: every decision is a printed formula, and every input is in the log.

It runs as one small container per sport (NCAAF, NHL, NBA, NCAAM and NCAAW profiles, same image). **It does nothing unless the stack below is
already in place** (in particular, Teamarr event channels for the games), so read the next section first.

## Before you start: what your stack must already have

| Layer | Dependency | Exactly what is used | Verified how |
|---|---|---|---|
| Runtime | Python 3.12 or newer (`pyproject.toml`); the image is `python:3.12-slim` | `zoneinfo`, `dataclasses`, `http.server` | `pyproject.toml`, `Dockerfile` |
| Runtime | `httpx>=0.27` | one bounded `Client` per service (`http.py`) | code |
| Runtime | `pillow>=10.1` | slate rendering (`slate.py`), logo script (`assets/make_logo.py`) | code |
| Runtime | `tzdata` | `America/New_York` for ESPN's Eastern dates | code |
| Runtime | `ffmpeg` in the image (`apt-get install ffmpeg`) | break detector (`breaks.py`: `blackdetect`, `silencedetect`); slate stream (`slate.py`) | `Dockerfile` |
| Service | **Dispatcharr**, built and measured against **0.32.0**; other versions are unverified | `POST /api/accounts/token/` (SimpleJWT login); `GET` and `PATCH /api/channels/channels/{id}/` (read the pick's event-channel streams; set the changer channel's `streams` list in order); `GET /proxy/ts/status/{uuid}` (is the channel running, who is watching); `POST /proxy/ts/change_stream/{uuid}` with body `{"stream_id": N}` (the in-place cut); `GET /proxy/ts/stream/{uuid}` (ffmpeg reads the changer's own output for break detection). The live proxy is **keyed by channel UUID, not id** | `dispatcharr.py`; measured on the author's instance, 2026-10-17 |
| Service | **Teamarr**, tested against **v2.22.0** (the author's instance, October to November 2026); other versions unverified | `GET /api/v1/channels/managed` returning `{"channels": [...]}` or a bare list; rows need `event_id`, `league` (`college-football`, `nhl`, `nba`, `mens-college-basketball` or `womens-college-basketball`), `dispatcharr_channel_id`, `tvg_id`, `channel_name` or `event_name`, `home_team`, `away_team`, `deleted_at`. **Assumption: Teamarr's `event_id` is ESPN's event id.** The whole docket join rests on it | `docket.py` |
| Service | **ESPN public JSON**: undocumented, no key, no terms of service reviewed | `site.api.espn.com/apis/site/v2/sports/football/college-football/scoreboard?groups=80&dates=YYYYMMDD`; `.../college-football/rankings` (AP poll); `.../hockey/nhl/scoreboard?dates=YYYYMMDD` (one day per request; a date range answers HTTP 400); and a **second host**, `site.web.api.espn.com/apis/v2/sports/hockey/nhl/standings` (NHL playoff seeds and scoring rate). Basketball: `.../basketball/nba/scoreboard`, `.../basketball/mens-college-basketball/scoreboard` and `.../womens-college-basketball/scoreboard` (`groups=50`, `limit=400` for the college ones), their `/rankings`, and the NBA standings on the second host. Win probability comes from `situation.lastPlay.probability` (college football and all three basketball sports; not hockey). Field by field: [docs/espn-fields.md](docs/espn-fields.md) | `espn.py`, `standings.py`, `sport.py` |
| Service | Discord webhook (optional) | one `POST` per switch and per upset alert; an empty variable means silent | `discord.py` |
| Your setup | Event channels per game already exist in Dispatcharr, created by Teamarr, with `league` set | the docket filter drops everything else | `docket.py` |
| Your setup | A Dispatcharr user (admin) for the tool; `DRY_RUN=0` refuses to start without one | | `runner.py` `main()` |
| Your setup | The changer channel itself, created by you by hand ([recipe below](#create-the-changer-channel-in-dispatcharr)); its id goes in `CHANGER_CHANNEL_ID` | | |
| Your setup | Docker network reachability: the tool reaches Dispatcharr and Teamarr by hostname; Dispatcharr reaches the tool's port 8787 for `/logo.png` and `/slate.ts`. The tool's API has **no authentication** | | `api.py` |
| Your setup | A listed-teams file: exact Teamarr team names, one per line, order = priority | | `docket.load_listed_teams` |

Checklist before the first start:

- [ ] Dispatcharr (built against 0.32.0; `change_stream` by UUID was measured there, other versions are untested) is reachable
      from the tool's container, and you have an admin user for the tool.
- [ ] Teamarr creates one event channel per game, with the sport's `league` (`college-football`, `nhl`, `nba`, `mens-college-basketball`, `womens-college-basketball`). **Teamarr's `event_id` must be
      ESPN's event id**; if it is not, no game will match a channel and the log will show `candidates: 0`.
- [ ] The container can reach the internet at `site.api.espn.com` and, for the NHL (and the NBA, only with `USE_RANKS=1`), `site.web.api.espn.com`. These endpoints
      are undocumented, need no key and may change without notice.
- [ ] The tool, Dispatcharr and Teamarr share a Docker network. Dispatcharr can fetch `http://<tool>:8787/logo.png` and
      `http://<tool>:8787/slate.ts`.
- [ ] The control API has **no authentication**. Never publish port 8787 outside that network.
- [ ] Optional: a Discord webhook for switch and upset posts.

## Quick start

1. Clone this repository, copy the examples, and make the data directory writable by the container's user (uid 1000):

   ```sh
   cp compose.example.yaml compose.yaml
   cp .env.example .env
   cp config/listed-teams.example.txt config/listed-teams.txt
   mkdir -p data/ncaaf && chown 1000:1000 data/ncaaf    # may need sudo
   ```

2. Edit `config/listed-teams.txt` (exact Teamarr names, one per line, order = priority; your own lists are gitignored), put the
   Dispatcharr user in `.env`, and set the network name at the bottom of `compose.yaml` to the one Dispatcharr and Teamarr share.

3. `compose.yaml` (this is `compose.example.yaml`):

   ```yaml
   # Copy to compose.yaml, edit, then:  docker compose config  &&  docker compose up -d --build
   # Start with DRY_RUN "1" (decide and log, never touch Dispatcharr); flip it to "0" once the log looks right.
   services:
     changer-ncaaf:
       build: .                     # or: image: ghcr.io/<owner>/whiparound:0.1.0 once a release image is published
       container_name: changer-ncaaf
       restart: unless-stopped
       user: "1000:1000"            # ./data/ncaaf must be writable by this uid
       environment:
         SPORT: ncaaf
         DRY_RUN: "1"
         CHANGER_CHANNEL_ID: ""     # the Dispatcharr channel you created (README, "Create the changer channel")
         CHANGER_DISPATCHARR_USER: ${CHANGER_DISPATCHARR_USER}
         CHANGER_DISPATCHARR_PASSWORD: ${CHANGER_DISPATCHARR_PASSWORD}
         CHANGER_DISCORD_WEBHOOK: ${CHANGER_DISCORD_WEBHOOK:-}
         DISPATCHARR_URL: http://dispatcharr:9191
         TEAMARR_URL: http://teamarr:9195
         # PREFERENCE_ORDER: listed_teams,upsets,ranked_teams   # optional; README, "How it decides". "none" = no preferences
         # LISTED_CONFERENCES: major                              # optional, football and college basketball; README, "Listed conferences"
         # CONFERENCE_PREFERENCE: prefer_conference               # or prefer_close_game, only_listed
         # CHANNEL_CHANGES: normal      # leaving for a better game: fewer (stays 900 s, keeps a lopsided listed game early), normal (600 s), more (300 s)
         # COMMERCIAL_CHANGES: normal   # hopping away in an ad break: never, normal (only after 180 s on the game), more (at once). Halftime hop not affected
       volumes:
         - ./data/ncaaf:/data
         - ./config/listed-teams.txt:/config/listed-teams.txt:ro
       networks: [iptv]             # the network Dispatcharr and Teamarr are on
       # No "ports:" on purpose: the control API (8787) has no authentication. Dispatcharr reaches it over the network.

     # The NHL changer: the same image, its own container, channel, data directory and team list.
     # changer-nhl:
     #   build: .
     #   container_name: changer-nhl
     #   restart: unless-stopped
     #   user: "1000:1000"
     #   environment:
     #     SPORT: nhl
     #     DRY_RUN: "1"
     #     CHANGER_CHANNEL_ID: ""     # a second Dispatcharr channel, not the NCAAF one
     #     CHANGER_DISPATCHARR_USER: ${CHANGER_DISPATCHARR_USER}
     #     CHANGER_DISPATCHARR_PASSWORD: ${CHANGER_DISPATCHARR_PASSWORD}
     #     CHANGER_DISCORD_WEBHOOK: ${CHANGER_DISCORD_WEBHOOK:-}
     #     DISPATCHARR_URL: http://dispatcharr:9191
     #     TEAMARR_URL: http://teamarr:9195
     #   volumes:
     #     - ./data/nhl:/data
     #     - ./config/listed-teams-nhl.txt:/config/listed-teams.txt:ro
     #   networks: [iptv]

     # A basketball changer: SPORT is nba, ncaam or ncaaw; one container per sport, each with its own channel, data directory and
     # team list (config/listed-teams-nba.example.txt, listed-teams-ncaam.example.txt, listed-teams-ncaaw.example.txt).
     # The numbers are starting guesses: start in dry run and read the log.
     # changer-ncaam:
     #   build: .
     #   container_name: changer-ncaam
     #   restart: unless-stopped
     #   user: "1000:1000"
     #   environment:
     #     SPORT: ncaam               # or nba, or ncaaw
     #     DRY_RUN: "1"
     #     CHANGER_CHANNEL_ID: ""     # its own Dispatcharr channel
     #     CHANGER_DISPATCHARR_USER: ${CHANGER_DISPATCHARR_USER}
     #     CHANGER_DISPATCHARR_PASSWORD: ${CHANGER_DISPATCHARR_PASSWORD}
     #     CHANGER_DISCORD_WEBHOOK: ${CHANGER_DISCORD_WEBHOOK:-}
     #     DISPATCHARR_URL: http://dispatcharr:9191
     #     TEAMARR_URL: http://teamarr:9195
     #     # USE_RANKS: "1"           # nba only: off by default (the closest game); "1" = both teams at playoff seed 6 or better first
     #     # TOURNAMENT_UPSETS: cut_in            # ncaam and ncaaw: a seed upset in the NCAA Tournament cuts in (default) or head_start (bonus only)
     #     # LISTED_CONFERENCES: major;midmajor   # ncaam and ncaaw: ';' separates groups, each its own level in the order written
     #   volumes:
     #     - ./data/ncaam:/data
     #     - ./config/listed-teams-ncaam.txt:/config/listed-teams.txt:ro
     #   networks: [iptv]

   networks:
     iptv:
       external: true               # rename to the existing Docker network Dispatcharr and Teamarr share
   ```

   **A basketball changer** (`nba`, `ncaam`, `ncaaw`) is one more block of `compose.example.yaml` with `SPORT` set to the
   sport, its own channel, data directory and team list (`config/listed-teams-nba.example.txt`,
   `listed-teams-ncaam.example.txt`, `listed-teams-ncaaw.example.txt`). Start it in dry run and read the `cycle` lines as
   above. Teamarr must have event channels for the league (`nba`, `mens-college-basketball` or `womens-college-basketball`).
   The basketball numbers are starting guesses; see **Basketball**.

4. Start in **dry-run** (`DRY_RUN: "1"`, as in the example), which decides and logs but never calls Dispatcharr:

   ```sh
   docker compose config          # check it renders
   docker compose up -d --build
   docker compose logs -f changer-ncaaf
   ```

   Read the `cycle` lines in the log (also written to `./data/ncaaf/cfb-changer.jsonl`): `live` is how many games ESPN says are
   on, `candidates` how many of them have a Teamarr channel, and `pick` and `alternatives` show what it would choose and why. A
   `docket` line with `channels: 0` means Teamarr's rows did not match (league name, or no `dispatcharr_channel_id`).
5. [Create the changer channel](#create-the-changer-channel-in-dispatcharr), put its id in `CHANGER_CHANNEL_ID`, set
   `DRY_RUN: "0"`, and `docker compose up -d` again. The first real switch is logged as a `switch` line with `applied: true`.

## Create the changer channel in Dispatcharr

The tool does not create the channel; you do, once. It only ever replaces that channel's list of streams.

**In the UI:** add a channel in its own group, with a number and a `tvg_id`, enabled in the profile your player uses. Set its
logo URL to `http://<tool>:8787/logo.png` (`<tool>` = the container name, e.g. `changer-ncaaf`). **No streams are needed**: the
tool sets them. Note the channel's id for `CHANGER_CHANNEL_ID`. The tool fetches the channel's `uuid` itself.

**Through the API** (what the author did on 0.32.0):

```sh
# 1. log in once and keep the "access" token (Dispatcharr answered HTTP 429 after about 6 logins in 10 minutes)
curl -s -X POST http://dispatcharr:9191/api/accounts/token/ -H 'Content-Type: application/json' \
     -d '{"username": "...", "password": "..."}'
# 2. the logo: the reply has an "id"
curl -s -X POST http://dispatcharr:9191/api/channels/logos/ -H "Authorization: Bearer $TOKEN" \
     -H 'Content-Type: application/json' -d '{"name": "NCAAF Changer", "url": "http://changer-ncaaf:8787/logo.png"}'
# 3. the channel: the "id" in the reply is CHANGER_CHANNEL_ID
curl -s -X POST http://dispatcharr:9191/api/channels/channels/ -H "Authorization: Bearer $TOKEN" \
     -H 'Content-Type: application/json' \
     -d '{"name": "NCAAF Changer", "channel_number": 900, "channel_group_id": 1, "tvg_id": "ncaaf-changer",
          "logo_id": 1, "streams": [], "user_level": 0}'
```

`channel_number`, `channel_group_id` and `logo_id` above are placeholders; use your own. New channels landed in every profile on
0.32.0 (observed).

Two settings worth knowing:

- Set Dispatcharr's `channel_shutdown_delay` small, so that a fresh tune-in starts on stream #1 of the list the tool set
  (observed 2026-10-17).
- Optional slate: add a stream with URL `http://<tool>:8787/slate.ts` to the channel as a fallback for when no game is on.
  **Untested**: the author never wired it into a live channel. See **Slate** below.

## Environment

| Var | Default | Meaning |
|---|---|---|
| `USE_RANKS` | `1` (NBA: `0`) | `0`: the AP Top 25 (NCAAF, NCAAM, NCAAW) / playoff spots (NHL, NBA) count for nothing: no "ranked" tier, no both-ranked bonus, no upset alert. Listed teams still apply. `PREFERENCE_ORDER=none` implies it. **Unset is `1` for every sport but the NBA, where it is `0`** (the default is the closest game); `USE_RANKS=1` on the NBA makes "both teams at playoff seed 6 or better" the ranked tier. With ranks off and no Poisson model (the NBA by default) the standings are never fetched and no standings client is opened |
| `DRY_RUN` | `1` | `1`: decide and log only, never call Dispatcharr. `0`: switch for real |
| `SPORT` | `ncaaf` | `ncaaf`, `nhl`, `nba`, `ncaam` or `ncaaw`: the sport profile (`sport.py`). Anything else exits with status 2 |
| `PREFERENCE_ORDER` | `listed_teams,ranked_teams,listed_conferences` (`ncaam` and `ncaaw`: `listed_teams,ncaa_tournament,conference_finals,ranked_teams,listed_conferences`) | Which games come first: a comma list of `listed_teams`, `ranked_teams`, `listed_conferences`, `upsets` and, for `ncaam` and `ncaaw`, `ncaa_tournament` and `conference_finals` (see **March**; on every other sport those two are accepted and ignored, with one `preference_words_ignored` log line at start) (case and spaces ignored). A word left out goes after the given ones in the default order; `upsets` counts only when written. An unknown or repeated word exits with status 2, naming the allowed words. `none` on its own: no preferences at all (every game is "everyone else", no both-ranked bonus, no upset alert); `none` with any other word exits with status 2. `listed_conferences` takes a level only while `LISTED_CONFERENCES` is set (see below). See **How it decides** |
| `LISTED_CONFERENCES` | empty (off) | College football and college basketball (`ncaaf`, `ncaam`, `ncaaw`); each profile resolves names against its own table only (ACC is id 1 in football and 2 in basketball). A list of conferences whose games you prefer, in comma lists. Football: short names (`ACC`, `Big 12`, `Big Ten`, `SEC`, `Pac-12`, `CUSA`, `MAC`, `Mountain West`, `FBS Independents`, `Sun Belt`, `American`), full names (`Southeastern Conference`), numeric ESPN conference ids (`8`), and `major` (ACC, Big 12, Big Ten and SEC). Basketball: the Division I conference short names (`A10`, `ACC`, `Am. East`, `American`, `Atlantic Sun`, `Big 12`, `Big East`, `Big Sky`, `Big South`, `Big Ten`, `Big West`, `CAA`, `CUSA`, `Horizon`, `Ivy`, `MAC`, `MEAC`, `Metro`, `Mountain West`, `MVC`, `NEC`, `OVC`, `Pac-12`, `Patriot`, `SEC`, `SoCon`, `Southland`, `Summit`, `Sun Belt`, `SWAC`, `UAC`, `WCC`), their full names and numeric ids; `major` is ACC, Big 12, Big Ten, SEC and Big East, and `midmajor` (basketball only) is A10, American, Mountain West, WCC, MVC, Pac-12, CAA and Sun Belt. `midmajor` on `ncaaf` is an unknown word and exits with status 2. The Summit League is id 49 for `ncaam` and 47 for `ncaaw`; every other id is the same in both. Case and spaces around commas are ignored; `major,Mountain West` is allowed. **`;` separates groups**: `major;midmajor`, or `SEC, Big Ten; ACC; midmajor`. Each group is its own level, in the order written (see **Listed conferences**); one group (no `;`) is what the setting always did. An empty group (`SEC;`) or a conference in two groups exits with status 2. An unknown name exits with status 2 and lists what is accepted. The football ids were measured on ESPN's scoreboard on 2026-11-22 and the basketball ones on 2026-12-12; ESPN does not document them. Ignored, with one `conference_config` log line, under `SPORT=nhl` (ESPN's hockey scoreboard has no conference id) and under `PREFERENCE_ORDER=none`; then none of the three conference settings is checked, so a typo in one does not stop start-up |
| `CONFERENCE_PREFERENCE` | `prefer_conference` | Read only when conferences are listed: `prefer_conference`, `prefer_close_game` or `only_listed`, see **How it decides**. Anything else exits with status 2 and names the three. Set without `LISTED_CONFERENCES`: ignored, with one `conference_config` log line |
| `CONFERENCE_HEAD_START` | `0.30` | Read only when conferences are listed; used by `prefer_close_game` only. A number, 0 or more; a negative or non-numeric value exits with status 2. Set without `LISTED_CONFERENCES`: ignored, with one `conference_config` log line |
| `CHANNEL_CHANGES` | `normal` | How readily the changer leaves a game for a better one: `fewer`, `normal` or `more` (case and spaces ignored; empty is `normal`). It sets the dwell to 900, 600 or 300 s, and under `fewer` a listed team's game is not called decided on win probability alone before the second half (football), the third period (hockey), the third period (NBA, NCAAW) or the second half (NCAAM), and not while its status says halftime or an intermission (in hockey the keep applies again in the second period). Anything else exits with status 2, naming the three. Both sports; in effect under every `PREFERENCE_ORDER`, `none` included. 900 and 300 are guesses, not tested with a viewer watching. See **How it decides** |
| `COMMERCIAL_CHANGES` | `normal` | The ad-break hop only: `never`, `normal` or `more` (case and spaces ignored; empty is `normal`). `never`: the changer does not hop away in a commercial break. `normal`: it hops only once it has been on the game 180 s, and only for a break that began after those 180 s (a break that began earlier is never hopped, however long it lasts). `more`: it hops as soon as the other rules allow. The hop at a scheduled stop (halftime, intermission) is not governed and happens under every value. Anything else exits with status 2, naming the three. Both sports; in effect under every `PREFERENCE_ORDER`. The 180 s is a guess, not tested with a viewer watching. See **Break hop** |
| `TOURNAMENT_UPSETS` | `cut_in` | `ncaam` and `ncaaw` only (not read elsewhere): `cut_in` or `head_start`, see **March**. Anything else exits with status 2 |
| `TEAM_WEIGHTING` | `1` | **Deprecated; use `PREFERENCE_ORDER=none`.** `0` still behaves as `PREFERENCE_ORDER=none` in this release, and setting the variable to any value writes one `deprecated` log line at start. `TEAM_WEIGHTING=0` together with a `PREFERENCE_ORDER` other than `none` exits with status 2 (the two contradict). It will be removed in a later release |
| `CHANGER_CHANNEL_ID` | unset | Dispatcharr id of the changer channel. Unset: nothing is switched |
| `CHANGER_DISPATCHARR_USER` / `CHANGER_DISPATCHARR_PASSWORD` | | Dispatcharr admin user for the tool (required when `DRY_RUN=0`). **Deprecated fallback:** `NCAAF_CHANGER_DISPATCHARR_USER` / `_PASSWORD` are read when the `CHANGER_` names are unset |
| `CHANGER_DISCORD_WEBHOOK` | empty | One post per switch and per upset alert. Empty: no posts. **Deprecated fallback:** `NCAAF_CHANGER_DISCORD_WEBHOOK` |
| `DISPATCHARR_URL` | `http://dispatcharr:9191` | Where the tool reaches Dispatcharr |
| `TEAMARR_URL` | `http://teamarr:9195` | Your Teamarr's host and port. `9195` is the port the author's Teamarr listens on; Teamarr's own default is unverified, so set this |
| `ESPN_BASE` | `https://site.api.espn.com` | |
| `LISTED_TEAMS_FILE` | `/config/listed-teams.txt` | Exact Teamarr names, one per line, order = priority |
| `LOG_PATH` | `/data/<sport log_name>` (`cfb-changer.jsonl` for `ncaaf`, `nhl-changer.jsonl` for `nhl`, `nba-changer.jsonl`, `ncaam-changer.jsonl`, `ncaaw-changer.jsonl`) | JSON lines, also echoed to stdout; empty string = stdout only |
| `LOGO_PATH` | `/app/<sport logo_file>` (`assets/logo.png`, `assets/logo-nhl.png`, `assets/logo-nba.png`, `assets/logo-ncaam.png`, `assets/logo-ncaaw.png`) | The file `GET /logo.png` serves |
| `SLATE_PATH` | `/data/slate.png` | Where the slate still is rendered |
| `CYCLE_S` / `DELAY_S` | `60` / `45` | Cycle length; how old the scoreboard snapshot is that decisions run on, to match the video's lag behind the data |
| `IDLE_CYCLE_S` | `120` | Sleep between cycles when the last cycle had no candidates (no live game with a channel); `CYCLE_S` otherwise. A `cadence` log line is written when it flips |
| `STREAM_MEMORY_S` | `21600` | How long a stream that a failover skipped stays at the bottom of the changer channel's list. The stream Dispatcharr last settled on for a game stays first. In-process: a restart forgets |
| `DOCKET_REFRESH_S` / `RANKINGS_REFRESH_S` | `600` / `21600` | Teamarr refresh; `RANKINGS_REFRESH_S` is the AP poll (NCAAF, NCAAM, NCAAW) or the standings (NHL; NBA with `USE_RANKS=1`) refresh |
| `FFMPEG_BIN` | `ffmpeg` | ffmpeg binary, used by the break detector (`breaks.py`) and the slate stream (`slate.py`) |
| `TZ_ET` | `America/New_York` | ESPN's `dates` are Eastern days |
| `API_BIND` / `API_PORT` | `0.0.0.0` / `8787` | The control API (`api.py`). No authentication: reach it only over the Docker network |

Log events (`start` names the `sport` and the `preference_order`; `rankings` carries `source: "ap" | "standings"`; every `cycle` carries `team_weighting`):
`start`, `deprecated`, `conference_config`, `conference_ids_missing`, `docket`, `rankings`, `cycle`, `switch`, `upset_alert`, `stream_learned`, `cadence`, `pin`, `unpin`, `api_start`,
`api_request`, the break-detection events (`break_signal`, `video_event`, `detector_*`), and the errors `espn_error`,
`docket_error`, `dispatcharr_error`, `discord_error`, `config_error`, `cycle_error`, `api_error`, plus `stop`. No URLs and no
secrets by design (`redact()` on every line; clients never return URL fields).

## Upgrading from 0.2.0 (unreleased, on `dev`)

- **College football and hockey decide exactly as in 0.2.0** for every configuration 0.2.0 accepts. Three things differ at
  start-up and in the log: `LISTED_CONFERENCES` now accepts `;` groups (0.2.0 exited with status 2); the words `ncaa_tournament`
  and `conference_finals` in `PREFERENCE_ORDER` are accepted and ignored with one `preference_words_ignored` line (0.2.0 exited
  with status 2); and the `conference_config` log line gains a `groups` key.
- The `start` log line's `params` gain six keys for every sport (`shield_late_s`, `fewer_keep_period`, `conference_groups`,
  `march`, `tournament_upsets`, `tournament_upset_seed_gap`), each at a value that means "as before" where the sport does not
  use it.
- New: `SPORT=nba`, `ncaam` and `ncaaw`, `TOURNAMENT_UPSETS`, `midmajor` and conference aliases for basketball. See **Five
  sports**. Nothing needs changing in an existing football or hockey container.

## Upgrading from 0.1.0

- New optional settings: `PREFERENCE_ORDER`, `LISTED_CONFERENCES`, `CONFERENCE_PREFERENCE` and `CONFERENCE_HEAD_START` (see
  **Environment**). With none of them set, the ranking and the log values are those of 0.1.0 (`tier` 0 listed team, 1 ranked,
  2 other). With these four unset, what the changer does differs by the hop at a scheduled stop, which is always on (see **Break hop**);
  the next bullet lists the other differences from 0.1.0.
  `Scored.inputs` in the `cycle` line gains `home_conf`, `away_conf`, `home_record`, `away_record` and
  `listed_conference_teams`, whatever is set.
- New optional settings `CHANNEL_CHANGES` and `COMMERCIAL_CHANGES`. Unset, both are `normal`. Against 0.1.0 there are three changes
  in what the changer does with nothing set: the hop at a scheduled stop (see above; it has no setting), the 180 s on-game
  wait before an ad-break hop (`COMMERCIAL_CHANGES=normal`; `more` removes it), and a game that has resumed while its status
  still says the stop no longer counting as in a break on that status alone (no setting; see **Break hop**). `CHANNEL_CHANGES=normal` leaves the dwell at
  600 s and the meaning of decided as they were.
- `TEAM_WEIGHTING` is deprecated. Use `PREFERENCE_ORDER=none`. `TEAM_WEIGHTING=0` still works in this release and writes a
  `deprecated` log line at start; it will be removed in a later release. If both are set and they disagree
  (`TEAM_WEIGHTING=0` with a `PREFERENCE_ORDER` other than `none`), start-up stops.
- `USE_RANKS` is unchanged.

## How it decides

Each cycle (60 s):

1. ESPN scoreboard (today in New York time) gives each game's score, clock, period, win probability and rank.
2. Teamarr's managed channels (refreshed every 10 min) give the **docket**: ESPN event id to Dispatcharr event channel. A game
   with no channel is never a candidate.
3. Every live game that has a channel is scored: **level** (listed team, ranked, other, and `upsets` when you write it; a
   *decided* game drops to other), then **leverage** inside the level. The log field is still called `tier`.
4. The decision runs on a snapshot `DELAY_S` old. Rules in order: a pin overrides everything; when the current game has ended
   or is at its scheduled stop (halftime; the NHL's intermissions) and is not the top pick, switch freely (to the top pick, or,
   when the top pick is itself at its stop, to the best other game in play); lock-in; at its scheduled stop and on top, hop to
   the best other game in play, any tier (see Break hop); break hop (below); the upset cut-in (only with `upsets` in
   `PREFERENCE_ORDER`, see below); dwell; then hysteresis.
5. One `cycle` line is logged. On a switch, unless `DRY_RUN=1`: set the changer channel's streams to the pick's event-channel
   streams (a stream that failed over recently goes last), and if the channel is running, `POST /proxy/ts/change_stream` so the
   viewer's connection survives. Post to Discord.

**The formula.** All numbers are fields of `Params` in `leverage.py`; the NHL overrides some (see **Five sports**).

- **Level (`tier` in the log):** a game's level is the first word of `PREFERENCE_ORDER` it qualifies for, and the levels are
  numbered by position in the order. `listed_teams`: a listed team (your file) plays. `ranked_teams`: either side in the AP top
  25 (NHL: both sides in a playoff spot). `upsets`: the game is an upset in progress (the definition under **Upset alert**
  below). `listed_conferences`: a team of a listed conference plays (**Listed conferences** below). A game that qualifies for
  none, and every decided game, is "everyone else" and always last. The default order is
  `listed_teams,ranked_teams,listed_conferences`, but a word takes a level only while it can qualify a game: with no
  conference listed, `listed_conferences` takes none, and with nothing set the levels are listed 0 (`tier_word` "listed team"),
  ranked 1 ("ranked"), other 2 ("other"). `upsets` written adds a level where you put it, so with
  `upsets,listed_teams,ranked_teams` an upset is 0, listed 1, ranked 2, other 3 (`tier_word` "upset"). In college football the
  favourite of an upset is ranked, so that game already qualifies for `ranked_teams`: written after `ranked_teams`, `upsets`
  never gives a game a level of its own and only switches the upset cut-in on. Write `upsets` before `ranked_teams` to give
  upsets their own level. `ranked_teams` is always
  a level, but under `USE_RANKS=0` no game qualifies for it or for `upsets`. Listing conferences adds a level named "listed
  conference" at the position of its word (2 in the default order, which moves "other" to 3), except under
  `CONFERENCE_PREFERENCE=prefer_close_game`, which adds none. `PREFERENCE_ORDER=none` turns all of this off: every game is
  "everyone else", no game gets the both-ranked bonus, and there is no upset alert.
- **Leverage** (within a tier): `closeness * (0.4 + 0.6 * progress)`, plus 0.15 when both sides are ranked, 0.25 in overtime,
  0.20 for an upset in progress, and the conference amounts under **Listed conferences**. `progress` is the fraction of regulation played. `closeness = 1 - 2 * |wp - 0.5|`, where
  `wp` is the leader's win probability: ESPN's figure (NCAAF), else the tool's Poisson model (NHL), else a margin-based
  fallback `1 - margin / (8 + 24 * progress)`.
- **Decided:** win probability at least 0.97 (NHL 0.99), or a lead of 25 points or more, or 17 or more with under 10 minutes
  left (NHL: 4 goals or more, or 3 or more with under 10 minutes; a one-goal NHL game is never decided, because of the pulled
  goalie).
- **Late-close shield:** a listed or ranked game in the last period or overtime, within one score, outranks every other listed or
  ranked game, even one that just started. An unranked game is never shielded. The order does not change who is eligible: a
  game is shielded only if a listed team plays or it passes the ranked test, never because it is an upset. The sort is shield,
  then level, then leverage, then listed order, then event id.
- **Dwell** 10 minutes on a game before leaving it for a better one; **hysteresis**: a challenger in the same tier must beat the
  current game's leverage by 0.15 (a better tier needs no margin but still waits out the dwell); **lock-in** for the last 3 minutes of regulation when within one
  score (NCAAF 8 points, NHL 1 goal).
- **Upset alert.** A live, undecided game in the 3rd quarter or later (NHL: 3rd period) where the favourite by rank (ranked 25
  or better, the other side unranked or at least 10 spots worse, AP poll first, scoreboard rank second; NHL: seed 8 or better,
  gap 6) is strictly trailing. `leverage` gains the upset bonus, and the first cycle it is true writes one `upset_alert` log
  line and posts to Discord; one alert per game per process.
- **Upset cut-in** (only when `upsets` is written in `PREFERENCE_ORDER`). When the top pick is an upset in progress, is not the
  game on screen, and its level is better than the level of the game on screen, the changer takes it at once (reason
  `upset`), without waiting out the dwell. Pin, final and halftime switches, lock-in and the whole break-hop block keep
  precedence: the cut-in is checked after them and just before the dwell. After the cut-in the normal rules apply to the new
  game (the dwell starts then). Without `upsets` in the order there is no cut-in and no `upset` reason.

Every `cycle` log line prints the inputs (`pick.inputs`: margin, period, clock, win probability and its source, ranks,
conference ids and records, `listed_conference_teams`).

**Leaving a game: `CHANNEL_CHANGES` and `COMMERCIAL_CHANGES`.** Two independent settings, read once at start, in every sport and
under every `PREFERENCE_ORDER`. They change how long the changer stays and when it will hop. `COMMERCIAL_CHANGES`, and
`CHANNEL_CHANGES` other than `fewer`, do not change which game ranks first; `fewer` does for a listed team's lopsided game before
period 3, which keeps its listed level instead of dropping to the bottom one.

`CHANNEL_CHANGES` is about leaving for a better game. 900 and 300 are guesses; neither has been tried with a viewer watching.

| Value | What the viewer gets |
|---|---|
| `fewer` | Stays on a game 900 s before a `leverage` or `better_tier` switch. Before period 3 (football's first half, hockey's first two periods) a game in which a listed team plays is not called decided because of win probability alone, so a lopsided listed game keeps its listed level and the changer does not leave it for a ranked one. A margin of `decided_margin_any` (25; NHL 4), `decided_min_margin` and the late-margin rule still decide it, and so does the win probability once ESPN's status says the scheduled stop (halftime, the intermission): the game is left at its stop as any decided game is, and it is not returned to at the kickoff. From period 3 on, as `normal` |
| `normal` | The dwell is 600 s; decided is as it always was |
| `more` | The dwell is 300 s; decided is as it always was |

The listed-team test is the one the `listed_teams` word uses, so with `PREFERENCE_ORDER=none` there is no listed team and the
rule does nothing, and a game with no listed team is never affected. One function (`leverage.decided`) takes the fact, and
every caller of it (the level, `Scored.decided`, the late-close shield and the upset test) passes the same one for the same game
in the same cycle. The `only_listed` hold-out does not call it: it looks at which teams and conferences play, not at whether the
game is decided. Hysteresis, lock-in and the upset cut-in are unchanged.

Under `fewer` a kept game can go in and out of decided as its margin crosses `decided_margin_any` (the margin rule is not
suspended), and so the changer can leave and come back to it; under `normal` the same game is decided on both sides of that margin and is not shown. In hockey the keep rule
has no effect at real scoring rates (the default is 3.0 goals per team per 60 minutes, and the runner replaces it with the
league's own rate from the standings): a lead does not reach the win probability that would decide it before the third period,
so there is nothing to keep. An independent review measured that a 3-goal lead reaches 0.99 before period 3 only at or below
about 2.0 goals per team per 60 minutes. It is the same rule as football's and is not special-cased.

`COMMERCIAL_CHANGES` is about the ad-break hop only (see **Break hop**). The hop at a scheduled stop is not governed by it.

| Value | What the viewer gets |
|---|---|
| `never` | No hop away in a commercial break, ever. The cycle line says `commercial_changes_never` when one would have fired |
| `normal` | The ad-break hop fires only when the changer has been on the current game at least 180 s, however it got there: a switch, a return from a scheduled stop, a return from an earlier hop, or the first pick after start, **and** only for a break that began after those 180 s. A break that began while the wait was running is never hopped, however long it lasts; a later, new break on the same stay is. The interval (`hop_min_interval_s`, 180) and the stay (`hop_min_stay_s`, 90) apply as before. The cycle line says `on_game_wait` while the wait runs and `break_began_in_wait` once it has run out but the break is one that began during it |
| `more` | No wait after arriving: the ad-break hop fires at once, as before the setting existed. One thing differs under every value, `more` included: a game that has resumed after its scheduled stop is not in a break on its status alone |

Under `never`, and under `normal` inside the wait, the changer cannot leave on the end-of-half play (the ad-break hop would have),
so leaving at halftime waits for ESPN's status to say the scheduled stop, which can be later than the end-of-half play.

**Listed conferences** (college football and college basketball; `LISTED_CONFERENCES`). A game's *count* is how many of its two teams are in a
listed conference: 0, 1 or 2. Two teams of two different listed conferences count 2, as two teams of one do. ESPN's
conference id comes with each team on the scoreboard (`docs/espn-fields.md`). The three `CONFERENCE_PREFERENCE` values are
three answers to one complaint: game A, two teams of an unlisted conference, tied with 5:00 left in the 4th (leverage about
0.95), and game B, two unranked teams of a listed conference, 17-10 midway through the 2nd (about 0.31), no listed or ranked
team in either. With nothing listed the changer shows A.

- **`prefer_conference`** (default). `listed_conferences` is a level: an undecided game with count 1 or 2 is in it, after listed
  teams and ranked teams in the default order, before everyone else. B is shown until it is decided, then A. A game with
  count 2 also gets 0.15 added to its leverage (`both_conference_bonus`, the size of the both-ranked bonus), in whatever level
  it lands, so it beats a count-1 game of the same level that is otherwise level.
- **`prefer_close_game`**. No conference level. A game with count 2 gets `CONFERENCE_HEAD_START` (default 0.30) added to its
  leverage, a game with count 1 gets half of it. With the default A is still shown (0.31 + 0.30 is less than 0.95); with a
  head start of 0.8, or when A and B are nearly level, B is.
- **`only_listed`**. The levels of `prefer_conference`, plus a filter. A *holder* is a live game with a channel that has a listed
  team or a team of a listed conference and is not at its scheduled stop (halftime). While at least one holder exists, every
  game with neither is left out of the ranking, so B is shown, and B stays shown when it is decided, while it is live. A game
  that is decided but has a listed team or a listed-conference team stays in the ranking. With no holder every game is ranked
  as usual: A alone is shown. The exception is the stop: a holder at halftime is not a holder, so A is ranked again and the
  halftime hop takes it (`hop_halftime`); when B's status moves on, A leaves the ranking and the changer goes back to B.
  When a holder appears (a listed game goes live) the game on screen that is now left out is gone from the ranking and the
  changer leaves it at once, close finish or not; the dwell does not apply. An upset alert is raised only for a game that
  is in the ranking. A pinned game stays in the ranking, so a pin overrides the filter.

A game whose only claim is its conference is never shielded by the late-close shield: B tied and late would not outrank a
listed team's game that just kicked off. `PREFERENCE_ORDER=listed_conferences,listed_teams,ranked_teams` puts the conference
level above the listed teams; with the default order a ranked team of an unlisted conference still comes before B. The
break hop uses the same numbering: from a conference-level game it goes to a listed, ranked or conference-level game in play,
not to an "everyone else" game. With `SPORT=nhl`, `PREFERENCE_ORDER=none` or `TEAM_WEIGHTING=0`, the conference settings
are ignored and one `conference_config` line says so. Once per process, if conferences are listed and a cycle has live games
and none of them carries a conference id, `conference_ids_missing` is logged (ESPN changed the field, or it is absent while a
game is live; this was not observed).

## Control API

`ChangerApi` (stdlib `ThreadingHTTPServer`, **no authentication**, Docker network only). One `api_request` log line per request
(method, path, status, milliseconds; never the body). The image has no `curl`; run these from any container on the same network.

| Endpoint | Does |
|---|---|
| `GET /healthz` | `{"ok": true}` |
| `GET /state` | the runner's state as JSON (current game, pin, last cycle) |
| `POST /pin` | body `{"event_id": "4018...", "minutes": 30}` (1 to 1440); 204, or 400 on a bad body or an event not on the docket |
| `DELETE /pin` | clear the pin; 204 |
| `GET /logo.png` | the channel logo, `Cache-Control: public, max-age=86400` |
| `GET /slate.ts` | the slate as a live MPEG-TS stream until the client disconnects; 404 if no slate is configured |

```sh
curl -s http://changer-ncaaf:8787/state
curl -s -X POST http://changer-ncaaf:8787/pin -H 'Content-Type: application/json' \
     -d '{"event_id": "401856724", "minutes": 30}'      # event ids are in the cycle log's "pick" and "alternatives"
curl -s -X DELETE http://changer-ncaaf:8787/pin
```

## Five sports

One image, one container per sport. `sport.py` holds a frozen `Sport` per profile; `SPORT` picks it (`ncaaf` is the default). Every
sport-specific number is a `Sport` field or a field of `Sport.params`; the pure leverage functions read the period arithmetic from
`game.rules`, which the scoreboard parser fills from the profile.

| Field | `ncaaf` | `nhl` |
|---|---|---|
| `title` (slate), `channel_word` (logo) | `NCAAF CHANGER`, `NCAAF` | `NHL CHANGER`, `NHL` |
| `scoreboard_path`, `scoreboard_params` | `/apis/site/v2/sports/football/college-football/scoreboard`, `{"groups": "80"}` | `/apis/site/v2/sports/hockey/nhl/scoreboard`, `{}` |
| `scoreboard_days_back` | 0 (`dates=YYYYMMDD`, today ET) | 1: the previous Eastern day is fetched too, in its own GET, but only before 04:00 ET (games that start late run past midnight). ESPN rejects a date range (HTTP 400) |
| `rankings_path` | `/apis/site/v2/sports/football/college-football/rankings` (AP) | none |
| `standings_url` | none | `https://site.web.api.espn.com/apis/v2/sports/hockey/nhl/standings` (own client, 1 connection, connect 5 s, read 10 s) |
| `teamarr_league` | `college-football` | `nhl` |
| `period_s`, `regulation_periods` | 900, 4 | 1200, 3 |
| `break_status_id`, `break_midgame` | `23` (halftime, once) | `22` (end of period, intermission, after every period) |
| `period_label` | `Q` | `P` |
| `end_plays` | `End Period`, `End of Half`, `End of Game` | `Period End`, `End of Game` (play names sampled live 2026-11-02) |
| `hop_break_types` | `Timeout`, `End Period`, `End of Half`, `End of Game` | `Stoppage`, `Period End`, `End of Game` |
| `log_name`, `logo_file` | `cfb-changer.jsonl`, `assets/logo.png` | `nhl-changer.jsonl`, `assets/logo-nhl.png` |
| `Params` overrides | none | `decided_wp` 0.99, `decided_min_margin` 2, `decided_margin_any` 4, `decided_margin_late` 3, `decided_late_s` 600, `lock_in_margin` 1, `shield_period` 3, `shield_margin` 1, `upset_period` 3, `upset_rank_gap` 6, `top_rank` 8, `both_ranked_rank` 4, `ranked_needs_both`, `hop_after_by_signal` `{score: 45, halftime: 0}`, `wp_model` `poisson` |

### Basketball

The three basketball profiles share one shape. All are `sport.py` values; every number in the second table is a **starting
guess, to be tuned from the logs**, not a measured result.

| Field | `nba` | `ncaam` | `ncaaw` |
|---|---|---|---|
| `title`, `channel_word` | `NBA CHANGER`, `NBA` | `NCAAM CHANGER`, `NCAAM` | `NCAAW CHANGER`, `NCAAW` |
| `scoreboard_path` | `/apis/site/v2/sports/basketball/nba/scoreboard` | `.../basketball/mens-college-basketball/scoreboard` | `.../basketball/womens-college-basketball/scoreboard` |
| `scoreboard_params`, `scoreboard_days_back` | `{}`, 1 | `{"groups": "50", "limit": "400"}`, 1 | same as `ncaam` |
| `rankings_path` | none | `.../mens-college-basketball/rankings` (AP) | `.../womens-college-basketball/rankings` (AP) |
| `standings_url` | `https://site.web.api.espn.com/apis/v2/sports/basketball/nba/standings` | none | none |
| `teamarr_league` | `nba` | `mens-college-basketball` | `womens-college-basketball` |
| `period_s`, `regulation_periods`, `period_label` | 720, 4, `Q` | 1200, 2, `H` | 600, 4, `Q` |
| `break_status_id`, `break_midgame` | `23`, true (**assumed**) | same | same |
| `end_plays` | `End Period`, `End Game` | same | same |
| `hop_break_types` | `Timeout`, `End Period`, `End Game` | same | same |
| `log_name`, `logo_file` | `nba-changer.jsonl`, `assets/logo-nba.png` | `ncaam-changer.jsonl`, `assets/logo-ncaam.png` | `ncaaw-changer.jsonl`, `assets/logo-ncaaw.png` |
| `has_conferences` | false | true | true |
| `use_ranks_default` | **false** | true | true |

| `Params` starting numbers | `nba` | `ncaam` | `ncaaw` |
|---|---|---|---|
| `decided_wp` | 0.97 | 0.97 | 0.97 |
| `decided_margin_any` | 30 | 30 | 30 |
| `decided_margin_late`, `decided_late_s` | 15, 300 | 15, 300 | 15, 300 |
| `lock_in_s`, `lock_in_margin` | 120, 5 | 120, 6 | 120, 6 |
| `shield_period`, `shield_margin`, `shield_late_s` | 4, 5, 300 | 2, 6, 300 | 4, 6, 300 |
| `upset_period`, `upset_rank_gap` | 3, 6 | 2, 10 | 3, 10 |
| `top_rank`, `both_ranked_rank`, `ranked_needs_both` | 6, 3, true | 25, 25, false | 25, 25, false |
| `hop_after_by_signal` | `{halftime: 0}` | same | same |
| `CHANNEL_CHANGES=fewer` keeps a listed game undecided before period | 3 | 2 | 3 |

What basketball does differently:

- **The shield is the last five minutes.** New `Params.shield_late_s` (0 = off, the period test alone, as football and hockey
  have it). When above 0 the shield also needs 300 s or less left, or overtime. A men's second half is 20 minutes.
- **A basket is not a break.** Football's score is followed by a kickoff and an ad; a basket is not. For the three basketball
  profiles a score change does not arm the break detector. Timeouts (any play type containing "timeout": `OfficialTVTimeOut`,
  `ShortTimeOut`, `RegularTimeOut`, the NBA's `Full Timeout`), the period change, the end plays and halftime still do.
- **`CHANNEL_CHANGES=fewer`** keeps a listed team's game undecided before a period that is a profile value (new
  `Params.fewer_keep_period`: 3, and 2 for `ncaam`, whose second half is period 2). Football and hockey keep 3.
- **`USE_RANKS` defaults off for the NBA**, so the default there is the closest game. `USE_RANKS=1` turns on "both teams at
  `playoffSeed` 6 or better" as the ranked tier, read from the NBA standings as hockey's are. With ranks off (and no Poisson
  model) the NBA changer never requests the standings and opens no client for them.
- **The note.** The event's first `notes[].headline` (`NBA Cup - Group Play`, `NBA Cup Championship`, `NBA Play-In - East - 7th
  Place vs 8th Place`, a college tournament's round) is parsed for these three profiles only. It is appended to the Discord switch
  post in brackets and written as `note` in the pick's log `inputs` (the key is absent when there is none). It is a label: **no
  rule reads it**.
- For basketball, ESPN supplies a win probability on live games, so the margin fallback and the Poisson model are not used there.

### March

Only `ncaam` and `ncaaw` (profile flag `march`; `tournament_id` 22). For every other profile none of this is parsed or active, the
level numbering is unchanged, and the two words `ncaa_tournament` and `conference_finals` are accepted in `PREFERENCE_ORDER` but
ignored, with one `preference_words_ignored` line at start. **Unproven: no live March game has been seen.** The tournament id 22,
`post-season`, the `TRNMNT` type and the round wording ("... - Final", "... - 1st Round") come from one season's finished-game
samples, and the NCAA Tournament's seed in `curatedRank` likewise; every rule below is a design choice, not a measurement.

- **Parsed** (`espn.py`): `Game.conference_final` is true for a `TRNMNT` event in the `regular-season`, dated in February or
  March, with a note whose round (the text after the last " - ") is a final (the exact words are under **Conference finals**
  below) and whose two teams carry the same non-empty `conferenceId`. `Game.ncaa_tournament` is true for `post-season` and
  `tournamentId` 22 (the men's NIT is 21 and the Women's NIT 37 in the 2026 samples; neither is the tournament). In a tournament game `curatedRank.current` is the **seed**: `Side.seed` holds it (1-16) and `Side.rank` is 99.
- **Levels.** The default order for these two profiles is `listed_teams, ncaa_tournament, conference_finals, ranked_teams,
  listed_conferences`; a word left out is appended in that order. `conference_finals`: an undecided conference final comes after a
  listed team's game and before everything else (earlier rounds get no rule). `ncaa_tournament`: every undecided NCAA Tournament
  game, all equal. In such a game ranks do nothing (no ranked level, no both-ranked bonus, no poll upset) and neither do
  conferences (no level, bonus or head start); `only_listed` never drops it. Both are shield-eligible. Other events that day (the NIT and
  the like) fall to the levels below. A decided game of either kind is "other". The numbering of the college profiles
  therefore changes (the March levels sit in it); `tier_word` says "NCAA tournament", "conference final" and "tournament upset".
- **Seed upset.** Live, at or after `upset_period` (men's: period 2; women's: period 3), not at halftime, not decided, both seeds
  known, the worse seed at least `tournament_upset_seed_gap` (5) worse and strictly leading. It sets the `upset` flag (the 0.20
  bonus and the Discord alert, which names the seeds: `(12) AAA 45 – (5) BBB 41, H2 12:03`). It does not depend on `USE_RANKS`.
- **`TOURNAMENT_UPSETS`.** `cut_in` (default): a level directly above `ncaa_tournament` holds tournament games with a seed upset on,
  and the upset cut-in (otherwise only with `upsets` written) fires for it: the top pick is such a game at a better level than the
  game on screen, so it is taken before the minimum stay, after lock-in, with reason `upset`. A listed team's game keeps
  precedence through its level. This cut-in never takes the changer off a game that is shielded (the ordinary rules decide then), and
  after one it cannot fire again until `dwell_s` has passed, so two games trading a lead do not bounce the changer every minute.
  `head_start`: no such level; the `upset` bonus only.
- **Conference finals** are recognised by any of the event's note headlines whose round, compared without case, is `Final`, `Finals`,
  `Championship` or `Championship Game`, with the teams in one conference, and only for games dated in February or March (a
  November event's "Final" is not one). A semifinal never counts. Odd shapes in these fields (a `notes` that is not a list, say) are
  treated as absent and never stop the rest of the scoreboard from parsing.
- **Other post-season games** (the NIT and the like): `curatedRank` is not read as a poll rank (`Side.rank` is 99) and gives no seed;
  the AP poll still applies to such a game as to any other.
- The pick's log `inputs` carry `home_seed` and `away_seed` for tournament games (absent otherwise).

**Unproven:** halftime's status id in basketball (`23` is assumed, as football; it was not seen live); what `curatedRank` holds in an
NIT game beyond one season (99 in the sixteen men's and two women's NIT games sampled from March 2026; it is not read there either way); every number in the table
above; the NBA's play types (one game was sampled); the AP poll and conference ids on the college feeds come from one
season's samples.

**Conference aliases** (basketball names only): `MAAC` and `Metro Atlantic Athletic Conference` (13), `Atlantic 10` and `A-10` (3),
`WAC` and `Western Athletic Conference` (30; ESPN's list calls it UAC, its March notes say "WAC"), `ASUN` (46), `America East` (1) and
`C-USA` (11) resolve like the short name, case-insensitively. Football has no aliases.

**Conference groups.** With `;` in `LISTED_CONFERENCES` each group is its own level, in the order written, at the place
`listed_conferences` holds in `PREFERENCE_ORDER`; `tier_word` is then "listed conference 1", "listed conference 2" and so on (with
one group it stays "listed conference"). A game's conference level is the best group either of its teams is in. `Params.conferences`
stays the flat union of all groups, so the count, the both-teams bonus (two teams in two different groups still count 2),
`prefer_close_game` and `only_listed` work as before across all of them; groups matter only where conferences are a level
(`prefer_conference`, `only_listed`). No conference level is shielded. The `conference_config` log line gains `groups`.

**NHL win probability (Poisson).** ESPN publishes none for hockey (`home_wp` is always absent), so with `wp_model="poisson"` and no
ESPN figure `closeness` comes from `hockey_leader_wp(margin, seconds_left, lam_per_60)` in `leverage.py`. Each side expects
`mu = lam * seconds_left / 3600` more goals in regulation. `D` = trailer's goals minus leader's goals is Skellam(mu, mu):
`P(D = k) = sum_j Poisson(j + k; mu) * Poisson(j; mu)` (j cut at 20). The leader's win probability is
`P(D < margin) + 0.5 * P(D == margin)`: a tie goes to overtime, a coin flip. A tied game is 0.5; overtime and shootout are 0.5
too (closeness 1, the overtime bonus does the rest). `seconds_left` is `(3 - period) * 1200 + clock`; at an intermission the clock
reads 0 and the period is the one just played. One goal up with 20 minutes left is 0.762. This model is the tool's own and has not
been checked against outcomes. `Scored.inputs` carries `home_wp` (the home side's) and `wp_source` (`poisson`, `espn`, or null).

**Standings.** Every `RANKINGS_REFRESH_S` the NHL changer GETs the standings: `ranks` = each team's `playoffSeed` (missing teams
count as 99) and `Params.goals_per_60` = sum of `pointsFor` / sum of `gamesPlayed` (a team plays one 60-minute game per game; the
previous value stays when nothing has been played, default 3.0). Tier RANKED needs both sides at seed `top_rank` (8) or better
(`ranked_needs_both`; NCAAF: either side). The both-ranked bonus needs both at `both_ranked_rank` (4). The `rankings` log line
carries `source`, `ranked` (teams with seed at most `top_rank`) and `goals_per_60`.

**`PREFERENCE_ORDER=none`** (every sport). `listed_index` is `len(listed)` for every channel and every team's rank reads 99, so
every game is level "other" (number 2, as before) with no both-ranked bonus and no upset alert, and the late-close shield
protects any close, undecided late game (not only listed or ranked ones). The NHL's standings are still fetched, for lambda (the NBA's are not: nothing would read them). Every
`cycle` line carries `team_weighting`, `false` for this setting. The old name for it, `TEAM_WEIGHTING=0`, is deprecated: it still
does the same and writes a `deprecated` log line at start.

## Break detection

`breaks.py` finds commercial breaks on the live stream without ML. `VideoBreakDetector` runs ffmpeg
(`blackdetect=d=0.08:pix_th=0.10`, `silencedetect=n=-45dB:d=0.25`) on the stream in a daemon thread, converts stream time to wall
clock, and keeps 15 minutes of black/silence events; it restarts with 5 to 60 s backoff if ffmpeg exits. It attaches to the
changer channel's own output only while a viewer is watching, so it never keeps the channel running by itself.
`break_state(events, now, BreakParams)` is the pure rule: in a break when a black of at least 1.0 s ended within the last 45 s, or
when at least 2 events in the last 75 s have consecutive start gaps of 20 to 40 s (ad boundaries are about 30 s apart); the break
ends after 60 s with no event. ESPN side: `is_break_signal(prev, cur)` names a score change (not for the basketball profiles), period change, halftime, timeout or
end-of-period play, and `ArmedWindow` remembers it for 120 s; a signal arms the video detector and never declares a break itself.
The detector logs `detector_start`, `detector_exit`, `detector_restart`; its `in_break` feeds the break hop below. The stream URL
and ffmpeg's stderr are never logged, only counts. These thresholds were tuned on one provider's feeds in October 2026.

## Break hop

When the game on screen goes to commercial, the tool hops to the best game that is in play, same tier or better (or one with an
upset alert); when the break ends it re-ranks normally (no forced return). Deterministic, no ML.

- **Play freshness.** `Runner.last_play_seen` keeps, per live game, ESPN's `situation.lastPlay.id` and the snapshot time it last
  changed; `play_age_s()` is the seconds since. A game is **in play** when its last play changed within `hop_in_play_s` (90) and that
  play is not a break play (`hop_break_types`).
- **In a break** is judged for the game on screen only: the video detector says `in_break`, or an ESPN break signal is armed and
  that game has had no play change for `hop_after_s` (30; per signal: after a score 75, or 45 for the NHL; after halftime 0). Other
  games are never "in a break": a play gap alone is not one.
- **The rule** (`decider.py`, after halftime/final/lock-in, before dwell): current game in a break and at least
  `hop_min_interval_s` (180) since the last hop, and `COMMERCIAL_CHANGES` allows it (see below), then take the first ranked game of the same tier or better that is in play
  (reason `hop`). For `hop_min_stay_s` (90) after a hop the tool stays (`hop_stay`). After that, while on a hop destination,
  dwell and hysteresis do not apply: the best in-play game ranked above the current one is taken (`hop_rerank`; taking the top
  pick ends the hop); otherwise it holds (`hop_hold`). A destination that goes to a break hops again, subject to the interval.
  Any ordinary switch ends the hop.
- **`COMMERCIAL_CHANGES` governs this ad-break hop and nothing else**, including its exception for an upset alert from another
  tier. `never` turns it off; `normal` adds the condition that the changer has been on the game (`Decider.since`) at least
  `hop_arrival_wait_s` (180 s); `more` is the rule as written above. The hop at a scheduled stop below, its stand-ins and its
  return (`hop_halftime`, `hop_hold`, `hop_rerank`) are on and unchanged under every value. A return from a hop or a scheduled
  stop counts as arriving at the game, so under `normal` the hop that follows needs both the interval and the wait. Under
  `normal` the break must also have *begun* after the wait: a break begins at the first cycle of an unbroken run of "in a break"
  for the game on screen, and the run ends when a cycle is not in a break or the changer leaves the game. One that began while the
  wait was running is never hopped, however long it lasts (before, the hop fired the moment the wait ran out, into the tail of
  an old break, and the changer then stayed away while the game was back in play). A new break after the run has ended is hopped
  as usual.
- **A game that has resumed is not in a break on account of the halftime signal.** ESPN's status keeps saying halftime for a
  while after the second half has started (see the next entry), and the halftime signal (wait 0 s) would flag the game on
  screen as in a break from its first cycle back, so the changer left it a cycle after returning with no commercial on air. A game
  the decider counts as resumed (below) is not in a break because of the halftime status, whether that signal arms the window now
  or armed it earlier. Every other source still counts for it: the video detector, a timeout, a score, a period end. Whether a
  game has resumed is settled before the break state is built, so this holds on the very cycle it resumes. A game that is at its
  stop and has not resumed is flagged as before. When the halftime signal alone would have put the game on screen in a break and
  was set aside, the `hop` object of the `cycle` line carries `halftime_signal_ignored: true`; the key is absent otherwise.
- **Hop at a scheduled stop** (reason `hop_halftime`; football halftime, hockey intermission: ESPN status equal to the sport's
  `break_status_id`). A game is *at its stop* while ESPN's status says so, it is live, and it has not *resumed*. ESPN posts the
  second-half kickoff as a play while the status still says halftime (in 14 of 27 football halftimes in the author's logs), so
  a game is resumed once it is in play at least `stop_resume_min_s` (300 s) after the decider first saw its status say stop,
  and it stays resumed until the status no longer says stop, the game leaves the ranking, or it has not been in play for
  `stop_resume_lost_s` (240 s; one stray play late in a stop does not hold the changer on a halftime show, and a later play
  makes it resumed again). Known limit: if ESPN's stop status persists through a hockey overtime while the changer is
  elsewhere, it returns up to 300 s after the stop began. Before that, a play posted at the
  stop's start (the last play of the half, or one a little later) does not make it resumed. A decider that starts in the middle
  of a stop counts from its own start. The stop is certain, so this rule differs from the ad-break rule above. Wherever the
  tool would take the top pick because it has nothing to stay on (`initial`, `current_gone`, `final`, the free switch at
  halftime) or is on the top pick and the top pick is at its stop, it takes instead the best-ranked other game that is in play
  and not itself at its stop, whatever its tier, on the first cycle the status says stop, so a listed team's game no longer
  sits through its own halftime. Game ended, destination gone: ESPN's finished games are not ranked, so the case arrives as
  `current_gone`. When the tool has nothing to stay on and the top pick is at its stop, it takes the best other game in play,
  else the best other live game that is not at its own stop even though it has no fresh play (also `hop_halftime`, waiting on
  the top pick), else the top pick; so a game at its stop is not shown for a cycle while another live game is available. A
  game on screen that is locked in (the end of a close game) and at its stop gets no exception: it goes the same way. If the
  top pick is not at its stop, nothing changes. If no other game is in play, nothing changes. The ordinary switches
  (`better_tier`, `leverage`) do not move to a better game that is at its stop either: the changer stays on the current game
  (reason `hop_hold`) and waits for that game as below. `hop_min_interval_s` does not gate it, but it sets `last_hop_at`, so
  an ad-break hop cannot follow within the interval. Lock-in is checked first and keeps its place. It is always on, in both
  sports; there is no setting for it. The top pick is then remembered as the game waited on (`Decider.waiting_on`). The memory
  survives ad-break hops and re-ranks between other games. The game waited on is taken back (reason `hop_rerank`, after
  `hop_min_stay_s`) on its first play once it has resumed, or as soon as ESPN reports it live and no longer at its stop, if it
  ranks above the current game; once it is back it is not left again for the same stop. A game at its stop is never a
  destination of a re-rank. While waiting, a re-rank between other games needs a reason: a better level than the game on
  screen, an upset alert, or leverage at least `hysteresis` (0.15) above it, so two near-level stand-ins do not alternate; the
  waited-on game, once it is not at its stop, is always taken. Without a waited-on game (an ad-break destination) a re-rank
  has no such condition. The `hop.hopped_from` field of the `cycle` line names the game being waited on, which may be a game
  the changer was never on (the `hop_hold` case). The memory is cleared when the changer arrives at that game or at the top
  pick, on any ordinary switch, when nothing is live, and when that game leaves the ranked list. The ad-break rule is
  unchanged for every hop that is not at a scheduled stop.
- The `cycle` log line carries `hop: {current_in_break, in_play (top 5), hopped_from, ad_hop_blocked_by}`. Next to it, `in_play_all` lists every
  ranked game in play that cycle, not only the top 5 (log only; no rule reads it). `ad_hop_blocked_by`
  says why an ad-break hop that would otherwise have fired this cycle did not: `null`, `"on_game_wait"`,
  `"break_began_in_wait"` or `"commercial_changes_never"`. It is set only when the game on screen is in a break, the interval allows a hop and a destination
  exists; the decision reasons do not change and there is no new reason. The `start` line's `params` carry `channel_changes`,
  `commercial_changes` and the numbers they set (`dwell_s`, `keep_listed_until_period`, `ad_break_hop`, `hop_arrival_wait_s`).
  Params: `hop_in_play_s`, `hop_after_s`,
  `hop_after_by_signal`, `hop_min_interval_s`, `hop_min_stay_s`, `stop_resume_min_s`, `stop_resume_lost_s`, `hop_break_types` (`PlayState` is the per-game input to
  `Decider.step`).

## Slate

Off-hours still card for the changer channel when no game is on. `render_slate(lines, path)` draws the sport's title ("NCAAF CHANGER")
and up to three grey lines on navy (#0b1a33) with Pillow's built-in font; the same lines give the same bytes.
`next_kickoff_lines(games, now, tz)` makes the text ("Next kickoff Sat 12:00 ET" plus the game's short name, or "none scheduled
today"). `SlateSource` runs one `ffmpeg` per `/slate.ts` viewer (`-re`, libx264 stillimage 30 fps, silent AAC, MPEG-TS on stdout); on
a write error or disconnect it terminates the process (kill after 3 s) and reaps it. The Docker image has `ffmpeg`. The stream is
tested against a local ffmpeg; it has **not been tested as a fallback stream in a live Dispatcharr channel**.

## Limitations

- One changer channel per container: run one container per sport.
- The three basketball profiles have not yet run against a live game, and no March game has been seen live: see **Five sports**,
  "Unproven". Start them with `DRY_RUN=1` and read a night's log first.
- No persistence across restarts: the current pick, dwell timers, pins and stream memory are forgotten.
- ESPN only, and only its undocumented endpoints; there is no fallback if they change. Whether ESPN tolerates one more client
  polling every 20 to 60 seconds is unknown (no terms of service were reviewed); treat it as a risk.
- The NHL win-probability model is the tool's own Poisson model and has not been checked against outcomes.
- Break detection is a heuristic tuned on one provider's feeds in October 2026. Expect false hops, and missed breaks on feeds
  without black frames or silence between ads.
- The in-place cut is a raw splice. A client that plays the stream directly (a TV app) shows about 5 seconds of frozen
  video, resyncs audio first, then recovers (measured once). **A browser does not recover**: Emby's web player remuxes the
  stream into HLS with the video copied as-is, and at the splice its segmenter stops emitting segments until the player gives
  up and reloads, about 80 seconds of black (measured 2026-11-03 in Firefox via Emby Web). Watch the changer channel on a
  direct-play client, or expect to reload after each switch in a browser. The fix is for the tool to produce its own
  continuous output with regenerated timestamps; not built.
- While the changer channel is watched it uses one provider connection. There is no awareness of a provider's connection cap.
- Day boundaries are US Eastern.
- The control API has no authentication.
- Tested against Dispatcharr 0.32.0 only. Teamarr's version and the shape of `/api/v1/channels/managed` are verified only
  against the author's instance.

## Develop and test

```sh
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest -q -W error  # warnings are errors; leaked sockets/files fail the suite
.venv/bin/python assets/make_logo.py    # regenerate assets/logo.png; add --sport nhl for assets/logo-nhl.png
DRY_RUN=1 LOG_PATH= LISTED_TEAMS_FILE=config/listed-teams.example.txt TEAMARR_URL=http://localhost:9195 \
    .venv/bin/python -m whiparound
```

Tests use recorded ESPN responses in `tests/fixtures/` and sockets bound to `127.0.0.1` on ephemeral ports. One slate test needs
`ffmpeg` and is skipped when it is absent. `dispatcharr.TOKEN_PATH` (`/api/accounts/token/`) is Django SimpleJWT's default; confirm it
against your Dispatcharr's `urls.py` before the first real switch.

## Contributing

Issues and pull requests are welcome on GitHub. A change must keep `pytest -q -W error` green. Bug reports are most useful with the
`cycle` log lines around the problem: they carry every input and, by design, no URLs or secrets.

## Releasing

1. Set `version` in `pyproject.toml` (SemVer; the single source of the version).
2. In `CHANGELOG.md`, move the `Unreleased` entries under a new heading `X.Y.Z - YYYY-MM-DD`.
3. Commit, then tag: `git tag vX.Y.Z`.
4. Push the commit and the tag: `git push origin main vX.Y.Z`.
5. The `release` workflow builds the multi-arch image and pushes it to `ghcr.io/<owner>/whiparound` as `X.Y.Z`, `X.Y` and `latest`.

Between releases, every push to the `dev` branch runs the tests and, if they pass, publishes the same multi-arch image as
`ghcr.io/<owner>/whiparound:dev` (and `dev-<short sha>`), by the `dev-image` workflow. It never moves `latest` or a version tag.
`dev` is what the next release will be; it has passed the tests and may not have seen a live game day.

## Credits

Inspired by the Game Changer feature of mlbserver. Built for Dispatcharr and Teamarr, which are separate projects with their own
authors; this tool is not affiliated with either.

## Licence

[MIT](LICENSE). Copyright (c) 2026 floppy-disk.
