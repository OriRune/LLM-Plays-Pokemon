"""The goal menu (``goal_menu``, WP8.28): at a stall, a closed choice of the next goal.

The user's decision of Dec 4, 2026: at a stall the harness may offer the model a closed choice of its next
goal; the candidates come only from texts the turn's prompt already holds, so the harness never tells the
model anything it has not discovered. The probe ``tools/probe_goal_menu.py`` (WP8.27) measured the menu on
six saved stalls; this module is the part the probe and the turn loop share.

- The adapter makes goal sentences from its own texts (the optional ``goal_candidates``; the Gen 3 one in
  ``harness.gen3.goal_menu``), each with the exact string it was made from (``Candidate.source``).
- ``choose_candidates`` keeps the first ``prompt.menu_candidates`` of them whose source is in the prompt,
  that have a known way or an unknown one (never "no way"), and that say nothing a goal, side goal or
  pinned goal already says or a candidate kept before them says (``memory.is_rewording``, the same
  coordinate in the same place, the same place to go to, an item the asked line handed over that a goal
  names).
- ``stall_sentence`` says what is known of the stalled goal from the turns logged up to now.
- ``menu_prompt`` is the call: where the player is, the goals with their tags, the stall sentence, the
  options ((a) keep it, the candidates, then write your own), the question and the answer's form.
- ``parse_pick`` reads the reply leniently where nothing is guessed.

How the loop uses it (``harness.core.loop``, "Goal menu") and the switch (``harness.core.config``) are
described there.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

from harness.core.memory import KnowledgeBase, clean_line, is_rewording
from harness.core.prompt import LADDER_SYSTEM, _section, _stamped_goal_lines
from harness.core.reply import objects_in

GOAL_MENU_SEED_OFFSET = 500
"""The menu call's seed is ``call_seed(trial_seed, turn, GOAL_MENU_SEED_OFFSET)`` (the probe's samples add their
number): never one of the turn's own (0, 1), a reflection's (100 on), the story's (200 on), the ladder's (300
on) or the character sheet's (400 on)."""

MAX_CANDIDATES = 3
"""Candidates offered besides "keep it" and "write your own" (``prompt.menu_candidates``' default)."""

NO_WAY = "no way found from here"
"""The mark of the way an adapter's goal note may carry (``spot_of(..., reach=True)``, the Gen 3 adapter's
words); ``stall_sentence`` counts the turns whose note held it."""

NO_WAY_MIN = 10
"""Turns in a row with ``NO_WAY`` in the goal's note for the no-way stall sentence."""

LETTERS = "abcdefgh"


@dataclass
class Candidate:
    """One goal sentence offered (an adapter's ``goal_candidates`` item)."""

    kind: str
    """The adapter's word for what it is (Gen 3: ``target``, ``asked``, ``exit``, ``person``, ``thing``,
    ``sign``, ``side``, ``elsewhere``)."""
    text: str
    """The goal sentence offered."""
    source: str
    """The exact string of the prompt it was made from."""
    origin: str
    """Which text of the prompt (Gen 3: ``target line``, ``asked line``, ``untried list``)."""
    place: str | None = None
    """The place the goal is in, or the place to go to."""
    coord: str | None = None
    """``(x,y)`` when it names one."""
    reachable: bool | None = None
    """Whether its target has a known way; None when the text cannot say."""
    covers: tuple[str, ...] = ()
    """Names that make it a duplicate when a goal holds one."""
    goes_to: bool = False
    """It goes to a place as a whole, with no coordinate."""
    last: bool = False
    """Offered only when no other candidate is (WP8.59; Gen 3: a patch of floor not walked in a small room)."""

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> "Candidate | None":
        """A candidate from an adapter's dict, or None when it has no text or no source."""
        text, source = data.get("text"), data.get("source")
        if not isinstance(text, str) or not text.strip() or not isinstance(source, str) or not source:
            return None
        reachable = data.get("reachable")
        covers = data.get("covers") or ()
        return cls(str(data.get("kind") or "other"), text.strip(), source, str(data.get("origin") or ""),
                   data.get("place") if isinstance(data.get("place"), str) else None,
                   data.get("coord") if isinstance(data.get("coord"), str) else None,
                   reachable if isinstance(reachable, bool) else None,
                   tuple(str(c) for c in covers if isinstance(c, str)) if isinstance(covers, (list, tuple)) else (),
                   bool(data.get("goes_to")), bool(data.get("last")))


