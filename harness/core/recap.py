"""Recaps of earlier play (WP8.34): a few lines the model is shown about stretches older than its history.

The model sees its goals, its memory and its last ``prompt.history_length`` turns; nothing says what it
did between ten turns ago and the oldest goal. In long games (Qwen 4 around Cerulean City for about 1,300
turns) it went back to the same places and tried the same doors with no record of having done so. A recap
is one short paragraph per stretch of play (``prompt.recap_turns`` turns, and at a milestone, cut by
``story.StoryTracker`` exactly as the story cuts them): the places and the turns spent in each, the
crossings between them, what the adapter says happened (battles, items, people, and the failures it
counts: blocked tiles, walks with no way, scripted stops), milestones and the goals written or finished.

Two sources (``prompt.recap_source``):

``harness``  built here from the turn records, no model call, deterministic (``build_recap``). The game's
             own happenings come from the adapter's optional ``recap_points(record, state)``, a pure function
             over a logged record (``record_view``) and a small JSON state of its own, so the same recap is
             built from a run folder afterwards (``recaps_from_log``, ``python -m harness recap``).
``model``    the story call in its ``recap`` style (``story.write_entry(..., style="recap")``): the stretch's
             digest, the model asked for one to three second-person sentences. Its seeds are the story's
             (``call_seed(trial_seed, last_turn, STORY_SEED_OFFSET + attempt)``), so no play call's seed changes.
             A failed call shows the harness recap of that stretch (``Recap.model_failure`` says why).

The harness recap is built in every run, whatever the switches say, and logged in the record of the
next turn (``extra["recap"]``, with the model's when there is one); the section "What you did earlier"
(the last ``prompt.recap_entries`` recaps, oldest first) is shown only under ``help.recap``.

What a recap may repeat (WP8.41, rule 6: switches control what the model sees). A recap shown to the model,
and the digest a model's recap is written from, hold only what the run's switches let the model see in the
first place (``allowed_views``): places, milestones and the game's facts (party, bag, battles) under
``ram_facts``, what results said under ``action_feedback``, the game's text under ``dialog_text``, what the
text map said of a tile under ``tile_grid``, notices under ``loop_detection``. Each adapter point says which
of these it repeats (``needs``, default ``facts``) and may give a plainer ``alt`` text for fewer; the core
leaves out places, crossings and milestones without ``facts``. The full recap is still built and logged
(``Recap.harness``); the one shown is ``Recap.screened`` when it differs. The recaps
and the turns not yet in one go into each checkpoint's ``.recap.json`` and come along when a run is
resumed with its memory, so a long chain keeps them.
"""
from __future__ import annotations

import copy
import json
import os
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from harness.core.memory import estimate_tokens
from harness.core.runlog import TurnRecord, read_trial
from harness.core.story import (OPERATOR_CHECKPOINT, OPERATOR_COMMAND, Beat, Stretch, StoryTracker, _resumed_from,
                                beat_from_record, follow_chain, stretch_places)

__all__ = [
    "RECAP_SUFFIX",
    "RECAP_TITLE",
    "Recap",
    "RecapBeat",
    "RecapKeeper",
    "allowed_views",
    "build_recap",
    "recap_beat",
    "recap_section_lines",
    "recaps_from_log",
    "record_view",
    "screen_stretch",
]

RECAP_SUFFIX = ".recap.json"
"""Beside each checkpoint: the recaps so far, the turns not yet in one and the adapter's points state."""
RECAP_TITLE = "What you did earlier"
SCHEMA_VERSION = 1
KEPT = 200
"""Recaps kept in the sidecar (the newest); a prompt shows only ``prompt.recap_entries`` of them."""
GOAL_WORDS = 10
"""A goal quoted in a recap is cut to this many words."""
MAX_ITEMS = 4
"""Items listed per kind of happening (the most frequent first); the rest are counted."""
HEAD_PLACES = 3
"""Places named in a recap's first sentence (the most turns first); the rest are counted."""

VIEWS: dict[str, str] = {"facts": "ram_facts", "feedback": "action_feedback", "text": "dialog_text",
                         "map": "tile_grid", "notices": "loop_detection"}
"""What a recap may repeat, by the help switch that shows it to the model in the first place (WP8.41)."""
ALL_VIEWS = frozenset(VIEWS)


def allowed_views(switches: Any) -> frozenset[str]:
    """The views (``VIEWS``) a run's help switches show the model."""
    return frozenset(view for view, switch in VIEWS.items() if getattr(switches, switch, False))


