"""The stuck detector: is the model going in circles, and how hard to react?

Generic. It knows nothing about the game: each turn it is given an opaque
*fingerprint* string (equal on two turns only when the model is in the same
situation) and a set of opaque *progress tokens* (``map:3.0``, ``exp:1234``...).
It never looks at a help switch. It always runs and always counts; the caller
decides whether the model is shown the nudge or the rethink.

When to call
------------
Call ``observe`` once per prompt, at step 3 of the turn loop ("check the stuck
detector"), with the *current* observation:

* ``fingerprint`` and ``progress_tokens`` describe the situation the prompt is
  about to show;
* ``actions`` is what the model just did to get here (the previous turn's
  executed presses; None on the first turn);
* ``skipped`` says the previous turn executed nothing (invalid reply), so the
  situation is the old one again.

The returned nudge is for the prompt being built now. Call ``observe`` for
every turn, in order, including skipped ones. The first call is the initial
state and counts as a turn like any other.

Levels (``StuckStatus.level`` is the state this turn is in, for the turn log;
``StuckStatus.events`` is what *fires* this turn, once)
----------------------------------------------------------------------------
Let ``tsp`` be the number of consecutive turns without progress
(``turns_since_progress``).

Level 1, nudge. The window is the last ``level1_window`` turns including the
current one. The turn is *looping* when it is not skipped, made no progress,
and its fingerprint occurs ``level1_count`` or more times in the window
(counting itself). ``level`` is 1 on every looping turn. The ``nudge`` event
(and the nudge text) fires on a looping turn only if no nudge has been issued
in the last ``level1_window`` turns: a repeat needs a full window of new
evidence, so a model that keeps looping is told at most once per window and
the notice does not become wallpaper. Progress re-arms the nudge at once:
the model did something different, so if it resumes the loop it hears about
it straight away. A loop of period p (p distinct situations in a cycle) is
caught on the turn that is ``(level1_count - 1) * p + 1`` turns into it, if
that fits in the window: with the defaults (3 in 10) periods 1 to 4 are caught
(turns 3, 5, 7, 9 of a pure loop) and a 5-state patrol is not (it would need
11 turns). The nudge text says how many times the situation recurred and,
when ``actions`` were supplied, the distinct action lists the model already
tried from this situation (up to 3, most recent first).

Level 2, rethink. Fires when ``tsp`` reaches ``level2_turns``, and again each
further ``level2_turns`` of no progress (150, 300, 450 with the defaults),
but never at or after ``level3_turns``. ``level`` is 2 from ``level2_turns``
on, until level 3. The rethink call itself is the loop's business.

Level 3, ask for help. Fires once when ``tsp`` reaches ``level3_turns``.
``level`` is 3 from then until progress. Whether the loop pauses is
``config.level3_pauses``; the detector only signals.

Progress. A turn makes progress when its token set holds a token never seen
before in this trial. Progress sets ``tsp`` to 0 (a new no-progress episode
starts counting) and leaves the level 1 window alone: one new step followed by
the same loop is still a loop, and the window only holds real recurrences.
Progress turns never nudge. Tokens are never forgotten, not even by a
checkpoint load.

Skipped turns. They count toward ``tsp`` (levels 2 and 3 still fire) but are
not a loop: they occupy a slot in the window as a blank that matches nothing,
never nudge, and are reported as ``skipped=True`` with ``skipped_streak``, so
a run of invalid replies is visible as that problem and not as level 1.
The level on a skipped turn comes from ``tsp`` only.

Area notice (``area``). Pacing around a place already seen reaches no new
tile fingerprint often enough for level 1 and may still step on a new tile now
and then, which counts as progress. So the detector also takes *novelty
tokens* (``Observation.novelty``): opaque strings the adapter makes for what the
model meets, chosen so that walking around a place already seen gives nothing
new while new ground, a new person or new text does (and the team's condition,
which changes with every fight and every poisoned step, never does). A turn is
*fresh* when its tokens hold one never seen before in the trial. The rule is a
window over the latest turns that count: the event ``area`` fires on a turn
that counts and is not fresh when the window holds ``area_turns`` turns, fewer
than ``area_min_new`` of them were fresh, and at least ``area_turns`` counting
turns have passed since the last firing (the window and the gap are the same
length, so a model that keeps pacing hears it every ``area_turns`` turns). A
trickle of one fresh turn in twelve, which reset the earlier "N turns in a row
with nothing new" count again and again in a real run, therefore still fires;
purposeful travel through new ground, new text and new menus are fresh on most
turns and never do. A turn does not count when it is skipped or when the adapter
gives ``novelty=None`` (the Gen 3 adapter does during a battle, so a long battle
never fires the notice and the pacing on either side of it is one stretch): such
a turn is not in the window, does not move the gap and never fires (the notice
then fires on the next turn that counts and is not fresh); a skipped turn that
meets something new marks the latest turn in the window fresh. Not firing on a
fresh turn keeps the notice from saying "nothing new" on the turn that just
found something. The window fills only once the first novelty token of the trial
has been seen, so an adapter that gives none never fires it.
``turns_since_novelty`` counts the consecutive turns without a fresh token
(turns with no novelty set leave it as it is), for the log, and
``area_counted`` says whether the turn had a novelty set. When the level 1 nudge
fires on the same turn, ``nudge`` is the two texts joined: the prompt gets one
notice. The area notice does not change ``level``. The core never reads a token:
which kinds of token count (a coarse block merely glimpsed at the edge of the
view does not) and which turns have no novelty set is the adapter's choice. The
notice text names what novelty stands for (new ground, a person, text) and not
where the model was, since a model can cross several maps it has already seen
and still meet nothing new.

Interventions. ``intervene("hint")`` and ``intervene("checkpoint_load")``
tell the detector a human stepped in. Either one clears the level 1 window and
the nudge back-off, ends the skipped streak, and restarts ``tsp`` at 0 as a
new episode (so levels 2 and 3 can fire again after a further full stretch
without progress, giving the model a fair chance with the new information),
and likewise empties the area window and restarts the gap since the last notice.
Seen tokens and all counters are kept: after a checkpoint load the game state
jumps backwards, ground already covered is still "seen" and does not count as
progress. The next status carries ``intervention`` naming it.

Stuck events (the metric)
-------------------------
A *stuck event* is one firing of ``nudge``, ``area``, ``rethink`` or ``help`` in
``StuckStatus.events``, counted whether or not a switch lets the model see
it. A turn that fires two counts two. A looping turn whose nudge is held back
by the back-off is not an event; staying at level 2 or 3 without a new firing
is not an event. ``stuck_events_per_100_turns = 100 * events / observed
turns``, where observed turns are all calls to ``observe`` (skipped turns and
the first included); 0.0 when none were observed. Counters survive a
``state()`` / ``from_state()`` round trip.

Memory. The level 1 window holds ``level1_window`` entries, each a 24
character hash and an action string cut to 60 characters. The seen-token set
is the only part that grows. A token such as ``tile:3.0:6,8`` costs about 100
to 130 bytes in memory and about 20 bytes in ``state()`` JSON. Over 5,000
turns with at most a few new tiles per turn, expect on the order of 10,000 to
30,000 tokens: 1 to 4 MB in memory and 0.2 to 0.6 MB per saved state. The novelty
set is kept apart from the progress set and grows the same way (a few tokens
per turn that meets something new).

Walk reminder (``WalkReminder``). Apart from the detector: a turn's prompt gets a reminder that
the walk actions exist when at least ``WALK_REMINDER_BLOCKED`` (3) of the model's last
``WALK_REMINDER_WINDOW`` (5) played turns ended with the stop event ``blocked``, and again at most
every ``WALK_REMINDER_GAP`` (5) turns while that holds. Played turns are the model's turns that
ran (a skipped turn and a turn the operator played are not counted). Like the detector it never
looks at a switch: the prompt builder shows the reminder only with ``pathfinder`` and
``loop_detection`` on. Not a stuck event, and not saved with a checkpoint (a resumed trial starts
with an empty window, as the history does).

Deterministic: no clocks, no randomness. Standard library only.
"""
from __future__ import annotations