@dataclass(frozen=True)
class HeldGoal:
    """A goal the model holds (goals, side goals, pinned), with the place its stamp names."""
    text: str
    place: str | None = None


def held_goals(knowledge: KnowledgeBase) -> list[HeldGoal]:
    """The goals, side goals and pinned goals, each with its stamp's ``about`` or ``place``."""
    held = []
    for g in [*knowledge.goals, *knowledge.side_goals, *knowledge.pinned]:
        stamp = knowledge.goal_stamp(g) or knowledge.side_goal_stamp(g)
        held.append(HeldGoal(g, (stamp.about or stamp.place) if stamp else None))
    return held


def _same_place(c: Candidate, goal: HeldGoal) -> bool:
    """Whether a goal may be about the candidate's place: its stamp names no place or the same one, or its
    text names the place (or its last part: "Professor Oak's Lab")."""
    if goal.place is None or c.place is None or goal.place == c.place:
        return True
    return c.place in goal.text or c.place.split(" - ")[-1] in goal.text


def _dup_of_goal(c: Candidate, goal: HeldGoal) -> str | None:
    """Why ``c`` says what a held goal says, or None. Coordinates start again in every place, so a goal whose
    stamp names another place is a duplicate only by what it hands over or the place it goes to."""
    same = _same_place(c, goal)
    if same and is_rewording(c.text, goal.text):
        return f'rewords "{goal.text}"'
    if same and c.coord and c.coord in goal.text:
        return f'names {c.coord} as "{goal.text}" does'
    if any(i and i.casefold() in goal.text.casefold() for i in c.covers):
        return f'"{goal.text}" already names what was handed over'
    if c.goes_to and c.place and goal.text.casefold().startswith(f"go to {c.place}".casefold()):
        return f'"{goal.text}" already goes to {c.place}'
    return None


def _dup_of_candidate(c: Candidate, o: Candidate) -> str | None:
    if is_rewording(c.text, o.text):
        return f'rewords "{o.text}"'
    if c.coord and c.coord == o.coord and c.place == o.place:
        return f"names {c.coord} as \"{o.text}\" does"
    if c.coord is None and o.coord is None and c.place and c.place == o.place and c.goes_to and o.goes_to:
        return f"goes to {c.place} as \"{o.text}\" does"
    return None


def choose_candidates(pool: Iterable[Candidate], prompt_text: str, held: Sequence[HeldGoal],
                      limit: int = MAX_CANDIDATES) -> tuple[list[Candidate], list[dict[str, str]]]:
    """The first ``limit`` of ``pool`` whose source is in ``prompt_text``, that duplicate no held goal and no
    candidate kept before them; and why each other one was dropped. One marked ``last`` comes after the others and
    is kept only when none of them is."""
    kept: list[Candidate] = []
    dropped: list[dict[str, str]] = []
    for c in sorted(pool, key=lambda c: c.last):
        why = None
        if c.last and kept:
            why = "offered only when nothing else is"
        elif c.source not in prompt_text:
            why = "its source is not in the prompt"
        elif c.reachable is False:
            why = "no way to it"
        else:
            why = next((w for g in held if (w := _dup_of_goal(c, g))), None) or \
                  next((w for o in kept if (w := _dup_of_candidate(c, o))), None)
        if why is None and len(kept) >= limit:
            why = f"only {limit} candidates are offered"
        if why:
            dropped.append({"text": c.text, "kind": c.kind, "why": why})
        else:
            kept.append(c)
    return kept, dropped


# ---------------------------------------------------------------------- the stall sentence


def logged_novelty(stuck: Any) -> bool | None:
    """What a turn's ``extra.stuck`` says for the stall sentence: True when it met something new, False when it
    met nothing new on a turn the area notice counts, None when that is not logged or the turn is not counted
    (``area_counted`` false: the adapter gave no novelty set, as in a battle, or a quiet turn). Such a turn was
    logged ``novel: false`` and had been counted as one with nothing new (WP8.58: Terra T15244, "nothing new on
    166 of 216", 60 of them battle turns)."""
    if not isinstance(stuck, dict) or not isinstance(stuck.get("novel"), bool):
        return None
    if stuck["novel"]:
        return True
    return None if stuck.get("area_counted") is False else False