def _screen_point(point: dict[str, Any], allow: frozenset[str]) -> dict[str, Any] | None:
    """``point`` as a recap the model is shown may hold it with ``allow``: its own text when every view it
    ``needs`` (default ``facts``) is allowed, else its ``alt`` text when that one's are, else None; its place
    only with ``facts``."""
    out = dict(point)
    if not set(point.get("needs") or ("facts",)) <= allow:
        alt = point.get("alt")
        if not (isinstance(alt, dict) and isinstance(alt.get("text"), str)
                and set(alt.get("needs") or ("facts",)) <= allow):
            return None
        out["text"] = alt["text"]
    out.pop("alt", None)
    out.pop("needs", None)
    if "facts" not in allow:
        out.pop("place", None)
    return out


# --------------------------------------------------------------------------
# One turn
# --------------------------------------------------------------------------


@dataclass
class RecapBeat(Beat):
    """A story ``Beat`` plus what a recap needs that a story does not."""

    points: list[dict[str, Any]] = field(default_factory=list)
    """What the adapter says happened by this record (``recap_points``): ``{"cat", "text", "n", "rank",
    "key", "place", "tally"}``, all but ``cat`` and ``text`` optional. ``cat`` is the heading the recap lists
    the point under, ``rank`` orders the headings (lower first, cut last; the core's own parts are milestones
    at 1, back-and-forth crossings at 7, goals finished at 25, goals written at 45), ``n`` is added up over
    identical points, ``key`` makes a later point replace an earlier one. ``tally`` marks a failure that
    counts when it comes back: the heading gets the total, only what came back is listed (with its
    ``place`` when the items lie in several places), and a heading with nothing repeated is one short
    sentence ranked 40 lower. ``needs`` (default ``["facts"]``) names the views (``VIEWS``) the text repeats,
    and ``alt`` (``{"text", "needs"}``) a plainer text for a recap shown with fewer (WP8.41)."""
    new_goals: list[str] = field(default_factory=list)
    done_goals: list[str] = field(default_factory=list)


def record_view(record: TurnRecord | dict[str, Any]) -> dict[str, Any]:
    """The plain fields of a turn record the adapter's ``recap_points`` reads (the same live and from a
    log): turn, facts, extra, feedback, stop_event, skipped. No copy is made."""
    if isinstance(record, dict):
        get = record.get
        return {"turn": get("turn"), "facts": get("facts") or {}, "extra": get("extra") or {},
                "feedback": get("feedback") or "", "stop_event": get("stop_event"), "skipped": bool(get("skipped"))}
    return {"turn": record.turn, "facts": record.facts if isinstance(record.facts, dict) else {},
            "extra": record.extra if isinstance(record.extra, dict) else {}, "feedback": record.feedback or "",
            "stop_event": record.stop_event, "skipped": bool(record.skipped)}


def _goal_key(goal: str) -> str:
    """A goal compared without case and punctuation ("Catch a new pokemon." is "catch a new pokemon")."""
    return " ".join(re.sub(r"[^\w]+", " ", goal).casefold().split())


def _goal_changes(record: TurnRecord) -> tuple[list[str], list[str]]:
    """Goals written (in a list change, not there before) and goals finished (taken off with ``done``),
    compared without case and punctuation."""
    extra = record.extra if isinstance(record.extra, dict) else {}
    new: list[str] = []
    done: list[str] = []
    for source in (extra.get("knowledge"), extra.get("reflection")):
        if not isinstance(source, dict):
            continue
        for c in source.get("changes") or []:
            if not isinstance(c, dict) or c.get("kind") != "goals":
                continue
            old = [str(g) for g in c.get("old") or [] if isinstance(g, str)]
            now = [str(g) for g in c.get("new") or [] if isinstance(g, str)]
            old_keys, now_keys = {_goal_key(g) for g in old}, {_goal_key(g) for g in now}
            new += [g for g in now if _goal_key(g) not in old_keys and g not in new]
            if c.get("reason") == "done":
                done += [g for g in old if _goal_key(g) not in now_keys and g not in done]
    return new, done


def _clean_points(points: Any) -> list[dict[str, Any]]:
    out = []
    for p in points or []:
        if isinstance(p, dict) and isinstance(p.get("cat"), str) and isinstance(p.get("text"), str):
            out.append({k: p[k] for k in ("cat", "text", "n", "rank", "key", "place", "tally", "needs", "alt")
                        if p.get(k) is not None})
    return out


COMMAND_SHOWN = "a person changed the game with a testing tool"
"""A testing command as a recap's digest gives it: what the model's prompt said of it (``loop._operator_note``),
never the command itself (WP8.58)."""