import hashlib
from collections import deque
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

from harness.core.config import StuckConfig

STATE_VERSION = 3
"""Version 3 holds the area window. Version 2 (the "N turns in a row" area count) and version 1
(from before the area notice) still load: the novelty set is kept (empty for version 1) and
the window starts empty, so the notice needs a full window again. Turns without a novelty set
(WP4.8) changed nothing that is stored, so the version stayed 3; a saved novelty set from
before WP4.8 may hold kinds of token no longer made (``exp:``, ``partymon:``...), which only
take room."""

NUDGE = "nudge"
AREA = "area"
RETHINK = "rethink"
HELP = "help"

HINT = "hint"
CHECKPOINT_LOAD = "checkpoint_load"
INTERVENTIONS = (HINT, CHECKPOINT_LOAD, "manual", "goals", "command")  # the last three: operator console (WP8.7)

MAX_REPORTED_TOKENS = 8
"""At most this many new tokens (sorted) are listed in a status."""

MAX_ACTION_CHARS = 60
"""Each action list is stored and quoted cut to this length."""

MAX_TRIED_SHOWN = 3
"""At most this many distinct action lists are quoted in a nudge."""


@dataclass(frozen=True)
class StuckStatus:
    """What the detector says about one turn."""

    turn: int
    level: int
    """0 to 3: the state this turn is in (see the module docstring)."""
    events: tuple[str, ...]
    """What fires on this turn: any of ``nudge``, ``area``, ``rethink``, ``help``."""
    nudge: str | None
    """Text for the next prompt; set exactly when ``nudge`` or ``area`` is in
    events (both texts joined when both fire)."""
    turns_since_progress: int
    """Consecutive turns without progress; restarted by an intervention too."""
    recurrence: int
    """Occurrences of this turn's fingerprint in the level 1 window, counting
    itself unless the turn was skipped."""
    progress: bool
    new_tokens: tuple[str, ...]
    """Up to ``MAX_REPORTED_TOKENS`` of the new tokens, sorted."""
    new_token_count: int
    skipped: bool
    skipped_streak: int
    """Consecutive skipped turns ending here (0 if this turn was not skipped)."""
    intervention: str | None
    """An intervention reported since the previous turn, or None."""
    turns_since_novelty: int = 0
    """Consecutive turns that met nothing new (see the area notice)."""
    novel: bool = False
    """This turn's novelty tokens held one never seen before."""
    recent_new: int = 0
    """Fresh turns in the area window now (see the area notice)."""
    area_counted: bool = True
    """This turn is part of the area rule (False when the adapter gave no novelty set)."""

    def to_dict(self) -> dict[str, Any]:
        """Plain data for the turn log."""
        return {
            "turn": self.turn,
            "level": self.level,
            "events": list(self.events),
            "nudge": self.nudge,
            "turns_since_progress": self.turns_since_progress,
            "recurrence": self.recurrence,
            "progress": self.progress,
            "new_tokens": list(self.new_tokens),
            "new_token_count": self.new_token_count,
            "skipped": self.skipped,
            "skipped_streak": self.skipped_streak,
            "intervention": self.intervention,
            "turns_since_novelty": self.turns_since_novelty,
            "novel": self.novel,
            "recent_new": self.recent_new,
            "area_counted": self.area_counted,
        }