def stall_sentence(goal: str, stamp_turn: int | None, turn: int, records: Sequence[dict[str, Any]]) -> tuple[str, dict]:
    """What the menu says of the stalled goal, from the logged turns up to ``turn`` only. ``records``: one dict
    per logged turn, ``{"turn", "note"`` (the goal's note, ``extra.goal_notes``, or None), ``"novel"`` (True,
    False, or None when not logged), ``"held"`` (the goal was in that turn's prompt)``}``."""
    by_turn = {r["turn"]: r for r in records if r["turn"] <= turn}
    facts: dict[str, Any] = {"stamp_turn": stamp_turn, "turn": turn, "logged": len(by_turn)}
    no_way = 0
    t = turn
    while t in by_turn and NO_WAY in (by_turn[t].get("note") or ""):
        no_way += 1
        t -= 1
    facts["no_way_turns"] = no_way
    if no_way >= NO_WAY_MIN:
        facts["kind"] = "no_way"
        return f'"{goal}" has had no way from here for {no_way} turns.', facts
    if stamp_turn is not None:
        since = [r for x, r in by_turn.items() if stamp_turn < x <= turn]
        marked = sum(1 for r in since if NO_WAY in (r.get("note") or ""))
        facts.update(no_way_since=marked, logged_since=len(since))
        if marked >= NO_WAY_MIN and 2 * marked >= len(since):
            facts["kind"] = "no_way_some"
            return (f'"{goal}" has had no way from here on {marked} of the {len(since)} turns since you wrote it '
                    f"{turn - stamp_turn} turns ago.", facts)
    if stamp_turn is None:
        held = 0
        t = turn
        while t in by_turn and by_turn[t].get("held"):
            held += 1
            t -= 1
        facts.update(kind="held_logged", held_turns=held)
        if held == 0:
            return f'"{goal}" is one of your goals.', facts
        span = [by_turn[x] for x in range(turn - held + 1, turn + 1)]
    else:
        held = turn - stamp_turn
        span = [r for x, r in by_turn.items() if stamp_turn < x <= turn]
        facts.update(kind="age", age=held)
    counted = [r for r in span if r.get("novel") is not None]
    nothing = sum(1 for r in counted if r["novel"] is False)
    facts.update(novel_counted=len(counted), nothing_new=nothing)
    if not counted:
        return f'"{goal}" has been your goal for {held} turns.', facts
    if len(counted) == held:
        return f'"{goal}" has been your goal for {held} turns with nothing new on {nothing} of them.', facts
    if [r["turn"] for r in counted] == list(range(turn - len(counted) + 1, turn + 1)):
        return (f'"{goal}" has been your goal for {held} turns, with nothing new on {nothing} of the last '
                f"{len(counted)}.", facts)
    # Turns not counted lie among them (a battle's): "of the last N" would not be true (WP8.58).
    return (f'"{goal}" has been your goal for {held} turns, with nothing new on {nothing} of the {len(counted)} '
            "that counted.", facts)


# ---------------------------------------------------------------------- the menu and its answer


def menu_letters(candidates: Sequence[Any]) -> str:
    """The options' letters: (a) keep it, one per candidate, the last write your own."""
    return LETTERS[: len(candidates) + 2]


def menu_option(letter: str, goal: str, candidates: Sequence[Candidate]) -> tuple[str, str | None, Candidate | None]:
    """``(kind, text, candidate)`` of an option: ``keep``, a candidate's kind, or ``own`` (no text)."""
    letters = menu_letters(candidates)
    i = letters.index(letter)
    if i == 0:
        return "keep", goal, None
    if letter == letters[-1]:
        return "own", None, None
    c = candidates[i - 1]
    return c.kind, c.text, c