def _shown_operator(lines: Sequence[str]) -> list[str]:
    """A beat's operator lines as the model may see them (WP8.58): a testing command only as
    ``COMMAND_SHOWN``, a checkpoint load without its file's name; hints, goals and the controls as they are."""
    out: list[str] = []
    for line in lines:
        if line.startswith(OPERATOR_COMMAND):
            line = COMMAND_SHOWN
        elif line.startswith(OPERATOR_CHECKPOINT):
            line = OPERATOR_CHECKPOINT
        if line not in out:
            out.append(line)
    return out


def _screen_beat(beat: Beat, allow: frozenset[str]) -> Beat:
    """A copy of ``beat`` with only what ``allow`` lets the model see (places, milestones and the team with
    ``facts``, results and stops with ``feedback``, the game's text with ``text``, notices with ``notices``),
    and never an operator's testing command or a checkpoint's file name (``_shown_operator``)."""
    out = copy.copy(beat)
    out.operator = _shown_operator(beat.operator)
    if "facts" not in allow:
        out.place, out.milestones, out.team, out.mode = None, [], None, None
    if "feedback" not in allow:
        out.feedback, out.stop = "", None
    if "text" not in allow:
        out.seen = []
    if "notices" not in allow:
        out.events = []
    if isinstance(beat, RecapBeat):
        out.points = [p for p in (_screen_point(p, allow) for p in beat.points) if p is not None]
    return out


def screen_stretch(stretch: Stretch, allow: frozenset[str] | None) -> Stretch:
    """``stretch`` with only what ``allow`` lets the model see (``_screen_beat``; None: every view); itself
    when that changes nothing. For the shown recap and the digest a model's recap is written from. Operator
    lines are screened whatever ``allow`` says (WP8.58)."""
    if allow is None or ALL_VIEWS <= allow:
        if all(_shown_operator(b.operator) == b.operator for b in stretch.beats):
            return stretch
        allow = ALL_VIEWS
    return Stretch([_screen_beat(b, allow) for b in stretch.beats], stretch.goals_before,
                   stretch.team_before if "facts" in allow else None)


def recap_beat(record: TurnRecord, points: Any = ()) -> RecapBeat:
    """The recap's beat for a record: the story's beat, the adapter's points, the goals' changes."""
    beat = beat_from_record(record)
    new, done = _goal_changes(record)
    return RecapBeat(**beat.to_json(), points=_clean_points(points), new_goals=new, done_goals=done)


# --------------------------------------------------------------------------
# The harness-written recap
# --------------------------------------------------------------------------


def _words(text: str, n: int) -> str:
    parts = " ".join(str(text).split()).split(" ")
    return " ".join(parts[:n]) + ("…" if len(parts) > n else "")


def _range(first: int, last: int) -> str:
    return f"Turn {first}" if first == last else f"Turns {first}-{last}"


def _place_counts(beats: Sequence[Beat]) -> list[tuple[str, int]]:
    counts: Counter[str] = Counter(b.place for b in beats if b.place)
    order = stretch_places(beats)
    return sorted(((p, counts[p]) for p in order), key=lambda pc: (-pc[1], order.index(pc[0])))


def _crossings(beats: Sequence[Beat]) -> list[tuple[str, int]]:
    """Changes of place between consecutive turns, as undirected pairs with counts, most first."""
    pairs: Counter[tuple[str, str]] = Counter()
    first: dict[tuple[str, str], int] = {}
    prev = None
    for i, b in enumerate(beats):
        if b.place and prev and b.place != prev:
            pair = tuple(sorted((prev, b.place)))
            pairs[pair] += 1  # type: ignore[index]
            first.setdefault(pair, i)  # type: ignore[arg-type]
        prev = b.place or prev
    ranked = sorted(pairs.items(), key=lambda kv: (-kv[1], first[kv[0]]))
    return [(f"{a} and {b}", n) for (a, b), n in ranked]


@dataclass
class _Part:
    rank: int
    text: str
    items: list[str] = field(default_factory=list)
    """For a list part: the items, most important first; trimmed from the end to fit."""
    more: int = 0

    def render(self, keep: int | None = None) -> str:
        if not self.items:
            return self.text
        items = self.items if keep is None else self.items[:keep]
        more = self.more + len(self.items) - len(items)
        tail = f"; and {more} other{'s' if more != 1 else ''}" if more else ""
        return f"{self.text}: {'; '.join(items)}{tail}."


def _times(n: int) -> str:
    return "" if n <= 1 else f" x{n}"