def _digest(fingerprint: str) -> str:
    return hashlib.blake2b(fingerprint.encode("utf-8", "surrogatepass"), digest_size=12).hexdigest()


def _press_text(item: Any) -> str:
    button = getattr(item, "button", None)
    if button is None:
        return str(item)
    name = str(getattr(button, "value", button))
    count = getattr(item, "count", 1)
    return name if count == 1 else f"{name} x{count}"


def _actions_text(actions: Iterable[Any] | None) -> str | None:
    if actions is None:
        return None
    if isinstance(actions, str):
        text = actions
    else:
        text = ", ".join(_press_text(a) for a in actions)
    text = " ".join(text.split())
    if not text:
        return None
    return text[:MAX_ACTION_CHARS]


class StuckDetector:
    """See the module docstring. One detector per trial."""

    def __init__(self, config: StuckConfig) -> None:
        self.config = config
        self._seen: set[str] = set()
        self._window: deque[tuple[str | None, str | None]] = deque(maxlen=config.level1_window)
        self._observed = 0
        self._last_turn: int | None = None
        self._tsp = 0
        self._skipped_streak = 0
        self._last_nudge: int | None = None  # observation index of the last nudge
        self._pending_intervention: str | None = None
        self._nudges = 0
        self._rethinks = 0
        self._helps = 0
        self._skipped_total = 0
        self._interventions = 0
        self._turns_at_level = [0, 0, 0, 0]
        self._novel_seen: set[str] = set()
        self._tsn = 0                     # turns since novelty
        self._area_window: deque[bool] = deque(maxlen=config.area_turns)   # fresh flags of recent turns
        self._area_since = config.area_turns   # turns since the last area notice (none yet: no wait)
        self._areas = 0

    # --- the per-turn call -------------------------------------------------

    def observe(
        self,
        turn: int,
        fingerprint: str,
        progress_tokens: Iterable[str],
        *,
        skipped: bool = False,
        actions: Sequence[Any] | None = None,
        novelty: Iterable[str] | None = (),
    ) -> StuckStatus:
        if not isinstance(fingerprint, str):
            raise TypeError("fingerprint must be a str")
        if isinstance(progress_tokens, (str, bytes)):
            raise TypeError("progress_tokens must be a collection of str, not a single string")
        tokens = progress_tokens if isinstance(progress_tokens, (set, frozenset)) else set(progress_tokens)
        for t in tokens:
            if not isinstance(t, str):
                raise TypeError("progress tokens must be str")
        if isinstance(novelty, (str, bytes)):
            raise TypeError("novelty must be a collection of str, not a single string")
        counted = novelty is not None   # None: this turn is not part of the area rule
        novel_tokens = frozenset() if novelty is None else (
            novelty if isinstance(novelty, (set, frozenset)) else set(novelty))
        for t in novel_tokens:
            if not isinstance(t, str):
                raise TypeError("novelty tokens must be str")

        cfg = self.config
        index = self._observed
        self._observed += 1
        self._last_turn = turn

        new = tokens - self._seen
        self._seen |= new
        progress = bool(new)
        if progress:
            self._tsp = 0
        else:
            self._tsp += 1
        if skipped:
            self._skipped_streak += 1
            self._skipped_total += 1
        else:
            self._skipped_streak = 0
        tsp = self._tsp

        # Level 1 window and recurrence.
        digest = _digest(fingerprint)
        if skipped:
            recurrence = sum(1 for d, _ in self._window if d == digest)
            self._window.append((None, None))
        else:
            self._window.append((digest, _actions_text(actions)))
            recurrence = sum(1 for d, _ in self._window if d == digest)

        events: list[str] = []
        nudge_text: str | None = None

        if progress:
            self._last_nudge = None  # the model did something new: re-arm
        looping = not skipped and not progress and recurrence >= cfg.level1_count
        if looping and (self._last_nudge is None or index - self._last_nudge >= cfg.level1_window):
            events.append(NUDGE)
            self._last_nudge = index
            nudge_text = self._nudge_text(recurrence)
            self._nudges += 1

        # The area notice: a window over the latest turns, see the module docstring.
        fresh = novel_tokens - self._novel_seen
        armed = bool(self._novel_seen)
        self._novel_seen |= fresh
        novel = bool(fresh)
        if novel:
            self._tsn = 0
        elif armed and counted:
            self._tsn += 1
        if armed and counted and not skipped:
            self._area_window.append(novel)
            self._area_since += 1
        elif armed and novel and self._area_window:
            self._area_window[-1] = True
        if (
            counted
            and not skipped
            and not novel
            and len(self._area_window) == cfg.area_turns
            and self._area_since >= cfg.area_turns
            and sum(self._area_window) < cfg.area_min_new
        ):
            events.append(AREA)
            self._areas += 1
            self._area_since = 0
            area_text = self._area_text(cfg.area_turns)
            nudge_text = area_text if nudge_text is None else f"{nudge_text} {area_text}"

        # Levels 2 and 3 count turns without progress.
        if tsp >= cfg.level3_turns:
            level = 3
        elif tsp >= cfg.level2_turns:
            level = 2
        else:
            level = 1 if looping else 0
        if tsp == cfg.level3_turns:
            events.append(HELP)
            self._helps += 1
        elif tsp and tsp < cfg.level3_turns and tsp % cfg.level2_turns == 0:
            events.append(RETHINK)
            self._rethinks += 1

        self._turns_at_level[level] += 1
        intervention, self._pending_intervention = self._pending_intervention, None
        return StuckStatus(
            turn=turn,
            level=level,
            events=tuple(events),
            nudge=nudge_text,
            turns_since_progress=tsp,
            recurrence=recurrence,
            progress=progress,
            new_tokens=tuple(sorted(new)[:MAX_REPORTED_TOKENS]),
            new_token_count=len(new),
            skipped=skipped,
            skipped_streak=self._skipped_streak,
            intervention=intervention,
            turns_since_novelty=self._tsn,
            novel=novel,
            recent_new=sum(self._area_window),
            area_counted=counted,
        )

    @staticmethod
    def _area_text(turns: int) -> str:
        return (
            f"For the last {turns} turns you have met almost nothing new: no new ground, person or text. "
            "What you are doing is not getting you further. Try a different place or a different way, "
            "and consider that the idea behind what you are trying may be wrong."
        )

    def _nudge_text(self, recurrence: int) -> str:
        text = f"You have been in this exact situation {recurrence} times recently."
        tried = self._tried_here()
        if tried:
            text += " Already tried from here: " + "; ".join(tried) + "."
        return text + " Try something different."

    def _tried_here(self) -> list[str]:
        """Distinct action lists taken from the current situation earlier in the
        window, most recent first. The actions taken from an occurrence are the
        ones recorded on the next real turn (they are what led there)."""
        entries = list(self._window)
        current = entries[-1][0]
        out: list[str] = []
        for i in range(len(entries) - 2, -1, -1):
            if entries[i][0] != current:
                continue
            nxt = next((e for e in entries[i + 1 :] if e[0] is not None), None)
            if nxt is None or nxt[1] is None or nxt[1] in out:
                continue
            out.append(nxt[1])
            if len(out) == MAX_TRIED_SHOWN:
                break
        return out

    # --- human intervention ------------------------------------------------

    def intervene(self, kind: str) -> None:
        """A human stepped in (``"hint"`` or ``"checkpoint_load"``). Clears the
        level 1 window and nudge back-off, ends the skipped streak and starts a
        new no-progress episode. Keeps seen tokens and counters."""
        if kind not in INTERVENTIONS:
            raise ValueError(f"unknown intervention {kind!r}; expected one of {INTERVENTIONS}")
        self._window.clear()
        self._last_nudge = None
        self._skipped_streak = 0
        self._tsp = 0
        self._tsn = 0
        self._area_window.clear()
        self._area_since = 0
        self._interventions += 1
        self._pending_intervention = kind

    def inherit_seen(self, state: dict[str, Any]) -> None:
        """Take over what an earlier detector had met (its progress and novelty tokens) from its
        saved ``state()``, as a trial resumed from a save does when it keeps the memory: ground
        the earlier run covered is then not new again. Counters, windows and levels are left as
        they are. Raises ``ValueError`` on data that is not a detector state."""
        other = StuckDetector.from_state(self.config, state)
        self._seen |= other._seen
        self._novel_seen |= other._novel_seen

    # --- counters ----------------------------------------------------------

    @property
    def stuck_events(self) -> int:
        return self._nudges + self._areas + self._rethinks + self._helps

    @property
    def stuck_events_per_100_turns(self) -> float:
        return 100.0 * self.stuck_events / self._observed if self._observed else 0.0

    def summary(self) -> dict[str, Any]:
        """Numbers for the trial summary."""
        return {
            "turns": self._observed,
            "nudges": self._nudges,
            "area_notices": self._areas,
            "rethinks": self._rethinks,
            "help_requests": self._helps,
            "stuck_events": self.stuck_events,
            "stuck_events_per_100_turns": self.stuck_events_per_100_turns,
            "skipped_turns": self._skipped_total,
            "interventions": self._interventions,
            "turns_at_level": list(self._turns_at_level),
            "seen_tokens": len(self._seen),
            "novelty_tokens": len(self._novel_seen),
        }

    # --- save and restore --------------------------------------------------

    def state(self) -> dict[str, Any]:
        """Plain JSON-serialisable data; ``from_state`` restores it exactly."""
        return {
            "version": STATE_VERSION,
            "observed": self._observed,
            "last_turn": self._last_turn,
            "seen": sorted(self._seen),
            "window": [[d, a] for d, a in self._window],
            "tsp": self._tsp,
            "skipped_streak": self._skipped_streak,
            "last_nudge": self._last_nudge,
            "pending_intervention": self._pending_intervention,
            "nudges": self._nudges,
            "rethinks": self._rethinks,
            "helps": self._helps,
            "skipped_total": self._skipped_total,
            "interventions": self._interventions,
            "turns_at_level": list(self._turns_at_level),
            "novel_seen": sorted(self._novel_seen),
            "tsn": self._tsn,
            "areas": self._areas,
            "area_window": [bool(x) for x in self._area_window],
            "area_since": self._area_since,
        }

    @classmethod
    def from_state(cls, config: StuckConfig, state: dict[str, Any]) -> "StuckDetector":
        """Rebuild a detector. Raises ``ValueError`` on data that is not a
        state of this version, of version 2 or of version 1 (from before the area
        notice: it starts with an empty novelty set). Versions 1 and 2 start with an
        empty area window. A window longer than ``config.level1_window`` (or
        ``config.area_turns``) keeps only its most recent entries."""
        try:
            if state["version"] not in (1, 2, STATE_VERSION):
                raise ValueError(f"stuck state version {state['version']!r} is not {STATE_VERSION}")
            det = cls(config)
            det._observed = _nat(state["observed"])
            det._last_turn = None if state["last_turn"] is None else _int(state["last_turn"])
            seen = state["seen"]
            if not isinstance(seen, list) or not all(isinstance(t, str) for t in seen):
                raise ValueError("stuck state: 'seen' must be a list of strings")
            det._seen = set(seen)
            for entry in state["window"]:
                d, a = entry
                if d is not None and not isinstance(d, str):
                    raise ValueError("stuck state: bad window entry")
                if a is not None and not isinstance(a, str):
                    raise ValueError("stuck state: bad window entry")
                det._window.append((d, a))
            det._tsp = _nat(state["tsp"])
            det._skipped_streak = _nat(state["skipped_streak"])
            ln = state["last_nudge"]
            det._last_nudge = None if ln is None else _nat(ln)
            pi = state["pending_intervention"]
            if pi is not None and pi not in INTERVENTIONS:
                raise ValueError("stuck state: bad pending intervention")
            det._pending_intervention = pi
            det._nudges = _nat(state["nudges"])
            det._rethinks = _nat(state["rethinks"])
            det._helps = _nat(state["helps"])
            det._skipped_total = _nat(state["skipped_total"])
            det._interventions = _nat(state["interventions"])
            levels = state["turns_at_level"]
            if not isinstance(levels, list) or len(levels) != 4:
                raise ValueError("stuck state: 'turns_at_level' must hold four numbers")
            det._turns_at_level = [_nat(x) for x in levels]
            if state["version"] >= 2:
                novel = state["novel_seen"]
                if not isinstance(novel, list) or not all(isinstance(t, str) for t in novel):
                    raise ValueError("stuck state: 'novel_seen' must be a list of strings")
                det._novel_seen = set(novel)
                det._tsn = _nat(state["tsn"])
                det._areas = _nat(state["areas"])
                if state["version"] == 2:
                    _nat(state["area_next"])
            if state["version"] >= 3:
                window = state["area_window"]
                if not isinstance(window, list) or not all(isinstance(x, bool) for x in window):
                    raise ValueError("stuck state: 'area_window' must be a list of booleans")
                det._area_window.extend(window)
                det._area_since = _nat(state["area_since"])
        except (KeyError, TypeError) as exc:
            raise ValueError(f"stuck state is malformed: {exc!r}") from exc
        return det