def menu_prompt(*, location: str | None, goal: str, stall: str, candidates: Sequence[Candidate],
                knowledge: KnowledgeBase, turn: int, notes: Mapping[str, str] | None) -> tuple[list[dict[str, Any]], str]:
    """The messages of the menu call and the same as text: where the player is, the goals with their tags
    and notes, the stall sentence, the options, the question and the answer's form."""
    letters = menu_letters(candidates)
    own = letters[-1]
    lines = [f'({letters[0]}) keep it: "{goal}"']
    lines += [f"({letters[i + 1]}) {c.text}" for i, c in enumerate(candidates)]   # unquoted: may hold a quote
    lines.append(f"({own}) write your own")
    choices = ", ".join(letters[:-1]) + f" or {own}"
    parts = [
        _section("Where you are", clean_line(location or "") or "(none)"),
        _section("Your goals", "\n".join(_stamped_goal_lines(knowledge, True, turn, 0, notes=notes)) or "(none)"),
        _section("A goal that is not moving", stall),
        _section("Pick one", "\n".join(lines)),
        _section("Question", f'Which will you follow now? A pick other than ({letters[0]}) takes the place of '
                             f'"{goal}" among your goals.'),
        _section("Answer", f'Reply with only this JSON object: {{"pick": "<{choices}>"}}. For ({own}) '
                           f'add your goal: {{"pick": "{own}", "own": "<your goal, in one short '
                           'sentence>"}'),
    ]
    user = "\n\n".join(parts)
    messages = [{"role": "system", "content": LADDER_SYSTEM}, {"role": "user", "content": user}]
    return messages, "=== SYSTEM ===\n" + LADDER_SYSTEM + "\n\n=== USER ===\n" + user + "\n"


class BadPick(Exception):
    def __init__(self, reason: str, message: str):
        super().__init__(f"{reason}: {message}")
        self.reason = reason
        self.message = message


_LETTER = re.compile(r"^\s*\(?([a-h])\)?(?:[\s.:,)\-]|$)", re.I)
_FENCE = re.compile(r"^```(?:json)?\s*(.*?)\s*```$", re.S)


def _letter(value: Any) -> str | None:
    if isinstance(value, str):
        m = _LETTER.match(value)
        return m.group(1).lower() if m else None
    return None


def parse_pick(text: str, letters: str, *, truncated: bool = False) -> tuple[str, str | None]:
    """``(letter, own)`` from a reply. Lenient where nothing is guessed: ``pick`` may be written ``"b"``,
    ``"(b)"`` or ``"b) ..."``; ``answer`` or ``choice`` in place of ``pick``; ``text`` or ``goal`` in place of
    ``own``; the one object holding a pick may be taken out of prose; a reply that is a letter alone counts.
    Raises ``BadPick`` (``truncated``, ``not_json``, ``missing_field``, ``bad_pick``, ``missing_own``)."""
    if truncated:
        raise BadPick("truncated", "the reply was cut off")
    body = (text or "").strip()
    m = _FENCE.match(body)
    body = m.group(1) if m else body
    data: Any = None
    try:
        data = json.loads(body)
    except ValueError:
        found = [o for o in objects_in(body) if isinstance(o, dict) and any(k in o for k in ("pick", "answer", "choice"))]
        if len(found) == 1:
            data = found[0]
        elif re.fullmatch(r"\(?[a-h]\)?\.?", body, re.I):
            data = {"pick": body}
        else:
            raise BadPick("not_json", "the reply is not one JSON object") from None
    if not isinstance(data, dict):
        raise BadPick("not_json", "the reply is not a JSON object")
    raw = next((data[k] for k in ("pick", "answer", "choice") if k in data), None)
    if raw is None:
        raise BadPick("missing_field", 'the reply has no "pick"')
    letter = _letter(raw)
    if letter is None or letter not in letters:
        raise BadPick("bad_pick", f'"pick" must be one of {", ".join(letters)}, not {json.dumps(raw)}')
    own = None
    if letter == letters[-1]:
        value = next((data[k] for k in ("own", "text", "goal") if isinstance(data.get(k), str)), None)
        own = clean_line(value) if value else ""
        if not own:
            raise BadPick("missing_own", f'a pick of ({letter}) needs "own": the goal in one sentence')
    return letter, own


def chosen_text(new: str, old: str) -> str:
    """What the model is told on its next turn after a pick other than keep took effect."""
    return f'You chose a new goal: "{new}". "{old}" was set aside; write it again to take it back.'