def _point_parts(beats: Sequence[RecapBeat], several_places: bool = False) -> list[_Part]:
    """The adapter's points summed per kind: identical texts in the same place add their counts; a point
    with a ``key`` replaces an earlier one with that key (a level reached, kept as the last). A tally's
    items name their place when the stretch was in ``several_places``."""
    cats: dict[str, dict[str, Any]] = {}
    for b in beats:
        for p in b.points:
            cat = cats.setdefault(p["cat"], {"rank": int(p.get("rank", 50)), "items": {}, "order": len(cats),
                                             "tally": bool(p.get("tally")), "total": 0})
            cat["total"] += int(p.get("n", 1))
            place = p.get("place") or ""
            ident = ("key", p["key"]) if p.get("key") else ("text", p["text"], place)
            item = cat["items"].get(ident)
            if item is None or p.get("key"):
                n = int(p.get("n", 1))
                cat["items"][ident] = {"text": p["text"], "n": n, "place": place,
                                       "at": len(cat["items"]) if item is None else item["at"]}
            else:
                item["n"] += int(p.get("n", 1))
    parts = []
    for name, cat in sorted(cats.items(), key=lambda kv: (kv[1]["rank"], kv[1]["order"])):
        items = sorted(cat["items"].values(), key=lambda it: (-it["n"], it["at"]))
        rank = cat["rank"]
        if cat["tally"]:
            # A count of failures: what came back again is listed; ones that happened once are only counted,
            # and a heading with nothing repeated says so in a few words and ranks with the least important.
            singles = sum(1 for it in items if it["n"] == 1)
            items = [it for it in items if it["n"] > 1]
            if not items:
                tail = "" if cat["total"] == 1 else ", never twice the same"
                parts.append(_Part(rank + 40, f"{name}: {_count(cat['total'])}{tail}."))
                continue
            named = several_places   # a tile means something only with its place
        else:
            singles, named = 0, False
        shown = [(f"{it['place']} " if named and it["place"] else "") + f"{it['text']}{_times(it['n'])}"
                 for it in items]
        title = f"{name} ({_count(cat['total'])})" if cat["tally"] else name
        parts.append(_Part(rank, title, shown[:MAX_ITEMS], max(0, len(shown) - MAX_ITEMS) + singles))
    return parts


def _count(n: int) -> str:
    return "once" if n == 1 else f"{n} times"


def build_recap(stretch: Stretch, budget_tokens: int = 90, allow: frozenset[str] | None = None) -> str:
    """The harness's recap of ``stretch``: one paragraph, within about ``budget_tokens`` (estimated).

    The first sentence names the turns and the places with the turns spent in each; the rest, most
    important first, are the adapter's points (failures counted, battles, items, people), the crossings,
    milestones and goals. When over budget, the least important parts lose items, then go. ``allow``: the
    views the recap may repeat (``allowed_views``; None: all, as logged)."""
    beats = screen_stretch(stretch, allow).beats
    first, last = beats[0].turn, beats[-1].turn
    places = _place_counts(beats)
    if len(places) == 1:
        head = f"{_range(first, last)}: all in {places[0][0]}."
    elif places:
        shown = [f"{p} ({n} turn{'s' if n != 1 else ''})" if i == 0 else f"{p} ({n})"
                 for i, (p, n) in enumerate(places[:HEAD_PLACES])]
        rest = len(places) - HEAD_PLACES
        head = (f"{_range(first, last)}: {', '.join(shown)}"
                + (f", +{rest} place{'s' if rest != 1 else ''}" if rest > 0 else "") + ".")
    else:
        head = f"{_range(first, last)}."
    parts: list[_Part] = []
    reached = [m for b in beats for m in b.milestones]
    if reached:
        parts.append(_Part(1, "Milestones reached", list(dict.fromkeys(reached))))
    parts += _point_parts(beats, len(places) > 1)  # type: ignore[arg-type]
    crossings = [(pair, n) for pair, n in _crossings(beats) if n >= 2]   # back and forth, not a single trip
    if crossings:
        items = [f"{pair} x{n}" for pair, n in crossings]
        parts.append(_Part(7, "Back and forth between", items[:MAX_ITEMS], max(0, len(items) - MAX_ITEMS)))
    done = list({_goal_key(g): g for b in beats for g in getattr(b, "done_goals", [])}.values())
    if done:
        parts.append(_Part(25, "Goals you finished", [f'"{_words(g, GOAL_WORDS)}"' for g in done]))
    done_keys = {_goal_key(g) for g in done}
    new = [g for k, g in {_goal_key(g): g for b in beats for g in getattr(b, "new_goals", [])}.items() if k not in done_keys]
    if new:
        parts.append(_Part(45, "Goals you wrote", [f'"{_words(g, GOAL_WORDS)}"' for g in new]))
    skipped = sum(1 for b in beats if b.skipped)
    if skipped:
        parts.append(_Part(60, f"{skipped} turn{'s' if skipped != 1 else ''} had no usable reply."))
    parts.sort(key=lambda p: p.rank)
    keeps: list[int | None] = [None] * len(parts)

    def text_now() -> str:
        return " ".join([head] + [p.render(k) for p, k in zip(parts, keeps) if k is None or k > 0])

    text = text_now()
    # Over budget: trim the least important list part by one item at a time (never below one item), then
    # drop whole parts from the least important, until it fits or only the head is left.
    while estimate_tokens(text) > budget_tokens:
        for i in range(len(parts) - 1, -1, -1):
            k = keeps[i] if keeps[i] is not None else len(parts[i].items)
            if parts[i].items and k > 1:
                keeps[i] = k - 1
                break
        else:
            alive = [i for i, k in enumerate(keeps) if k is None or k > 0]
            if not alive:
                break
            keeps[alive[-1]] = 0
        text = text_now()
    return text