def _int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"stuck state: expected an integer, got {value!r}")
    return value


def _nat(value: Any) -> int:
    if _int(value) < 0:
        raise ValueError(f"stuck state: expected a non-negative integer, got {value!r}")
    return value


WALK_REMINDER_WINDOW = 5
"""Played turns the walk reminder looks back over."""
WALK_REMINDER_BLOCKED = 3
"""Of those, how many ended ``blocked`` for the reminder to fire."""
WALK_REMINDER_GAP = 5
"""Turns at least between two reminders."""


class WalkReminder:
    """When to remind the model that walks find the way by themselves (see the module docstring).

    Call ``played(stop_event)`` after each turn the model played (not a skipped turn, not one the
    operator played), and ``check(turn)`` once per prompt, before building it: it returns
    ``(n, of)`` when the reminder fires this turn (blocked on ``n`` of the last ``of`` played
    turns), else None."""

    def __init__(self, window: int = WALK_REMINDER_WINDOW, blocked: int = WALK_REMINDER_BLOCKED,
                 gap: int = WALK_REMINDER_GAP):
        self.blocked = blocked
        self.gap = gap
        self._recent: deque[bool] = deque(maxlen=window)
        self._last: int | None = None
        self.fired = 0

    def played(self, stop_event: str | None) -> None:
        self._recent.append(stop_event == "blocked")

    def check(self, turn: int) -> tuple[int, int] | None:
        n = sum(self._recent)
        if n < self.blocked or (self._last is not None and turn - self._last < self.gap):
            return None
        self._last = turn
        self.fired += 1
        return n, len(self._recent)
