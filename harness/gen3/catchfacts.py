"""What the player has and has caught, beside a wild battle fought under a catch goal (WP8.53, the ``catch_facts``
switch).

Why. In the Qwen 4 game of Dec 6, 2026 (``runs/20261206-215512_*`` and ``runs/20261207-192231_*``, T8470 to 8869;
``night5/long_br_audit.md``) the model held "my party is full (6/6), so catching is pointless" (T8559, T8644,
T8722, T8736, T8743 to 8746, T8754: four runs from wild battles) while the game had said "ODDISH was transferred
to BILL'S PC." after three of its catches; it also threw balls at a species it already had (Oddish at T8609, 8639,
8676) under the pinned goal "Catch a new pokemon". The review of Dec 7 (Codex round 2, idea 4; Claude round 2,
"Party (5 of 6)") asked for the true state at the opening of a wild battle, with the three goal cases kept apart.

What is shown (``lines``), only while the last observation is a wild battle the battle record keeps (no trainer,
no demonstration), a pinned goal, goal or side goal is about catching (``battlerecord.catch_goal``), and the
screen is the battle's first prompt or its action menu:

- always: ``Party: 6 of 6.`` (the party's size; six is what the party menu shows), and when the game said where
  the last catch went: ``The game said your last catch, Oddish (61 turns ago), was transferred to BILL'S PC.``;
- for a goal about a new species, or about catching in general: the foe's species against the party and the
  catches the record saw: ``This foe, Oddish: 2 in your party; caught 3 times since turn 8306.`` or
  ``This foe, Abra: none in your party; not caught since turn 8306.``;
- for a goal that names a species (a ROM species name in its words): ``This foe is Abra, the species your goal
  names.`` or ``This foe is Oddish; your goal names Abra.``;
- a goal about filling the party ("full party", "six Pokémon") is the party line itself.

``cases`` (logged) are ``species``, ``fill``, ``new`` and ``any`` for the catch goals held. Nothing of the
Pokédex (its caught flags are never read: the player may never have opened it); "caught" means the catches the
record saw (``BattleRecord.catches``), counted from the record's first turn (``since_turn``). Names are the facts'
(species as the opponent and party lines). Pure: it reads a reading's facts data and the record, nothing else.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable, Sequence

from harness.gen3.battlerecord import BattleRecord, catch_goal, turns_ago

PARTY_SIZE = 6
"""The slots the party menu shows."""

SHOWN_DETAILS = frozenset({"battle_action_menu"})
"""The screens of a battle the lines are shown on besides its first prompt."""

_FILL = re.compile(r"\bfull (?:party|team)\b|\b(?:party|team) (?:is |of |to )?(?:6|six|full)\b|\bfill (?:up )?"
                   r"(?:the |my |your )?(?:party|team)\b|\b(?:6|six) (?:pokemon|members)\b|\bparty slots?\b")
_NEW = re.compile(r"\bnew (?:pokemon|species|kind|kinds|one|ones|type of pokemon)\b|\bdifferent (?:pokemon|species)\b"
                  r"|\bnot (?:yet )?(?:caught|owned|have)\b|\b(?:don't|do not|dont) (?:have|own)\b")


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text))
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


def species_in(text: str, names: Iterable[str]) -> list[str]:
    """The species names (as given) that ``text`` names as whole words, ignoring case and accents."""
    folded = _fold(text)
    out = []
    for name in names:
        f = _fold(name)
        if len(f) < 3:
            continue
        if re.search(r"(?<![a-z0-9])" + re.escape(f) + r"(?![a-z0-9])", folded) and name not in out:
            out.append(name)
    return out


def goal_cases(words: Sequence[str], species_names: Iterable[str]) -> list[dict[str, Any]]:
    """The catch goals among ``words`` with their cases: ``{"goal", "cases", "species"}``."""
    names = [n for n in species_names if isinstance(n, str) and n and n != "?"]
    out = []
    for text in words:
        if not isinstance(text, str) or catch_goal([text]) is None:
            continue
        folded = _fold(text)
        named = species_in(text, names)
        cases = []
        if named:
            cases.append("species")
        if _FILL.search(folded):
            cases.append("fill")
        if _NEW.search(folded):
            cases.append("new")
        if not cases:
            cases.append("any")
        out.append({"goal": text, "cases": cases, "species": named})
    return out


def _foe(data: dict[str, Any]) -> str | None:
    for b in (data.get("battle") or {}).get("battlers") or ():
        if isinstance(b, dict) and b.get("side") == "opponent" and not b.get("absent") and b.get("species"):
            return str(b["species"])
    return None


def _party(data: dict[str, Any]) -> list[str]:
    return [str(m.get("species")) for m in data.get("party") or ()
            if isinstance(m, dict) and m.get("species") and not m.get("is_egg")]


def _times(n: int) -> str:
    return "1 time" if n == 1 else f"{n} times"


def lines(data: dict[str, Any], record: BattleRecord, words: Sequence[str], species_names: Iterable[str],
          now: int, turn: int | None, first: bool) -> dict[str, Any] | None:
    """The lines for this prompt (see the module docstring) with what decided them, or None when nothing is to be
    shown: ``{"lines", "cases", "goals", "foe", "party", "screen"}``. ``data``: the last observation's facts data;
    ``now``: the act clock; ``turn``: the core's turn; ``first``: this is the battle's first prompt."""
    if data.get("mode") != "battle":
        return None
    battle = data.get("battle") if isinstance(data.get("battle"), dict) else None
    if battle is None or battle.get("is_trainer") or record.current is None:
        return None
    if record.current.get("trainer") or record.current.get("demo"):
        return None
    detail = data.get("mode_detail")
    if not (first or detail in SHOWN_DETAILS):
        return None
    goals = goal_cases(words, species_names)
    if not goals:
        return None
    cases = sorted({c for g in goals for c in g["cases"]}, key=["species", "fill", "new", "any"].index)
    party = _party(data)
    foe = _foe(data) or record.current.get("species")
    out = [f"Party: {len(party)} of {PARTY_SIZE}."]
    last = record.catches[-1] if record.catches else None
    if last is not None and last.get("sent_to"):
        out[0] += (f" The game said your last catch, {last.get('species') or 'a wild Pokémon'} "
                   f"({turns_ago(last, now, turn)}), was transferred to {last['sent_to']}.")
    if foe and any(c in ("new", "any", "species") for c in cases):
        have = sum(1 for p in party if _fold(p) == _fold(foe))
        caught = sum(1 for e in record.catches if _fold(e.get("species") or "") == _fold(foe))
        since = f" since turn {record.since_turn}" if record.since_turn is not None else ""
        held = "none in your party" if have == 0 else f"{have} in your party"
        got = f"caught {_times(caught)}{since}" if caught else f"not caught{since}"
        out.append(f"This foe, {foe}: {held}; {got}.")
    named = [n for g in goals for n in g["species"]]
    if foe and named:
        if any(_fold(n) == _fold(foe) for n in named):
            out.append(f"This foe is {foe}, the species your goal names.")
        else:
            names = []
            for n in named:
                if n not in names:
                    names.append(n)
            out.append(f"This foe is {foe}; your goal names {' and '.join(names)}.")
    return {"lines": out, "cases": cases, "goals": [g["goal"] for g in goals], "foe": foe, "party": len(party),
            "screen": "first" if first else detail}