# --------------------------------------------------------------------------
# Recaps and their keeping
# --------------------------------------------------------------------------


@dataclass
class Recap:
    """One stretch's recap: the harness's text always, the model's when ``recap_source`` is ``model``."""

    first_turn: int
    last_turn: int
    places: list[str]
    harness: str
    model: str | None = None
    model_failure: str | None = None
    carried: bool = False
    screened: str | None = None
    """The harness's recap as the run's switches let the model see it, when that differs from ``harness``
    (``build_recap(..., allow)``); None: the same."""

    def text(self, source: str) -> str:
        if source == "model" and self.model:
            return self.model
        return self.screened if self.screened is not None else self.harness

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"first_turn": self.first_turn, "last_turn": self.last_turn,
                               "places": list(self.places), "harness": self.harness}
        if self.screened is not None:
            out["screened"] = self.screened
        if self.model is not None:
            out["model"] = self.model
        if self.model_failure is not None:
            out["model_failure"] = self.model_failure
        return out

    @classmethod
    def from_json(cls, data: Any) -> "Recap | None":
        if not isinstance(data, dict):
            return None
        try:
            return cls(int(data["first_turn"]), int(data["last_turn"]), [str(p) for p in data.get("places") or []],
                       str(data["harness"]), data.get("model") if isinstance(data.get("model"), str) else None,
                       data.get("model_failure") if isinstance(data.get("model_failure"), str) else None,
                       screened=data.get("screened") if isinstance(data.get("screened"), str) else None)
        except (KeyError, TypeError, ValueError):
            return None


def recap_section_lines(recaps: Sequence[Recap], source: str, count: int) -> list[str]:
    """The section's lines: the last ``count`` recaps, oldest first."""
    shown = list(recaps)[-count:] if count > 0 else []
    return [f"- {r.text(source)}" for r in shown]


PointsFn = Callable[[dict[str, Any], Any], tuple[Any, Any]]


