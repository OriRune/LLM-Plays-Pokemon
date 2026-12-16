"""How much the character speaks: ``[character] monologue`` (the user's decision of Dec 15, 2026).

Under the ``character`` switch the model's comments are its monologue. The setting has four values here, and the
app adds a fifth, "off", which is the ``character`` switch off (no sheet, no comments at all):

- ``moments`` (the default, so every config written before keeps its prompts byte for byte): the behaviour of
  WP8.22 and WP8.23. The comment rule lists its own moments, and the next prompt asks for a comment after an act
  that ended on ``ActResult.moment`` (a conversation, a battle turn, a battle's end).
- ``low``: big moments only. Asked after a battle ended, a place first come to, a badge, a new member of the team.
  No invitation after ``[character] quiet_turns`` silent turns; ``min_gap`` holds a comment outside an asked moment.
- ``high``: ``low``'s moments, and a battle beginning, one of the team fainting, a catch, a first conversation with
  someone and an item got; not every battle turn. ``min_gap`` and the quiet invitation as configured.
- ``always``: asked after every turn that did something, that is every turn but a plain one (below). ``min_gap``
  holds nothing.

"Asked" is never "required": the ask is one sentence on the next prompt's result line (``loop.MOMENT_ASK``); a
reply without a comment is valid and plays, and the miss is logged (``extra["moment_missed"]``). Under ``low`` and
``high`` the model is told of a miss on the turn after (``loop.MOMENT_MISSED``), as under ``moments``; under
``always``, where nearly every turn asks, the miss is only logged.

Which moments an act had comes from the adapter by kind (``ActResult.moments``, kinds in
``interfaces.MOMENT_KINDS``, each with the adapter's words); which kinds ask at which level is this module's
(``ASKED_KINDS``). The core knows no game.

A plain turn (``always``) is decided from generic data only: the act had no moment of any kind, no text went by
while acting (``ActResult.seen_text`` empty), the location label did not change (``Observation.location`` before and
after), no episode was going on before or after the act (``Observation.episode``: a battle in the Gen 3 adapter),
and the stuck detector found nothing new in the observation after it (``StuckStatus.novel`` false: no ground stood
on for the first time, no new person, text or item; the novelty tokens of ``Observation.novelty``). A walk over
ground walked before, a blocked press, or a menu cursor move that showed no new text is plain; anything else asks.
"""
from __future__ import annotations

from typing import Iterable

from harness.core.config import MONOLOGUE_LEVELS
from harness.core.interfaces import MOMENT_KINDS, Moment

LEVELS = MONOLOGUE_LEVELS
DEFAULT = "moments"
APP_LEVELS = ("off", "low", "high", "always")
"""The app's four choices (the Play step): "off" is the ``character`` switch off; the others set this level."""
APP_DEFAULT = "high"

_LOW = frozenset({"battle_end", "new_place", "badge", "new_member"})
ASKED_KINDS: dict[str, frozenset[str]] = {
    "low": _LOW,
    "high": _LOW | {"battle_start", "faint", "catch", "new_person", "item"},
    "always": frozenset(MOMENT_KINDS),
}
"""The moment kinds whose act asks for a comment on the next turn, per level (``moments`` reads ``ActResult.moment``
in its place)."""

# The part of the comment rule (prompt._FIELD_COMMENT_CHARACTER) that says when to comment, under ``moments``...
RULE_WHEN_MOMENTS = (
    'Write a comment only on a turn when one of these has just happened: you met someone or found something new; you '
    'came to a place you want to go into or a thing you want to look at; a conversation ended (say what you make of '
    'what was said); a battle turn played out; a battle was won or lost; you changed your plan (say why); you are '
    'stuck. Write one too when the result of your last action asks for a comment. On every other turn leave '
    '"comment" out: walking on, moving through a menu or reading on is no reason for one.')

