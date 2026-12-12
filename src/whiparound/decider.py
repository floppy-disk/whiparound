"""The switching rules (spec Q5, Q17): a pure state machine over already-ranked, already-delayed candidates."""
from dataclasses import dataclass
from datetime import datetime

from .leverage import Params, PlayState, Scored, seconds_remaining


@dataclass(frozen=True)
class Decision:
    pick: Scored | None
    switched: bool
    reason: str
    previous: str | None
    hopped: bool = False


class Decider:
    def __init__(self, params: Params):
        self.p = params
        self.current: str | None = None
        self.since: datetime | None = None
        self.pinned: str | None = None
        self.pin_until: datetime | None = None
        self.hopped_from: str | None = None   # set while on a break-hop destination (dwell and hysteresis do not apply)
        self.last_hop_at: datetime | None = None
        # The game being waited out at its scheduled stop while the changer is elsewhere (set by _stop_hop). It outlives
        # ad-break hops and re-ranks between other games; see step() for when it is cleared.
        self.waiting_on: str | None = None
        # Scheduled stops, as the decider has seen them: when it first saw each ranked, live game whose status says stop,
        # and which of those have resumed (in play at least `stop_resume_min_s` after that, and not lost again: no play for
        # `stop_resume_lost_s`). All are forgotten when the
        # status no longer says stop or the game leaves the ranking. A decider that starts in the middle of a stop sees
        # `stop_since` = now, so a kickoff within `stop_resume_min_s` of a process start is not treated as resumed until the
        # status moves.
        self.stop_since: dict[str, datetime] = {}
        self.resumed: set[str] = set()
        self.stop_last_in_play: dict[str, datetime] = {}   # when each such game was last seen in play
        # Why an ad-break hop that would otherwise have fired this step did not (COMMERCIAL_CHANGES): None, "on_game_wait",
        # "break_began_in_wait" or "commercial_changes_never". Reset at the start of every step; the runner logs it.
        self.hop_blocked: str | None = None
        # When the break the game on screen is in began: the first step of an unbroken run of `in_break` for the current
        # game. None when it is not in a break. Forgotten when the changer leaves the game (see `_take`).
        self.break_since: datetime | None = None
        # When the last tournament seed-upset cut-in fired: another waits until `dwell_s` has passed (two games trading a lead
        # must not take the changer back and forth every cycle).
        self.tournament_cut_at: datetime | None = None

    def pin(self, event_id: str, until: datetime) -> None:
        self.pinned, self.pin_until = event_id, until

    def unpin(self) -> None:
        self.pinned, self.pin_until = None, None

    def _take(self, pick: Scored | None, now: datetime, reason: str) -> Decision:
        prev = self.current
        if pick is None:
            self.current, self.since, self.hopped_from, self.waiting_on, self.break_since = None, None, None, None, None
            return Decision(None, prev is not None, reason, prev)
        switched = pick.event_id != prev
        if switched:
            self.current, self.since, self.break_since = pick.event_id, now, None
            if not reason.startswith("hop"):
                self.hopped_from, self.waiting_on = None, None
            elif pick.event_id == self.waiting_on:
                self.waiting_on = None
        return Decision(pick, switched, reason, prev, reason in ("hop", "hop_rerank", "hop_stay", "hop_halftime"))

    def track_stops(self, now: datetime, ranked: list[Scored], in_play: dict[str, bool]) -> None:
        """Update `stop_since` and `resumed` from this cycle's ranking and which games are in play. `step` calls it, and the
        runner calls it first, so the break signals it builds for the game on screen already know whether that game has
        resumed *this* cycle. Calling it twice for the same `now` and the same facts changes nothing."""
        stopped = {s.event_id for s in ranked if s.game.halftime and s.game.live}
        for eid in set(self.stop_since) - stopped:
            del self.stop_since[eid]
            self.stop_last_in_play.pop(eid, None)
        self.resumed &= stopped
        for eid in stopped:
            since = self.stop_since.setdefault(eid, now)
            if in_play.get(eid, False):
                self.stop_last_in_play[eid] = now
                if (now - since).total_seconds() >= self.p.stop_resume_min_s:
                    self.resumed.add(eid)
            elif eid in self.resumed and (now - self.stop_last_in_play.get(eid, since)).total_seconds() >= self.p.stop_resume_lost_s:
                self.resumed.discard(eid)    # the plays stopped coming: it was a stray play, not a restart

    def _at_stop(self, s: Scored, play_state: dict[str, PlayState] | None) -> bool:
        """The game is at its scheduled stop: ESPN's status says so, it is live, and it has not resumed (see
        `track_stops`). Without play state the status alone decides."""
        if not (s.game.halftime and s.game.live):
            return False
        return play_state is None or s.event_id not in self.resumed

    def _worth_a_cut(self, better: Scored, cur: Scored) -> bool:
        """While waiting out a stop, a game other than the waited-on one replaces the stand-in only for a reason: a better
        level, an upset alert, or leverage at least `hysteresis` above."""
        return better.tier < cur.tier or better.upset or better.leverage - cur.leverage >= self.p.hysteresis

    def _hop_target(self, cur: Scored, ranked: list[Scored], play_state: dict[str, PlayState],
                    above_only: bool = False) -> Scored | None:
        """The best-ranked other game in play that is the same tier as the current one or better, or an upset alert
        (which may come from any tier). With `above_only`, only games ranked above the current one count."""
        for s in ranked:
            if s.event_id == cur.event_id:
                if above_only:
                    return None
                continue
            ps = play_state.get(s.event_id)
            if (s.tier <= cur.tier or s.upset) and ps is not None and ps.in_play and not self._at_stop(s, play_state):
                return s
        return None

    def _stop_hop(self, now: datetime, cur_id: str | None, ranked: list[Scored],
                  play_state: dict[str, PlayState], fallback: bool = False) -> Decision | None:
        """The top pick is at its scheduled stop (see `_at_stop`) and the changer has nothing better to stay on: take the
        best-ranked other game that is in play, whatever its tier, and wait out the top pick. A game that is itself
        at its stop is not a destination. A scheduled stop is certain, so `hop_min_interval_s` does not gate this; it
        does count as a hop for the interval that gates ad-break hops."""
        top = ranked[0] if ranked else None
        if top is None or not self._at_stop(top, play_state):
            return None
        for s in ranked:
            ps = play_state.get(s.event_id)
            if s.event_id != cur_id and s.game.live and not self._at_stop(s, play_state) and ps is not None and ps.in_play:
                return self._leave_stop(now, top, s)
        if fallback:
            # Never move to a game at its stop when another live game is not: the best-ranked one without a fresh play.
            for s in ranked:
                if s.event_id != cur_id and s is not top and s.game.live and not self._at_stop(s, play_state):
                    return self._leave_stop(now, top, s)
        return None

    def _leave_stop(self, now: datetime, top: Scored, dest: Scored) -> Decision:
        self.hopped_from = self.waiting_on = top.event_id
        self.last_hop_at = now
        return self._take(dest, now, "hop_halftime")

    def _take_top(self, now: datetime, ranked: list[Scored], reason: str, cur_id: str | None,
                  play_state: dict[str, PlayState] | None) -> Decision:
        """Take the top pick because there is nothing to stay on, unless it is at its scheduled stop and another live
        game is available: the best one in play, else the best one that is not at its own stop (then that game,
        `hop_halftime`, waiting on the top pick)."""
        if not ranked:
            return self._take(None, now, "nothing_live")
        if play_state is not None:
            hop = self._stop_hop(now, cur_id, ranked, play_state, fallback=True)
            if hop is not None:
                return hop
        return self._take(ranked[0], now, reason)

    def _track_break(self, now: datetime, play_state: dict[str, PlayState]) -> None:
        """Remember when the break the game on screen is in began (`break_since`): the first step of an unbroken run of
        `in_break`. A step with no break ends the run; leaving the game does too (`_take`)."""
        ps = play_state.get(self.current) if self.current is not None else None
        if ps is None or not ps.in_break:
            self.break_since = None
        elif self.break_since is None:
            self.break_since = now

    def _ad_hop_blocked(self, now: datetime) -> str | None:
        """COMMERCIAL_CHANGES: the reason the ad-break hop may not fire now, or None. `since` is when the changer arrived on
        the game, however it got there. Under a wait, only a break that began after the wait ran out is hopped: one that
        began while it was running is not, however long it lasts. Not asked at a scheduled stop (`_stop_hop`), which the
        setting does not govern."""
        if not self.p.ad_break_hop:
            return "commercial_changes_never"
        wait = self.p.hop_arrival_wait_s
        if wait > 0 and self.since is not None:
            if (now - self.since).total_seconds() < wait:
                return "on_game_wait"
            if self.break_since is not None and (self.break_since - self.since).total_seconds() < wait:
                return "break_began_in_wait"
        return None

    def step(self, now: datetime, ranked: list[Scored], play_state: dict[str, PlayState] | None = None) -> Decision:
        self.hop_blocked = None
        by_id = {s.event_id: s for s in ranked}
        top = ranked[0] if ranked else None
        if play_state is not None:
            self.track_stops(now, ranked, {eid: ps.in_play for eid, ps in play_state.items()})
            self._track_break(now, play_state)
        if self.waiting_on is not None and self.waiting_on not in by_id:
            self.waiting_on = None    # the game waited on has ended or left the list

        if self.pinned is not None:
            if self.pin_until is not None and now >= self.pin_until:
                self.unpin()
            elif self.pinned in by_id:
                return self._take(by_id[self.pinned], now, "pinned")

        if self.current is None:
            return self._take_top(now, ranked, "initial", None, play_state)
        cur = by_id.get(self.current)
        if cur is None:
            return self._take_top(now, ranked, "current_gone", self.current, play_state)
        on_top = top is None or top.event_id == cur.event_id
        if on_top:
            self.waiting_on = None    # the game on screen is the top pick

        locked = (cur.game.period >= cur.game.rules.regulation_periods and seconds_remaining(cur.game) < self.p.lock_in_s
                  and cur.game.margin <= self.p.lock_in_margin)

        if not on_top:
            if cur.game.state == "post":
                return self._take_top(now, ranked, "final", cur.event_id, play_state)
            if self._at_stop(cur, play_state):
                # If the top pick is itself at its stop, a game in play is better than waiting for it.
                return self._take_top(now, ranked, "halftime", cur.event_id, play_state)

        if locked:
            return self._take(cur, now, "still_best" if on_top else "lock_in")

        # After lock-in, before the ad-break hop (at halftime the runner also flags the game on screen as in a break).
        if play_state is not None and on_top and self._at_stop(cur, play_state):
            hop = self._stop_hop(now, cur.event_id, ranked, play_state)
            if hop is not None:
                return hop

        if play_state is not None:
            ps_cur = play_state.get(cur.event_id)
            interval_ok = (self.last_hop_at is None
                           or (now - self.last_hop_at).total_seconds() >= self.p.hop_min_interval_s)
            if ps_cur is not None and ps_cur.in_break and interval_ok:
                dest = self._hop_target(cur, ranked, play_state)
                if dest is not None:
                    self.hop_blocked = self._ad_hop_blocked(now)
                    if self.hop_blocked is not None:
                        dest = None
                if dest is not None:
                    self.hopped_from = None if dest.event_id == top.event_id else cur.event_id
                    if dest.event_id == top.event_id:
                        self.waiting_on = None
                    self.last_hop_at = now
                    return self._take(dest, now, "hop")
            if self.hopped_from is not None:
                stayed = (now - self.last_hop_at).total_seconds() if self.last_hop_at is not None else 1e9
                if on_top:
                    self.hopped_from = None  # the destination is now the top pick: back on the normal path
                elif stayed < self.p.hop_min_stay_s and cur.game.state == "in" and not cur.game.halftime:
                    return self._take(cur, now, "hop_stay")  # never bounce back within an ad pod's length
                else:
                    # While on a hop destination: move up to the best in-play game ranked above the current one
                    # (the top pick when it is in play, else e.g. an upset alert that woke up). 2026-10-17 21:40Z.
                    better = self._hop_target(cur, ranked, play_state, above_only=True)
                    # The game waited out at its scheduled stop returns as soon as ESPN's status moves on, without
                    # waiting for its first play (a kickoff or face-off is not missed), if it is live and ranks higher.
                    left = by_id.get(self.waiting_on) if self.waiting_on is not None else None
                    if self.waiting_on is not None and better is not None and better.event_id != self.waiting_on \
                            and not self._worth_a_cut(better, cur):
                        better = None    # a stand-in does not replace a stand-in for nothing (hysteresis, only while waiting)
                    if left is not None and not self._at_stop(left, play_state) and left.game.live \
                            and ranked.index(left) < ranked.index(cur):
                        if better is None or ranked.index(left) < ranked.index(better):
                            better = left
                    if better is not None:
                        if better.event_id == top.event_id:
                            self.hopped_from, self.waiting_on = None, None  # taking the top pick ends the hop
                        return self._take(better, now, "hop_rerank")
                    return self._take(cur, now, "hop_hold")

        if on_top:
            return self._take(cur, now, "still_best")

        # Upset cut-in (only when PREFERENCE_ORDER names `upsets`): the top pick is an upset at a better level than the
        # game on screen. It does not wait for the dwell. Lock-in and the hop block above keep precedence.
        if top.upset and top.tier < cur.tier:
            if top.game.ncaa_tournament and self.p.tournament_cut_in:
                # A seed upset in an NCAA Tournament game (TOURNAMENT_UPSETS=cut_in; its own level above the tournament's). It
                # leaves a shielded game alone, and fires again only after the minimum stay since the last such cut-in.
                waited = (self.tournament_cut_at is None
                          or (now - self.tournament_cut_at).total_seconds() >= self.p.dwell_s)
                if not cur.shielded and waited:
                    self.tournament_cut_at = now
                    return self._take(top, now, "upset")
            elif self.p.upsets_active:
                return self._take(top, now, "upset")

        if self.since is not None and (now - self.since).total_seconds() < self.p.dwell_s:
            return self._take(cur, now, "dwell")

        if top.tier < cur.tier or (top.tier == cur.tier and top.leverage - cur.leverage >= self.p.hysteresis):
            if play_state is not None and self._at_stop(top, play_state):
                # The better game is at its stop: stay, and wait for it (its first play or ESPN's status moving on).
                self.hopped_from = self.waiting_on = top.event_id
                return self._take(cur, now, "hop_hold")
            return self._take(top, now, "better_tier" if top.tier < cur.tier else "leverage")
        return self._take(cur, now, "hysteresis")
