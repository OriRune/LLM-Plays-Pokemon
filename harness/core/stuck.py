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

Trips (WP8.59). Between two occurrences of a situation the player may have been to other places (the
``place`` label of each ``observe``). Going to a *different* place each time is not a repeat: the turn
loops only when ``_repeats`` reaches ``level1_count``, which counts this turn, every time the situation
came back without leaving the place, and, of the round trips, only the largest group that went through
the same other places. In and out of the same door three times is still a loop on the same turn as
before; a room come back to from three different rooms is not. ``recurrence`` stays the plain count.

Level 2, rethink. Fires when ``tsp`` reaches ``level2_turns``, and again each
further ``level2_turns`` of no progress (150, 300, 450 with the defaults),
but never at or after ``level3_turns``. ``level`` is 2 from ``level2_turns``
on, until level 3. It is a signal for the logs and nothing more: the loop makes
no call for it and shows the model nothing. The rethink the loop actually
performs is the escalation below, which reacts to ignored notices instead of to
a flat count of turns (a 126-turn loop in a real run never reached 150 turns
without progress, because stepping through a door counts as progress).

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

Escalation (``escalation``; WP4.9). A *notice* is a turn on which ``nudge`` or
``area`` fires (one per turn, even when both fire: the model is shown one notice).
The detector keeps the notices of the current series; a notice that is the
``escalation_notices``-th within the last ``escalation_turns`` turns (counting
the turn itself) adds the event ``escalation``: the model went on doing the same
after the earlier ones, so the loop says it more strongly. The notices counted are
then forgotten, so the next escalation needs that many fresh notices (it does not
become wallpaper), but escalations of one series are numbered on (``number`` 2, 3,
...) so the text can say it is not the first time. The series ends, its notices are
forgotten and the numbering starts again at 1 when a human intervenes or when the
model has met new things for a while: ``area_turns`` counting turns in a row on
which the area window was full and held at least ``area_min_new`` fresh turns
(the area rule not holding for a full window). ``StuckStatus.escalation`` then
carries an ``Escalation``: the number, the notices and how many turns they span,
and plain counts over the last ``escalation_turns`` turns (the *stretch*) that the
detector keeps for this: how many turns ended in the same few situations
(fingerprints), the places (the opaque ``place`` label each ``observe`` gets) and how
often the place changed, and the action lists repeated most (``repeated_actions``: compared ignoring
case, and a send that changed the place counts only when it was sent from that same place again,
WP8.20: a go_to carried on across places as its feedback asks had been named a repeat). The texts are the prompt
builder's (``harness.core.prompt.escalation_text``). An escalation is not a stuck
event of its own (its turn already counts one for the notice); ``summary()`` counts
them as ``escalations``.