# ...and in its place at each level: the level's moments, and nothing more, so the model is told the truth.
RULE_WHEN: dict[str, str] = {
    "moments": RULE_WHEN_MOMENTS,
    "low": (
        'Write a comment only at a big moment: a battle was won or lost; you came to a place for the first time; you '
        'earned a badge; a new member joined your team. The result of your last action asks for a comment at such a '
        'moment. On every other turn leave "comment" out: walking on, talking, a battle turn, finding something, '
        'moving through a menu or reading on is no reason for one.'),
    "high": (
        'Write a comment only on a turn when one of these has just happened: a battle began, or was won or lost; one '
        'of your team fainted, or you caught a new one; you came to a place for the first time; you talked with '
        'someone for the first time; you got an item; you earned a badge; a new member joined your team. The result '
        'of your last action asks for a comment at such a moment. On every other turn leave "comment" out: walking '
        'on, an ordinary battle turn, moving through a menu or reading on is no reason for one.'),
    "always": (
        'Write a comment on every turn on which something happened: a battle went on, text came up or someone '
        'talked, you came to another place, or you met or found something new. The result of your last action asks '
        'for one then. Leave "comment" out only when you just walked over ground you had walked before and nothing '
        'new happened.'),
}

# The words for an ``always`` ask on a turn that had no moment of its own, from the generic data that made it no plain
# turn (in this order).
WORDS_TEXT = "text came up on the screen"
WORDS_PLACE = "you came to another place"
WORDS_EPISODE = "the battle went on"
WORDS_NEW = "you came on something new"


def level_of(config) -> str | None:
    """The monologue level of ``config`` (``[character] monologue``), or None when the ``character`` switch is off."""
    if not getattr(config.help, "character", False):
        return None
    return getattr(getattr(config, "character", None), "monologue", DEFAULT) or DEFAULT


def asked(level: str, moments: Iterable[Moment]) -> tuple[Moment, ...]:
    """The moments of an act that ask for a comment at ``level``, in order, each kind's words once."""
    kinds = ASKED_KINDS.get(level, frozenset())
    out: list[Moment] = []
    for m in moments:
        if m.kind in kinds and m.words and all(m.words != o.words for o in out):
            out.append(m)
    return tuple(out)


def _and(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def plain(moments: Iterable[Moment], *, seen_text: bool, place_changed: bool, episode: bool, novel: bool) -> bool:
    """A plain turn (module docstring): no moment, no text went by, no change of place, no episode, nothing new."""
    return not (tuple(moments) or seen_text or place_changed or episode or novel)


def ask_words(level: str, moments: Iterable[Moment], *, seen_text: bool = False, place_changed: bool = False,
              episode: bool = False, novel: bool = False) -> str | None:
    """What the next prompt's ask names ("A moment worth a comment: <words>."), or None when nothing asks at
    ``level``. ``always`` asks on every turn that is not plain, naming the act's moments when it had any, else what
    made it no plain turn."""
    moments = tuple(moments)
    kept = asked(level, moments)
    if kept:
        return _and([m.words for m in kept])
    if level != "always" or plain(moments, seen_text=seen_text, place_changed=place_changed, episode=episode,
                                  novel=novel):
        return None
    what = [w for on, w in ((seen_text, WORDS_TEXT), (place_changed, WORDS_PLACE), (episode, WORDS_EPISODE),
                            (novel, WORDS_NEW)) if on]
    return _and(what) if what else None


def gap(level: str, min_gap: int) -> int:
    """``[character] min_gap`` as it holds at ``level``: none under ``always``."""
    return 0 if level == "always" else min_gap


def invites(level: str) -> bool:
    """The invitation after ``[character] quiet_turns`` silent turns is given at ``level`` (not under ``low``)."""
    return level != "low"


def tells_missed(level: str) -> bool:
    """A reply that left out an asked comment is told so on the turn after (not under ``always``: logged only)."""
    return level != "always"


def rule_when(level: str) -> str:
    """The sentences of the comment rule that say when to comment, at ``level``."""
    return RULE_WHEN.get(level, RULE_WHEN_MOMENTS)
