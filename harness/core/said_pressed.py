"""The menu entry the model said it would choose, beside the one its presses chose (WP8.54, the
``said_vs_pressed`` switch). Generic: the adapter says which entries a menu had and which one an act's presses
chose (its optional ``menu_picks``) and which menu a prompt decides at (``menu_now``); this module reads the
model's own reasoning for the one entry it named as its choice, compares, and gives one line at the next prompt
at the same kind of menu: "Last turn you said WATER GUN; the press chose TACKLE." Nothing of the game: entries are
plain strings the adapter read from the screen, and the reading of the reasoning is a light reading of English.

Only clear cases count (``intended``). An entry is "named as the choice" when one of its mentions follows a word
of choosing within a few words ("use", "using", "pick", "select", "choose", "try", "go with", "attack with",
"then", "to": "I'll use FIGHT then pick Water Gun", "move UP to WATER GUN and select it") and none of its mentions
is negated ("Bubble has no PP", "the cursor is on BUBBLE", "instead of Tackle", "from BUBBLE"). Exactly one entry
may be named so; two (or an entry both chosen and negated) is unclear, and so is a reasoning that names entries
with no word of choosing ("Water Gun should one-shot it"). The case Codex's review warned of: at T7804 the
reasoning "Using FIGHT then Bubble (DOWN x2, A)" chose Bubble and the press chose Bubble: a match, no line.

``SaidVsPressed`` keeps one waiting mismatch per kind of menu. ``after_act`` is given the turn, the reasoning
and the act's picks; ``before_prompt`` the turn and the prompt's menu, and gives the line when the menu is of
the same kind, for the same chooser (the adapter's ``who``: the same Pokémon), and still lists the entry the
model named; the mismatch is then spent. A mismatch waits at most ``WAIT_TURNS`` turns, and a later pick of the
same kind replaces it (a match clears it). Both calls return what they decided, for ``extra["said_vs_pressed"]``,
whatever the switch says; the loop adds the line to the result shown only under the switch.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Mapping, Sequence

WAIT_TURNS = 10
"""Turns a mismatch waits for a menu of the same kind."""
MIN_LABEL = 3
"""Entries shorter than this are never matched (too likely to be an ordinary word)."""

_CHOICE_BEFORE = re.compile(
    r"(?:\b(?:use|using|uses|pick|picking|picks|select|selecting|selects|choose|choosing|chooses|try|trying|"
    r"go with|going with|go for|attack with|hit (?:it |them )?with|opt for|then|to|or|either)\b|[>→]|->)"
    r"\s+(?:(?:the|my|his|its|a|an|move)\s+){0,2}$")
"""A word of choosing just before a mention (the text before it, folded). "or" and "either" count too, so "use
Tackle or Water Gun" names two entries as choices: unclear."""
_NEG_BEFORE = re.compile(
    r"(?:\b(?:instead of|rather than|not|avoid|avoiding|than|from|except|without|no more)\s+(?:(?:the|my|its|a|an)\s+)?$"
    r"|n't\s+(?:\w+\s+){0,1}$|\bcursor\b[^.!?]{0,25}\bon\s+(?:the\s+)?$)")
_NEG_AFTER = re.compile(
    r"^\s*(?:,\s*)?(?:(?:has|have|had|is|was|with)\s+(?:no|zero|0|run out of|out of)\b|(?:is|was)\s+(?:out|empty|"
    r"useless|not)\b|(?:isn't|wasn't|won't|doesn't|didn't|can't|cannot)\b|\(?0\s*/\s*\d+|(?:which|that)\s+(?:has|have)"
    r"\s+(?:no|0)\b|is\s+at\s+0\b)")
_OR_AFTER = re.compile(r"^\s*(?:,\s*)?(?:or|and/or)\b")
"""A mention followed by "or" is one of two alternatives ("hope for the best with Bubble or Water Gun"): counted
as named, so the two together are unclear (T1895 of the 12B's game read as Water Gun before this)."""


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", str(text))
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


def _key(label: str) -> str:
    return " ".join(_fold(label).split())


def mentions(text: str, labels: Sequence[str]) -> list[tuple[str, int, int]]:
    """(label, start, end) of each whole-word mention of a label in ``text`` (folded), longest labels first,
    no two overlapping."""
    folded = _fold(text)
    taken: list[tuple[int, int]] = []
    out: list[tuple[str, int, int]] = []
    for label in sorted({l for l in labels if len(_key(l)) >= MIN_LABEL}, key=lambda l: -len(_key(l))):
        words = [re.escape(w) for w in _key(label).split()]
        rx = re.compile(r"(?<![a-z0-9])" + r"[\s\-_]*".join(words) + r"(?![a-z0-9])")
        for m in rx.finditer(folded):
            if any(m.start() < e and s < m.end() for s, e in taken):
                continue
            taken.append((m.start(), m.end()))
            out.append((label, m.start(), m.end()))
    return sorted(out, key=lambda t: t[1])