The mirror (WP4.10). Each ``observe`` may also get ``result``, the adapter's result line of the
action that led to this turn (the loop passes the previous turn's ``ActResult.feedback``). The stretch
keeps, per turn, the action list, the situation it was sent *from* (the fingerprint of the turn before,
skipped or not), the turn it was sent on, the result line and whether the turn it led to met something
new (None when that turn had no novelty set). ``Escalation.repeats`` names the (action list, situation)
pairs sent most often in the stretch, with what came of them (``Repeat``): at most ``MAX_REPEATS``,
each sent twice or more, from the same situation, with the same result. Two results count as the same
when they are equal once every run of digits is masked, or when one, so masked, is the other followed by
a note after a comma, a full stop or a semicolon ("entered X" and "entered X, the place you just left";
a note the adapter adds as a sentence of its own): the shortest such form is quoted, as the latest turn
that gave it said it, and ``Repeat.exact`` says whether every turn of the group gave the same numbers.
The comparison is made only within one (action list, situation) pair, where a longer result is a note
far more often than another outcome. The core reads no word of a result. Each repeat carries the place
label it was sent from (``Repeat.place``) and the escalation the label of its own turn (``Escalation.place``),
so that a repeat made elsewhere can say where; the pairs sent from the place of now come first (WP7.93: in
Vermilion City an escalation quoted a walk_to sent twice on Mt. Ember's summit as "from the same spot").

Interventions. ``intervene("hint")`` and ``intervene("checkpoint_load")``
tell the detector a human stepped in. Either one clears the level 1 window and
the nudge back-off, ends the skipped streak, and restarts ``tsp`` at 0 as a
new episode (so levels 2 and 3 can fire again after a further full stretch
without progress, giving the model a fair chance with the new information),
and likewise empties the area window and restarts the gap since the last notice,
and ends the escalation series (its notices and the stretch are forgotten).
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
character hash and an action string cut to 60 characters; the escalation's stretch holds
``escalation_turns`` entries of the same plus a place label cut to 80 characters (under 8 KB in
``state()`` at the defaults). The seen-token set
is the only part that grows. A token such as ``tile:3.0:6,8`` costs about 100
to 130 bytes in memory and about 20 bytes in ``state()`` JSON. Over 5,000
turns with at most a few new tiles per turn, expect on the order of 10,000 to
30,000 tokens: 1 to 4 MB in memory and 0.2 to 0.6 MB per saved state. The novelty
set is kept apart from the progress set and grows the same way (a few tokens
per turn that meets something new).

Quiet turns (the ``journey`` switch, WP8.47). The loop passes ``quiet=True`` while the model is on its way to a
place by ``go_to`` and crossed an exit toward it within the last few model turns: a trip through a cave with an
encounter every 10 to 25 steps meets no new ground and was told "What you are doing is not getting you further"
half-way. A quiet turn is not part of the area rule (the window, its gap, ``turns_since_novelty`` and the calm
count are left as they are, as on a battle turn; the novelty tokens it met are still remembered), and no
escalation fires on it: a nudge for an exact repeat still fires and is shown, but is not counted among the
series' notices. ``StuckStatus.held`` names what was held back (``area`` when the window, had this turn
counted, would have fired the notice: said on the first such quiet turn only, until a counting turn moves the
window; ``escalation`` when a notice now would have been the
``escalation_notices``-th). The first counting turn after one or more quiet turns starts the area window
again (WP7.93): the turns before the trip are another stretch, so a notice after a trip needs ``area_turns``
counting turns of its own (until Dec 15, 2026 the window joined the turns before and after a trip, and "For the
last 12 turns" could span 60 turns, 41 of them the trip); the calm count waits while the window refills. Nothing
about quiet turns is kept in ``state()``. With ``quiet`` never set the detector is exactly as before.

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
import re
from collections import Counter, deque
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

from harness.core.config import StuckConfig

STATE_VERSION = 5
"""Version 5 adds to each stretch entry the situation its actions were sent from, the result line, the
novelty verdict and the turn the actions were sent on, and keeps the last fingerprint seen (WP4.10);
a version 4 stretch loads with those unknown, so no repeat is found in it. Version 4 adds the escalation series (its notices, number, the calm count, the stretch and the
total). Version 3 holds the area window. Versions 1 to 3 still load, with no escalation series
and an empty stretch. Version 2 (the "N turns in a row" area count) and version 1
(from before the area notice) still load: the novelty set is kept (empty for version 1) and
the window starts empty, so the notice needs a full window again. Turns without a novelty set
(WP4.8) changed nothing that is stored, so the version stayed 3; a saved novelty set from
before WP4.8 may hold kinds of token no longer made (``exp:``, ``partymon:``...), which only
take room."""

NUDGE = "nudge"
AREA = "area"
RETHINK = "rethink"
HELP = "help"
ESCALATION = "escalation"

MAX_PLACE_CHARS = 80
"""Each place label is stored cut to this length."""

MAX_SITUATIONS = 3
"""An escalation counts the turns that ended in at most this many of the most frequent situations."""

MAX_ACTIONS_COUNTED = 2
"""An escalation names at most this many of the most repeated action lists."""

MAX_REPEATS = 2
"""An escalation's mirror names at most this many (action list, situation) pairs."""

MAX_RESULT_CHARS = 200
"""Each result line is stored cut to this length."""


@dataclass(frozen=True)
class Repeat:
    """One (action list, situation) pair the model sent again and again in an escalation's stretch, and
    what came of it (see the module docstring). Plain data; the words are the prompt builder's."""

    actions: str
    """The action list as the loop described it, cut to ``MAX_ACTION_CHARS``."""
    result: str | None
    """The result line quoted: the shortest form of the group, as the latest turn that gave it said it,
    without a final full stop. None when the turns had no result line."""
    exact: bool
    """Every turn of the group gave the quoted result with the same numbers (notes after it aside)."""
    turns: tuple[int, ...]
    """The turns the actions were sent on, oldest first; ``len(turns)`` is the count."""
    met_new: int
    """Of the turns those actions led to, how many met something new."""
    known: int
    """Of the turns those actions led to, how many had a novelty set (the others say nothing)."""
    place: str | None = None
    """The place label the actions were sent from (WP7.93), None when not known."""

    def to_dict(self) -> dict[str, Any]:
        out = {"actions": self.actions, "result": self.result, "exact": self.exact, "turns": list(self.turns),
               "met_new": self.met_new, "known": self.known}
        if self.place is not None:
            out["place"] = self.place
        return out


@dataclass(frozen=True)
class Escalation:
    """What the detector says when notices are ignored (see the module docstring). Plain counts; the
    words are the prompt builder's."""

    number: int
    """1 for the first escalation of a series, then 2, 3... until the series ends."""
    notices: int
    """Notices counted for this escalation (``escalation_notices``)."""
    span: int
    """Turns from the first of those notices to this turn, both counted."""
    turns: int
    """Turns in the stretch the counts below describe (the last ``escalation_turns`` at most)."""
    same_turns: int
    """Turns of the stretch whose situation (fingerprint) is one of the ``situations`` most frequent
    ones; 0 when no situation came back."""
    situations: int
    """How many situations ``same_turns`` counts (at most ``MAX_SITUATIONS``, each seen twice or more)."""
    places: tuple[str, ...]
    """The distinct place labels of the stretch, most turns first (ties: the one seen first)."""
    place_changes: int
    """How many times the place label changed from one turn to the next in the stretch."""
    actions: tuple[tuple[str, int], ...]
    """The action lists most repeated in the stretch, with how many turns ended with each (twice or more)."""
    repeats: tuple[Repeat, ...] = ()
    """The mirror: the (action list, situation) pairs sent most often, with what came of them; empty when
    none was sent twice with the same result (or the stretch predates WP4.10)."""
    place: str | None = None
    """The place label of the turn the escalation fires on (WP7.93): a repeat sent from another place says where."""

    def to_dict(self) -> dict[str, Any]:
        return {
            "number": self.number,
            "notices": self.notices,
            "span": self.span,
            "turns": self.turns,
            "same_turns": self.same_turns,
            "situations": self.situations,
            "places": list(self.places),
            "place_changes": self.place_changes,
            "actions": [[a, n] for a, n in self.actions],
            "repeats": [r.to_dict() for r in self.repeats],
            **({"place": self.place} if self.place is not None else {}),
        }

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
    escalation: Escalation | None = None
    """Set exactly when ``escalation`` is in events (see the module docstring)."""
    series_notices: int = 0
    """Notices of the current escalation series within the last ``escalation_turns`` turns, after this turn."""
    quiet: bool = False
    """The caller asked for a quiet turn (``observe(..., quiet=True)``: a journey under way, WP8.47)."""
    held: tuple[str, ...] = ()
    """On a quiet turn: the events the quiet held back (``area``, ``escalation``)."""

    def to_dict(self) -> dict[str, Any]:
        """Plain data for the turn log (``quiet`` and ``held`` only on a quiet turn, so other records are
        as before)."""
        out = self._plain()
        if self.quiet:
            out["quiet"] = True
            out["held"] = list(self.held)
        return out

    def _plain(self) -> dict[str, Any]:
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
            "escalation": None if self.escalation is None else self.escalation.to_dict(),
            "series_notices": self.series_notices,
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


_DIGITS = re.compile(r"\d+")
_NOTE_START = ",.;"


def result_key(text: str) -> str:
    """A result line as results are compared: one line, digits masked, no final full stop, case folded."""
    flat = " ".join(str(text).split()).rstrip(" .")
    return _DIGITS.sub("#", flat).casefold()


def _shortest_forms(keys: Iterable[str]) -> dict[str, str]:
    """Each key mapped to the shortest key it extends by a note (see the module docstring): ``k`` maps to
    ``c`` when ``k == c`` or ``k`` is ``c`` followed by a comma, a full stop or a semicolon."""
    out: dict[str, str] = {}
    forms: list[str] = []
    for key in sorted(set(keys), key=lambda k: (len(k), k)):
        for c in forms:
            if key.startswith(c) and key[len(c)] in _NOTE_START:
                out[key] = c
                break
        else:
            forms.append(key)
            out[key] = key
    return out


def find_repeats(entries: Sequence[Sequence[Any]], limit: int = MAX_REPEATS, here: str | None = None
                 ) -> tuple[Repeat, ...]:
    """The mirror over stretch entries ``(digest, place, actions, from, result, novel, sent)`` (see the
    module docstring): the (action list, situation) pairs with the same result sent most often, twice or
    more, at most ``limit``, most first (ties: the one sent last first). With ``here`` (the place label of
    now, WP7.93) the pairs sent from that place come first. Each repeat carries the place it was sent from:
    the label of the turn whose situation it was sent from, else of the entry before it. Pure."""
    pairs: dict[tuple[str, str], list[Sequence[Any]]] = {}
    place_of: dict[Any, Any] = {e[0]: e[1] for e in entries if e[0] is not None and e[1] is not None}
    sent_place: dict[int, Any] = {}
    for i, e in enumerate(entries):
        if e[2] and e[3] is not None and e[6] is not None:
            pairs.setdefault((action_key(e[2]), e[3]), []).append(e)
            sent_place[id(e)] = place_of.get(e[3], entries[i - 1][1] if i else None)
    found: list[Repeat] = []
    for _, group in pairs.items():
        actions = group[-1][2]   # quoted as last sent (the key is case folded)
        forms = _shortest_forms(result_key(e[4]) for e in group if e[4] is not None)
        by_form: dict[str | None, list[Sequence[Any]]] = {}
        for e in group:
            by_form.setdefault(None if e[4] is None else forms[result_key(e[4])], []).append(e)
        for form, members in by_form.items():
            if len(members) < 2:
                continue
            quoted, exact = None, True
            if form is not None:
                latest = [e for e in members if result_key(e[4]) == form][-1]
                quoted = " ".join(latest[4].split()).rstrip(" .")
                digits = _DIGITS.findall(quoted)
                exact = all(_DIGITS.findall(" ".join(e[4].split()))[: len(digits)] == digits for e in members)
            known = [e for e in members if e[5] is not None]
            found.append(Repeat(
                actions=actions, result=quoted, exact=exact, turns=tuple(e[6] for e in members),
                met_new=sum(1 for e in known if e[5]), known=len(known), place=sent_place.get(id(members[-1])),
            ))
    found.sort(key=lambda r: (here is not None and r.place is not None and r.place != here,
                              -len(r.turns), -r.turns[-1]))
    return tuple(found[:limit])


def action_key(text: str) -> str:
    """An action list as repeats are counted: case folded, so that ``choose "Bubble"`` and
    ``choose "BUBBLE"`` (the same entry: a choose and a go_to match names ignoring case) are one."""
    return text.casefold()


def repeated_actions(entries: Sequence[Sequence[Any]], limit: int = MAX_ACTIONS_COUNTED) -> tuple[tuple[str, int], ...]:
    """The action lists sent most often over stretch entries (see ``find_repeats`` for their shape), each
    with its count when that is 2 or more, at most ``limit``, most first (ties: the one sent first).
    Lists are compared by ``action_key`` and quoted as last sent. A send whose act changed the place
    (the entry's place label differs from the entry before it) counts only when the same list was sent
    from that same place again in the stretch: a go_to that crosses several places, sent again on each
    as its feedback asks, is one journey and not a repeat, while walking through the same door again and
    again still is. A list with a go_to counts only the sends made again from the same situation (WP7.82): a leg
    that ended at the step cap or in a battle leaves the player in the same place, further on. The first entry has no place before it and counts as not moved. Pure."""
    counts: Counter[str] = Counter()
    quoted: dict[str, str] = {}
    sent_from: Counter[tuple[str, Any]] = Counter()   # sends of a list from one place, moved or not
    moved: Counter[tuple[str, Any]] = Counter()
    journeys: Counter[tuple[str, Any, Any]] = Counter()   # sends of a list with a go_to from one situation
    for i, e in enumerate(entries):
        if e[0] is None or not e[2]:
            continue
        key = action_key(e[2])
        quoted[key] = e[2]
        before = entries[i - 1][1] if i else None
        if "go to " in key:   # WP7.82: a journey stops at the 64-step cap and at battles, and is sent again as asked
            if len(e) > 3 and e[3] is not None:
                journeys[(key, before, e[3])] += 1
            continue
        sent_from[(key, before)] += 1
        if before is not None and e[1] is not None and e[1] != before:
            moved[(key, before)] += 1
            counts.setdefault(key, 0)
        else:
            counts[key] += 1
    for (key, place), n in moved.items():
        if sent_from[(key, place)] >= 2:   # sent from there again: a door walked through again and again
            counts[key] += n
    for (key, _, _), n in journeys.items():
        if n >= 2:
            counts[key] += n
    return tuple((quoted[k], n) for k, n in counts.most_common(limit) if n >= 2)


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
        self._window_places: deque[str | None] = deque(maxlen=config.level1_window)   # each entry's place label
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
        self._area_held = False   # a quiet turn already said the notice was held for this window (not saved)
        self._after_trip = False   # quiet turns came since the last counting turn: the window starts again (WP7.93)
        # the escalation (see the module docstring)
        self._notices: deque[int] = deque()   # observation indexes of the series' notices still counted
        self._series = 0                      # escalations so far in the current series
        self._calm = 0                        # counting turns in a row on which the area rule did not hold
        self._last_notice: int | None = None  # observation index of the latest notice
        self._escalations = 0
        # the stretch: (fingerprint digest or None for a skipped turn, place, actions, the digest the actions
        # were sent from, the result line, met something new (None: not known), the turn they were sent on)
        self._stretch: deque[tuple[Any, ...]] = deque(maxlen=config.escalation_turns)
        self._last_digest: str | None = None   # the fingerprint digest of the latest observed turn, skipped or not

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
        place: str | None = None,
        result: str | None = None,
        quiet: bool = False,
    ) -> StuckStatus:
        """``place`` is an opaque label of where the turn is (the loop passes ``Observation.location``),
        used only to describe the stretch in an escalation; None when not known. ``result`` is the
        adapter's result line of ``actions`` (None when not known), used only for the mirror.

        ``quiet`` (the ``journey`` switch, WP8.47; see "Quiet turns" in the module docstring): this turn is
        not part of the area rule and no escalation fires on it; the level 1 nudge fires as always. What
        would have fired is in ``StuckStatus.held``. False: exactly the detector as it always was."""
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
        sent_on, sent_from = self._last_turn, self._last_digest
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
        label = None if place is None else (" ".join(str(place).split())[:MAX_PLACE_CHARS] or None)
        self._window_places.append(label)
        self._last_digest = digest

        events: list[str] = []
        nudge_text: str | None = None

        if progress:
            self._last_nudge = None  # the model did something new: re-arm
        looping = not skipped and not progress and self._repeats(digest) >= cfg.level1_count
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
        held: list[str] = []
        if quiet:
            # A quiet turn leaves the area window, its gap and the calm count as they are; it only notes
            # whether the notice would have fired had the turn counted.
            if counted and not skipped and not novel and armed and not self._area_held:
                window = (list(self._area_window) + [False])[-cfg.area_turns:]
                if (len(window) == cfg.area_turns and self._area_since + 1 >= cfg.area_turns
                        and sum(window) < cfg.area_min_new):
                    held.append(AREA)
                    self._area_held = True   # said once: the window stands still until a turn counts again
        in_area = counted and not quiet   # this turn is part of the area rule
        if quiet:
            self._after_trip = True
        elif in_area and not skipped and self._after_trip:
            # The first counting turn after a trip (WP7.93): the turns before the trip are another stretch, so
            # the window starts again here and a notice after a trip needs area_turns turns of its own.
            self._after_trip = False
            self._area_window.clear()
        if novel:
            self._tsn = 0
        elif armed and in_area:
            self._tsn += 1
        if armed and in_area and not skipped:
            self._area_window.append(novel)
            self._area_since += 1
            self._area_held = False
        elif armed and novel and self._area_window and not quiet:
            self._area_window[-1] = True
        if (
            in_area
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

        # The stretch, for the escalation's counts and its mirror.
        if skipped:
            self._stretch.append((None, label, None, sent_from, None, None, None))
        else:
            said = None if result is None else (" ".join(str(result).split())[:MAX_RESULT_CHARS] or None)
            # a verdict only once novelty means something: the turn had a set and the trial has met a token
            verdict = novel if counted and (armed or novel) else None
            self._stretch.append((digest, label, _actions_text(actions), sent_from, said, verdict, sent_on))

        # The escalation: notices the model went on ignoring (see the module docstring).
        if armed and in_area and not skipped and len(self._area_window) == cfg.area_turns:
            # a window still filling (after a trip, WP7.93) says nothing either way: the calm count waits
            calm = sum(self._area_window) >= cfg.area_min_new
            self._calm = self._calm + 1 if calm else 0
            if self._calm >= cfg.area_turns and (self._notices or self._series):
                self._notices.clear()   # the model has been meeting new things: the series is over
                self._series = 0
        while self._notices and index - self._notices[0] >= cfg.escalation_turns:
            self._notices.popleft()
        if self._last_notice is not None and index - self._last_notice >= cfg.escalation_turns:
            self._series = 0   # no notice for a whole window: whatever the model was stuck in is over
        escalation: Escalation | None = None
        if quiet:
            # A nudge on a quiet turn is shown but is not one of the series' notices: no escalation fires,
            # and none is owed afterwards for notices met while travelling.
            if (NUDGE in events or held) and len(self._notices) + 1 >= cfg.escalation_notices:
                held.append(ESCALATION)
        elif NUDGE in events or AREA in events:
            self._notices.append(index)
            self._last_notice = index
            self._calm = 0
            if len(self._notices) >= cfg.escalation_notices:
                self._series += 1
                self._escalations += 1
                escalation = self._escalation(len(self._notices), index - self._notices[0] + 1)
                self._notices.clear()
                events.append(ESCALATION)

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
            area_counted=in_area,
            escalation=escalation,
            series_notices=len(self._notices),
            quiet=quiet,
            held=tuple(held),
        )

    def _escalation(self, notices: int, span: int) -> Escalation:
        """The counts over the stretch for an escalation firing now."""
        entries = list(self._stretch)
        played = [e for e in entries if e[0] is not None]
        top = [(d, n) for d, n in Counter(e[0] for e in played).most_common(MAX_SITUATIONS) if n >= 2]
        counts: Counter[str] = Counter()
        order: dict[str, int] = {}
        changes, previous = 0, None
        for _, place, *_ in entries:
            if place is None:
                continue
            counts[place] += 1
            order.setdefault(place, len(order))
            if previous is not None and place != previous:
                changes += 1
            previous = place
        places = tuple(sorted(counts, key=lambda p: (-counts[p], order[p])))
        actions = repeated_actions(entries)
        return Escalation(
            number=self._series,
            notices=notices,
            span=span,
            turns=len(entries),
            same_turns=sum(n for _, n in top),
            situations=len(top),
            places=places,
            place_changes=changes,
            actions=actions,
            repeats=find_repeats(entries, here=entries[-1][1] if entries else None),
            place=entries[-1][1] if entries else None,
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

    def _repeats(self, digest: str) -> int:
        """How often the situation came back in the window as a repeat (see "Trips" in the module docstring).
        Without place labels it is the plain count of occurrences."""
        digests = [d for d, _ in self._window]
        places = list(self._window_places)
        at = [i for i, d in enumerate(digests) if d == digest]
        stays, trips = 0, Counter()
        for i, j in zip(at, at[1:]):
            others = frozenset(p for p in places[i + 1:j] if p is not None and p != places[j])
            if others:
                trips[others] += 1
            else:
                stays += 1
        return min(len(at), 1) + stays + max(trips.values(), default=0)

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
            if nxt is None or nxt[1] is None or action_key(nxt[1]) in {action_key(t) for t in out}:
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
        self._window_places.clear()
        self._last_nudge = None
        self._skipped_streak = 0
        self._tsp = 0
        self._tsn = 0
        self._area_window.clear()
        self._area_since = 0
        self._area_held = False
        self._after_trip = False
        self._notices.clear()
        self._series = 0
        self._calm = 0
        self._last_notice = None
        self._stretch.clear()
        self._last_digest = None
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
            "escalations": self._escalations,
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
            "window_places": list(self._window_places),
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
            "notices": list(self._notices),
            "series": self._series,
            "calm": self._calm,
            "last_notice": self._last_notice,
            "escalations": self._escalations,
            "stretch": [list(e) for e in self._stretch],
            "last_digest": self._last_digest,
        }

    @classmethod
    def from_state(cls, config: StuckConfig, state: dict[str, Any]) -> "StuckDetector":
        """Rebuild a detector. Raises ``ValueError`` on data that is not a
        state of this version, of version 4, 3, 2 or 1 (from before the area
        notice: it starts with an empty novelty set). Versions 1 and 2 start with an
        empty area window, versions 1 to 3 with no escalation series. A window longer
        than ``config.level1_window`` (or ``config.area_turns``, ``config.escalation_turns``)
        keeps only its most recent entries."""
        try:
            if state["version"] not in (1, 2, 3, 4, STATE_VERSION):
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
            places = state.get("window_places")   # since WP8.59; unknown in an older state
            if places is None:
                places = [None] * len(state["window"])
            if len(places) != len(state["window"]) or not all(x is None or isinstance(x, str) for x in places):
                raise ValueError("stuck state: bad window_places")
            det._window_places.extend(places)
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
            if state["version"] >= 4:
                det._notices.extend(_nat(x) for x in state["notices"])
                det._series = _nat(state["series"])
                det._calm = _nat(state["calm"])
                ln = state["last_notice"]
                det._last_notice = None if ln is None else _nat(ln)
                det._escalations = _nat(state["escalations"])
                for entry in state["stretch"]:
                    if state["version"] == 4:
                        d, p, a = entry
                        f = r = n = sent = None
                    else:
                        d, p, a, f, r, n, sent = entry
                        if n is not None and not isinstance(n, bool):
                            raise ValueError("stuck state: bad stretch entry")
                        if sent is not None:
                            sent = _int(sent)
                    if not all(x is None or isinstance(x, str) for x in (d, p, a, f, r)):
                        raise ValueError("stuck state: bad stretch entry")
                    det._stretch.append((d, p, a, f, r, n, sent))
            if state["version"] >= 5:
                ld = state["last_digest"]
                if ld is not None and not isinstance(ld, str):
                    raise ValueError("stuck state: bad last_digest")
                det._last_digest = ld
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


class ExploreWindow:
    """The turns on which the explore action is offered (``help.explore_action``, WP7.33; the user's
    decision of Dec 1, 2026: strong help, available only after the game has stalled).

    A turn whose prompt shows a stuck notice (a level 1 nudge, an area notice or an escalation) opens
    the window, or fills it again when it is open: the action is offered on that turn and on the next
    ``turns_after`` model turns. One explore that walked (``ActResult.explore["used"]``) closes it until
    the next notice. Call ``begin(notice)`` once per model prompt, before building it, and ``end(used)``
    once after that turn (also a skipped one, with ``used`` False). Turns the operator played call
    neither. Like the detector it never looks at a switch; the loop uses it only with the switch on."""

    def __init__(self, turns_after: int = 2):
        self.turns_after = max(0, int(turns_after))
        self.left = 0
        """Model turns the action is still offered on, counting the next prompt (0: closed)."""
        self.windows = 0
        """Windows opened so far in this trial (a notice while one is open fills it; it is not counted)."""

    def begin(self, notice: bool) -> tuple[bool, int, bool]:
        """At a model turn's prompt: ``(offered, turns left after this one, opened by this turn)``."""
        opened = False
        if notice:
            opened = self.left == 0
            self.windows += opened
            self.left = self.turns_after + 1
        offered = self.left > 0
        return offered, max(self.left - 1, 0), opened

    def end(self, used: bool) -> None:
        """After a model turn: one explore that walked closes the window; otherwise one turn of it is gone."""
        self.left = 0 if used else max(self.left - 1, 0)

    def state(self) -> dict[str, Any]:
        """For a checkpoint's ``.loop.json``."""
        return {"left": self.left, "windows": self.windows}

    def load(self, data: Any) -> None:
        """The window a checkpoint saved (``state``); anything unreadable leaves it closed."""
        if not isinstance(data, dict):
            return
        left, windows = data.get("left"), data.get("windows")
        if isinstance(left, int) and not isinstance(left, bool) and left >= 0:
            self.left = min(left, self.turns_after + 1)
        if isinstance(windows, int) and not isinstance(windows, bool) and windows >= 0:
            self.windows = windows


def _count_of(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


class ClaimTestWindow:
    """When a negative route claim of the model is offered as a test (``help.claim_test``, WP8.43; strong help
    that acts, so only after the game has stalled, as ``ExploreWindow``).

    A turn whose prompt shows a stuck notice (a level 1 nudge, an area notice or an escalation) opens a stall
    window, or fills it again while it is open, as ``ExploreWindow`` does. On a notice turn of a window that has
    had no offer yet, the loop may open one offer (``open``) for a claim that was not offered in the last
    ``cooldown`` turns; the offer then stays open on that turn and the next ``turns_after`` model turns on which
    the player was free to walk, until a test gets as far as it can (``end(closed=True)``): a test stopped by a
    battle may be sent again after it. At most one offer per window. What a test showed is kept per claim
    (``note_verdict``) and given back for ``cooldown`` turns (``verdicts``). Call ``begin(notice, turn)`` once per
    model prompt, before building it, and ``end(closed, counted)`` once after that turn (also a skipped one, with
    ``closed`` False). Turns the operator played call neither. Like the detector it never looks at a switch."""

    WAIT_TURNS = 30
    """Turns past its own an offer may stay open over turns the player was not free to walk."""

    def __init__(self, turns_after: int = 2, cooldown: int = 100):
        self.turns_after = max(0, int(turns_after))
        self.cooldown = max(1, int(cooldown))
        self.window = 0
        """Model turns of the stall window left, counting the next prompt (0: no window)."""
        self.offered_in_window = False
        self.offer: dict[str, Any] | None = None
        """The open offer as the loop made it (``claim``, ``target``, ``text``, ...) with its ``key`` and
        ``turn``; None while none is open."""
        self.left = 0
        """Model turns the open offer is still offered on, counting the next prompt."""
        self.windows = 0
        self.offers = 0
        self.last_offered: dict[str, int] = {}
        """Claim identity (``open``'s ``ident``) -> the turn it was last offered."""
        self.tests: dict[str, dict[str, Any]] = {}
        """Claim identity -> ``{"turn", "text"}``: what its last test showed."""

    def begin(self, notice: bool, turn: int | None = None) -> tuple[bool, bool]:
        """At a model turn's prompt: ``(an offer may be opened now, a window was opened by this turn)``. An
        offer older than ``turns_after + WAIT_TURNS`` turns is closed first (turns the player was not free
        to walk do not use the offer up, but it does not wait for ever)."""
        if self.offer is not None and turn is not None and \
                turn - int(self.offer.get("turn", turn)) > self.turns_after + self.WAIT_TURNS:
            self.offer, self.left = None, 0
        opened = False
        if notice:
            opened = self.window == 0
            if opened:
                self.windows += 1
                self.offered_in_window = False
            self.window = self.turns_after + 1
        return bool(notice and not self.offered_in_window and self.offer is None), opened

    def may_offer(self, key: str, turn: int) -> bool:
        """The claim ``key`` was not offered in the last ``cooldown`` turns."""
        last = self.last_offered.get(key)
        return last is None or turn - last >= self.cooldown

    def open(self, offer: dict[str, Any], key: str, turn: int, ident: str | None = None) -> None:
        """Open an offer for the claim ``key`` (as logged); ``ident``, the claim's identity (where it is, its
        words, its place: ``claims.claim_identity``, WP8.49), is what the cooldown and the test's result are
        kept under (``key`` when not given)."""
        ident = key if ident is None else ident
        self.offer = {**offer, "key": key, "id": ident, "turn": turn}
        self.left = self.turns_after + 1
        self.offered_in_window = True
        self.offers += 1
        self.last_offered[ident] = turn

    @property
    def open_now(self) -> bool:
        return self.offer is not None and self.left > 0

    @property
    def turns_left(self) -> int:
        """Turns the open offer is still offered on after this one."""
        return max(self.left - 1, 0)

    def end(self, closed: bool, counted: bool = True) -> None:
        """After a model turn: a test that got as far as it could (it arrived, or found no way on) closes the
        offer; otherwise one turn of it is gone, unless the turn is not ``counted`` (the player was not free
        to walk: a battle, a menu, text, such as the battle that stopped a test)."""
        if self.offer is not None:
            self.left = 0 if closed else self.left - (1 if counted else 0)
            if self.left <= 0:
                self.offer, self.left = None, 0
        self.window = max(self.window - 1, 0)

    def note_verdict(self, key: str, turn: int, text: str) -> None:
        self.tests[key] = {"turn": turn, "text": text}

    def verdicts(self, turn: int) -> dict[str, str]:
        """Claim identity -> "Tested on turn N: ..." for the tests of the last ``cooldown`` turns."""
        return {k: f"Tested on turn {v['turn']}: {v['text']}" for k, v in self.tests.items()
                if turn - v["turn"] < self.cooldown}

    def state(self) -> dict[str, Any]:
        """For a checkpoint's ``.loop.json``."""
        return {"window": self.window, "offered_in_window": self.offered_in_window, "offer": self.offer,
                "left": self.left, "windows": self.windows, "offers": self.offers,
                "last_offered": dict(self.last_offered), "tests": {k: dict(v) for k, v in self.tests.items()}}

    def load(self, data: Any) -> None:
        """The state a checkpoint saved (``state``); anything unreadable is left as it was."""
        if not isinstance(data, dict):
            return
        for name, top in (("window", self.turns_after + 1), ("left", self.turns_after + 1),
                          ("windows", None), ("offers", None)):
            n = _count_of(data.get(name))
            if n is not None:
                setattr(self, name, n if top is None else min(n, top))
        if isinstance(data.get("offered_in_window"), bool):
            self.offered_in_window = data["offered_in_window"]
        offer = data.get("offer")
        self.offer = dict(offer) if isinstance(offer, dict) and self.left > 0 else None
        if self.offer is None:
            self.left = 0
        last = data.get("last_offered")
        if isinstance(last, dict):
            self.last_offered = {str(k): v for k, v in last.items() if _count_of(v) is not None}
        tests = data.get("tests")
        if isinstance(tests, dict):
            self.tests = {str(k): {"turn": v["turn"], "text": v["text"]} for k, v in tests.items()
                          if isinstance(v, dict) and _count_of(v.get("turn")) is not None
                          and isinstance(v.get("text"), str)}