class RecapKeeper:
    """The recaps of one trial while it runs. The loop shows it every record it logs (``add_record``),
    asks it for the stretches waiting for a model call (``next_due``, only with ``recap_source`` model),
    takes ``unlogged`` for the next turn record, and saves ``state`` beside each checkpoint."""

    def __init__(self, interval: int, budget_tokens: int, points_fn: PointsFn | None = None, *,
                 model_source: bool = False, allow: frozenset[str] | None = None, kept: int | None = KEPT):
        self.tracker = StoryTracker(interval)
        self.kept = kept
        """The newest recaps kept (``KEPT`` live, so a sidecar stays small); None: all (a log rebuilt, WP8.58)."""
        self.budget = budget_tokens
        self.points_fn = points_fn
        self.model_source = model_source
        self.allow = None if allow is None or ALL_VIEWS <= allow else frozenset(allow)
        """The views a recap shown to the model may repeat (``allowed_views``); None: all of them."""
        self.recaps: list[Recap] = []
        self.points_state: Any = None
        self.due: list[tuple[Stretch, Recap]] = []
        self.unlogged: list[dict[str, Any]] = []
        self.errors = 0

    def points(self, record: TurnRecord) -> list[dict[str, Any]]:
        if self.points_fn is None:
            return []
        try:
            points, self.points_state = self.points_fn(record_view(record), self.points_state)
        except Exception:  # a recap is never worth a trial: an odd record gives no points
            self.errors += 1
            return []
        return _clean_points(points)

    def reset_points(self) -> None:
        """Forget the adapter's previous reading (after a checkpoint load the game jumped)."""
        self.points_state = None

    def add_record(self, record: TurnRecord) -> Recap | None:
        """Feed one logged record; the recap of a stretch it closed (also queued for the log), else None."""
        try:
            stretch = self.tracker.add(recap_beat(record, self.points(record)))
        except Exception:
            self.errors += 1
            return None
        if stretch is None:
            return None
        full = build_recap(stretch, self.budget)
        shown = build_recap(stretch, self.budget, self.allow) if self.allow is not None else full
        recap = Recap(stretch.first_turn, stretch.last_turn, stretch_places(stretch.beats), full,
                      screened=None if shown == full else shown)
        self.recaps.append(recap)
        if self.kept is not None:
            del self.recaps[:-self.kept]
        if self.model_source:
            self.due.append((stretch, recap))
        else:
            self.unlogged.append(self._log_entry(recap))
        return recap

    def next_due(self) -> tuple[Stretch, Recap] | None:
        return self.due.pop(0) if self.due else None

    def model_done(self, recap: Recap, text: str | None, failure: str | None, info: dict[str, Any] | None) -> None:
        recap.model, recap.model_failure = text, failure
        self.unlogged.append(self._log_entry(recap, info))

    def _log_entry(self, recap: Recap, info: dict[str, Any] | None = None) -> dict[str, Any]:
        out: dict[str, Any] = {**recap.to_json(), "harness_tokens": estimate_tokens(recap.harness)}
        if recap.model is not None:
            out["model_tokens"] = estimate_tokens(recap.model)
        if info is not None:
            out["call"] = info
        return out

    def take_unlogged(self) -> list[dict[str, Any]]:
        out, self.unlogged = self.unlogged, []
        return out

    # --- carrying it across a resume -------------------------------------

    def state(self) -> dict[str, Any]:
        # A stretch still waiting for its model call is saved with the harness's text only (a resume shows that).
        return {
            "v": SCHEMA_VERSION,
            "recaps": [r.to_json() for r in self.recaps],
            "open": [b.to_json() for b in self.tracker.beats],
            "goals_start": self.tracker.goals_start,
            "team_start": self.tracker.team_start,
            "points_state": self.points_state,
        }

    def state_with(self, record: TurnRecord) -> dict[str, Any]:
        """``state()`` as it will be once ``record`` is fed, this keeper left as it is: for a checkpoint written
        on a turn whose record is not logged yet (an operator's save during the turn, a turn held for its
        reflection), so a run resumed from it does not lose that turn from its recaps (WP8.41)."""
        saved = (self.recaps, self.tracker, self.points_state, self.due, self.unlogged, self.errors)
        self.recaps, self.due, self.unlogged = list(self.recaps), list(self.due), list(self.unlogged)
        self.tracker, self.points_state = copy.deepcopy(self.tracker), copy.deepcopy(self.points_state)
        try:
            self.add_record(record)
            return self.state()
        finally:
            self.recaps, self.tracker, self.points_state, self.due, self.unlogged, self.errors = saved

    def save_state(self, path: Path, record: TurnRecord | None = None) -> None:
        """Write ``state()`` (with ``record`` fed first when given: ``state_with``)."""
        state = self.state() if record is None else self.state_with(record)
        tmp = path.with_name("." + path.name + ".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)

    def load_carried(self, path: Path, *, up_to_turn: int | None = None) -> int:
        """Start from the recaps saved beside a checkpoint; returns how many were carried."""
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return 0
        if not isinstance(data, dict):
            return 0
        recaps = [r for r in (Recap.from_json(x) for x in data.get("recaps") or []) if r is not None]
        if up_to_turn is not None:
            recaps = [r for r in recaps if r.last_turn <= up_to_turn]
        for r in recaps:
            r.carried = True
        self.recaps = recaps
        beats = [b for b in (RecapBeat.from_json(x) for x in data.get("open") or []) if b is not None]
        goals = data.get("goals_start") if isinstance(data.get("goals_start"), list) else None
        team = data.get("team_start") if isinstance(data.get("team_start"), list) else None
        self.tracker.reset_to(beats, goals, team)
        self.points_state = data.get("points_state")
        return len(recaps)


# --------------------------------------------------------------------------
# From the log
# --------------------------------------------------------------------------


def _records(trial_dir: Path) -> tuple[list[TurnRecord], list[str], set[int]]:
    """The records of a trial and of the runs it was resumed from (``story.follow_chain``), in order, and the
    index (in the records) of the first record of each run of the chain that was resumed with fresh memory
    (``--fresh-memory``: its recaps started anew)."""
    chain, notes = follow_chain(trial_dir)
    out: list[TurnRecord] = []
    fresh: set[int] = set()
    for i, (path, limit) in enumerate(chain):
        data = read_trial(path)
        if data.torn_tail:
            notes.append(f"{path.parent.name}/{path.name}: the last line of turns.jsonl is torn and was left out")
        last = out[-1].turn if out else 0
        if i > 0:
            info = _resumed_from(path)
            if isinstance(info, dict) and info.get("memory") == "fresh":
                fresh.add(len(out))
        out += [r for r in data.records if r.turn > last and (limit is None or r.turn <= limit)]
    return out, notes, fresh


def _loaded_checkpoint(record: TurnRecord) -> bool:
    """The operator loaded a checkpoint before this record's turn (listed in its ``extra["operator"]``)."""
    extra = record.extra if isinstance(record.extra, dict) else {}
    return any(isinstance(op, dict) and op.get("kind") == "checkpoint_load" and not op.get("refused")
               for op in extra.get("operator") or [])


def recaps_from_log(
    trial_dir: Path | str,
    *,
    interval: int = 50,
    budget_tokens: int = 90,
    points_fn: PointsFn | None = None,
    first_turn: int | None = None,
    include_open: bool = False,
    write_model: Callable[[Stretch, list[Recap]], tuple[str | None, str | None]] | None = None,
    allow: frozenset[str] | None = None,
) -> tuple[list[Recap], list[str]]:
    """The harness recaps a run would have built: its records (and those of the runs it was resumed
    from, so the stretches fall as in a long chain) fed through a ``RecapKeeper``. ``first_turn`` keeps
    only recaps that end at or after it. ``include_open`` adds the last partial stretch.

    ``write_model(stretch, earlier)`` (``harness recap --model``) is asked for the model's recap of each
    kept stretch, oldest first, ``earlier`` being the recaps before it; it returns ``(text, failure)``.

    As the live loop: the adapter's previous reading is forgotten before a record that follows an operator's
    checkpoint load, and a run of the chain resumed with fresh memory starts its recaps anew (the recaps
    before it are not among those returned). ``allow``: the views a shown recap may repeat (``Recap.screened``)."""
    records, notes, fresh = _records(Path(trial_dir))

    def new_keeper() -> RecapKeeper:
        # Every recap of the log, not only the newest ``KEPT`` a live sidecar holds (WP8.58).
        return RecapKeeper(interval, budget_tokens, points_fn, model_source=write_model is not None, allow=allow,
                           kept=None)

    keeper = new_keeper()
    errors = 0
    for i, r in enumerate(records):
        if i in fresh:
            errors += keeper.errors
            keeper = new_keeper()
        elif _loaded_checkpoint(r):
            keeper.reset_points()
        keeper.add_record(r)
    keeper.errors += errors
    pairs = list(keeper.due) if write_model is not None else [(None, r) for r in keeper.recaps]
    if include_open and keeper.tracker.beats:
        stretch = keeper.tracker.take_open()
        if stretch is not None:
            full = build_recap(stretch, budget_tokens)
            shown = build_recap(stretch, budget_tokens, keeper.allow) if keeper.allow is not None else full
            pairs.append((stretch, Recap(stretch.first_turn, stretch.last_turn, stretch_places(stretch.beats), full,
                                         screened=None if shown == full else shown)))
    if first_turn is not None:
        pairs = [(s, r) for s, r in pairs if r.last_turn >= first_turn]
    if write_model is not None:
        done: list[Recap] = []
        for stretch, recap in pairs:
            recap.model, recap.model_failure = write_model(stretch, done)  # type: ignore[arg-type]
            done.append(recap)
    recaps = [r for _, r in pairs]
    if keeper.errors:
        notes.append(f"{keeper.errors} records could not be read for the recap")
    return recaps, notes


def format_recaps(recaps: Iterable[Recap], source: str = "harness") -> str:
    """The recaps as plain text, one per paragraph, with their token estimates."""
    out = []
    for r in recaps:
        text = r.text(source)
        out.append(f"{text}\n  [~{estimate_tokens(text)} tokens]")
    return "\n\n".join(out)


# --------------------------------------------------------------------------
# A prefix of the log only (WP5.7, the bench's retreat starts)
# --------------------------------------------------------------------------


def prefix_dicts(trial_dir: Path | str, cut_turn: int) -> tuple[list[dict[str, Any]], list[str], set[int]]:
    """The raw turn records (dicts, as logged) of turns before ``cut_turn`` of a trial and of the runs it was
    resumed from (``story.follow_chain``: the runs the trial descends from, each only up to the turn it was
    resumed at), oldest first. Each ``turns.jsonl`` is read line by line and left at its first record of
    ``cut_turn`` or later, so nothing written after the cut, not even a damaged line, is parsed. Returns the
    records, notes and the indices of the first record of each run of the chain resumed with fresh memory."""
    chain, notes = follow_chain(Path(trial_dir))
    out: list[dict[str, Any]] = []
    fresh: set[int] = set()
    for i, (path, limit) in enumerate(chain):
        last = int(out[-1].get("turn") or 0) if out else 0
        if i > 0:
            info = _resumed_from(path)
            if isinstance(info, dict) and info.get("memory") == "fresh":
                fresh.add(len(out))
        try:
            fh = open(path / "turns.jsonl", "rb")
        except OSError:
            notes.append(f"{path.parent.name}/{path.name}: no turns.jsonl")
            continue
        with fh:
            for raw in fh:
                if not raw.strip():
                    continue
                try:
                    data = json.loads(raw.decode("utf-8"))
                    turn = int(data["turn"])
                except (UnicodeDecodeError, ValueError, KeyError, TypeError):
                    notes.append(f"{path.parent.name}/{path.name}: a line could not be read and was left out")
                    continue
                if turn >= cut_turn or (limit is not None and turn > limit):
                    break
                if turn > last:
                    out.append(data)
    return out, notes, fresh


def prefix_records(trial_dir: Path | str, cut_turn: int) -> tuple[list[TurnRecord], list[str], set[int]]:
    """``prefix_dicts`` as ``TurnRecord``s (a record that does not load is left out, with a note; the fresh
    indices still point at the records kept)."""
    raw, notes, fresh_raw = prefix_dicts(trial_dir, cut_turn)
    out: list[TurnRecord] = []
    fresh: set[int] = set()
    for i, data in enumerate(raw):
        if i in fresh_raw:
            fresh.add(len(out))
        try:
            out.append(TurnRecord.from_json(data))
        except (ValueError, TypeError, KeyError):
            notes.append(f"turn {data.get('turn')}: the record could not be loaded and was left out")
    return out, notes, fresh


def recap_prefix(trial_dir: Path | str, cut_turn: int, *, interval: int = 50, budget_tokens: int = 90,
                 points_fn: PointsFn | None = None, allow: frozenset[str] | None = None) -> tuple[dict[str, Any], list[str]]:
    """The ``.recap.json`` state (``RecapKeeper.state``) a run would have saved beside a checkpoint taken just
    before ``cut_turn``: the records of turns before it only (``prefix_records``), fed as the live loop feeds
    them (a fresh-memory run of the chain starts anew, a checkpoint load forgets the previous reading). The
    finished recaps, the open stretch (``open``), ``points_state``, ``goals_start`` and ``team_start`` are all
    as of the cut; a record at or after it is never read, so the output is the same whatever they hold
    (``tests/test_prefix_leakage.py``). Returns the state and notes."""
    records, notes, fresh = prefix_records(trial_dir, cut_turn)
    keeper = RecapKeeper(interval, budget_tokens, points_fn, allow=allow)
    errors = 0
    for i, r in enumerate(records):
        if i in fresh:
            errors += keeper.errors
            keeper = RecapKeeper(interval, budget_tokens, points_fn, allow=allow)
        elif _loaded_checkpoint(r):
            keeper.reset_points()
        keeper.add_record(r)
    if keeper.errors + errors:
        notes.append(f"{keeper.errors + errors} records could not be read for the recap")
    return keeper.state(), notes


_MILESTONES_CLAUSE = re.compile(r" ?Milestones reached: (?P<items>.*?)\.(?= |$)")


def strip_labels(text: str, keep: Callable[[str], bool]) -> str:
    """``text`` (a recap) with the names of its "Milestones reached:" clause that ``keep`` refuses taken out,
    and the clause gone when none is left (WP5.7: a bench condition such as ``entered:MAP_MT_MOON_1F`` is the
    evaluator's label, not something the game showed). A trailing "; and N others" is left as it is."""
    def fix(m: re.Match) -> str:
        items = m.group("items").split("; ")
        more = [i for i in items if re.fullmatch(r"and \d+ others?", i)]
        kept = [i for i in items if i not in more and keep(i)]
        if not kept:
            return ""
        return f"{' ' if m.group(0).startswith(' ') else ''}Milestones reached: {'; '.join(kept + more)}."
    return _MILESTONES_CLAUSE.sub(fix, text)


def strip_bench_labels(state: dict[str, Any], keep: Callable[[str], bool]) -> tuple[dict[str, Any], int]:
    """A copy of a ``.recap.json`` state with every milestone name ``keep`` refuses taken out of the recaps'
    texts (``harness``, ``screened``, ``model``: ``strip_labels``) and out of the open stretch's beats, so a
    recap built later from them cannot name it either. Returns the copy and how many texts changed and beat
    milestones went."""
    out = copy.deepcopy(state)
    gone = 0
    for r in out.get("recaps") or []:
        for key in ("harness", "screened", "model"):
            if isinstance(r.get(key), str):
                new = strip_labels(r[key], keep)
                gone += r[key] != new
                r[key] = new
    for b in out.get("open") or []:
        if isinstance(b.get("milestones"), list):
            kept = [m for m in b["milestones"] if keep(str(m))]
            gone += len(b["milestones"]) - len(kept)
            b["milestones"] = kept
    return out, gone