def intended(reasoning: str | None, labels: Sequence[str]) -> tuple[str | None, str]:
    """The one entry of ``labels`` the reasoning names as its choice, and why: ``(label, "chosen")``, or
    ``(None, "no_reasoning" | "none_named" | "no_choice_word" | "several" | "negated")``."""
    if not reasoning or not reasoning.strip():
        return None, "no_reasoning"
    folded = _fold(reasoning)
    found = mentions(reasoning, labels)
    if not found:
        return None, "none_named"
    chosen: dict[str, str] = {}
    negated: set[str] = set()
    for label, start, end in found:
        before = folded[max(0, start - 40):start]
        after = folded[end:end + 30]
        k = _key(label)
        if _NEG_BEFORE.search(before) or _NEG_AFTER.search(after):
            negated.add(k)
        elif _CHOICE_BEFORE.search(before) or _OR_AFTER.search(after):
            chosen.setdefault(k, label)
    picks = [k for k in chosen if k not in negated]
    if len(picks) == 1:
        return chosen[picks[0]], "chosen"
    if len(picks) > 1:
        return None, "several"
    if chosen:
        return None, "negated"
    return None, "no_choice_word"


def mismatch_line(said: str, chosen: str, turn_said: int, turn_now: int) -> str:
    when = "Last turn" if turn_now - turn_said == 1 else f"On turn {turn_said}"
    return f"{when} you said {said}; the press chose {chosen}."


class SaidVsPressed:
    """See the module docstring."""

    def __init__(self) -> None:
        self.waiting: dict[str, dict[str, Any]] = {}

    def after_act(self, turn: int, reasoning: str | None, picks: Sequence[Mapping[str, Any]] | None) -> dict[str, Any] | None:
        """Compare the reasoning with the act's picks; None when the act picked nothing from a menu."""
        if not picks:
            return None
        out: dict[str, Any] = {"picks": [dict(p) for p in picks], "decisions": []}
        by_kind: dict[str, list[Mapping[str, Any]]] = {}
        for p in picks:
            if isinstance(p, Mapping) and p.get("kind") and p.get("chosen"):
                by_kind.setdefault(str(p["kind"]), []).append(p)
        for kind, ps in by_kind.items():
            labels = [str(l) for l in ps[-1].get("labels") or ()]
            said, why = intended(reasoning, labels)
            chosen = [str(p["chosen"]) for p in ps]
            decision: dict[str, Any] = {"kind": kind, "said": said, "why": why, "chosen": chosen}
            if said is None:
                decision["decision"] = "unclear"
            elif _key(said) in {_key(c) for c in chosen}:
                decision["decision"] = "match"
                self.waiting.pop(kind, None)
            else:
                decision["decision"] = "mismatch"
                self.waiting[kind] = {"turn": turn, "said": said, "chosen": chosen[-1], "who": ps[-1].get("who")}
            out["decisions"].append(decision)
        return out

    def before_prompt(self, turn: int, menu: Mapping[str, Any] | None) -> dict[str, Any] | None:
        """The line for this prompt, if a waiting mismatch meets a menu of its kind: ``{"line", ...}``; a
        waiting one that ran out is reported as ``{"expired": ...}``; None when nothing waits."""
        for kind, w in list(self.waiting.items()):
            if turn - int(w["turn"]) > WAIT_TURNS:
                del self.waiting[kind]
                return {"expired": dict(w), "kind": kind}
        if not self.waiting or not isinstance(menu, Mapping):
            return None
        kind = str(menu.get("kind") or "")
        w = self.waiting.get(kind)
        if w is None:
            return None
        labels = {_key(str(l)) for l in menu.get("labels") or ()}
        if _key(w["said"]) not in labels:
            return {"kind": kind, "line": None, "why": "not_listed", "waiting": dict(w)}
        if w.get("who") is not None and menu.get("who") is not None and w["who"] != menu["who"]:
            return {"kind": kind, "line": None, "why": "other_chooser", "waiting": dict(w)}
        del self.waiting[kind]
        return {"kind": kind, "line": mismatch_line(w["said"], w["chosen"], int(w["turn"]), turn), "waiting": dict(w),
                "screen": menu.get("screen")}

    def to_json(self) -> dict[str, Any]:
        return {"waiting": self.waiting}

    def load_json(self, data: Mapping[str, Any] | None) -> None:
        waiting = (data or {}).get("waiting") if isinstance(data, Mapping) else None
        self.waiting = {str(k): dict(v) for k, v in (waiting or {}).items() if isinstance(v, Mapping)}
