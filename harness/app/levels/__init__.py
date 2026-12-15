"""The three help levels as plain config files, and what the start page says of each."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

FOLDER = Path(__file__).resolve().parent
DEFAULT = "full"


@dataclass(frozen=True)
class Level:
    key: str
    name: str
    for_what: str
    """What the level is for, in one short sentence."""
    about: str
    """What the AI gets with it, in one sentence (the list ``GETS`` has it in full)."""
    result: str
    """What the tested model did with this level's help (``TESTED``): one game each."""
    reached: int
    """Steps of ``STEP_NAMES`` that game reached, from the first on."""
    turns: int
    """Turns that game played."""
    warning: str = ""
    """Said when the level is chosen."""


#: Most help first, as the page lists them.
LEVELS: tuple[Level, ...] = (
    Level("full", "Full help", "What our long games use, and the most fun to watch.",
          "It also gets a map, its own goals and memory, and can walk to a place by name.",
          "won the first badge at turn 454 of 500", 8, 500),
    Level("some", "Some help", "The basics, to compare with full help.",
          "It also reads the words on screen and knows where it is, its team and its bag.",
          "got its first Pokémon at turn 98 and had the first rival battle at turn 105, then nothing more in 200 turns",
          3, 200),
    Level("own", "On its own", "For testing: can a model play from the picture alone?",
          "It sees the game picture and nothing else.", "never left the bedroom in 200 turns", 0, 200,
          warning="In our one test of this level, a strong online model never left the first room in 200 turns. "
                  "We have tried it only that once, so it is here as an experiment."),
)

#: The eight steps up to the first badge, in the order the game asks for them (``harness.gen3.milestones``).
STEP_NAMES: tuple[str, ...] = (
    "Leave the house",
    "Get a first Pokémon",
    "The first rival battle (won or lost)",
    "Reach Viridian City",
    "Collect Oak's Parcel",
    "Get the Pokédex",
    "Reach Pewter City",
    "Win the first badge",
)
STEPS = len(STEP_NAMES)
TESTED = "Claude Haiku 5.5, a strong online model, one game at each level (Nov 30, 2026)"
"""Who played the games of ``Level.result``."""

GAME_PICTURE, NOTEPAD_GETS, MEMORY_GETS = ("The game picture", "A notepad it writes itself",
                                           "Its own goals, and a memory of what it learned")
"""The first line; the line a personality brings at every level (it needs a memory of its own), and the one that
memory replaces below full help."""

#: What the AI gets, from which level on (0 own, 1 some, 2 full), and what it is, said more fully.
GETS_MORE: tuple[tuple[str, int, str], ...] = (
    (GAME_PICTURE, 0, "The same picture you see, every turn, and a list of the buttons it pressed in its last few "
                      "turns."),
    ("The words on screen", 1, "What people say, signs, menus and battle messages, read from the game as text. Text "
                               "that only needs A to go on is moved along for it."),
    ("Where it is, its team and its bag", 1, "The name of the place and where it stands, its Pokémon with their "
                                             "health and moves, its items and its money."),
    ("What its last presses did", 1, "One line after each turn: how far it walked, what was in the way, what "
                                     "opened."),
    ("A notice when it seems to go in circles", 1, "When it keeps seeing the same things, a short note says so. "
                                                   "It does not say where to go."),
    (NOTEPAD_GETS, 1, "Notes it writes for itself, shown back to it every turn."),
    ("A map of what it has seen", 2, "A map of the screen in text, and of the places it has explored, with the "
                                     "doors it went through and the people it talked to."),
    (MEMORY_GETS, 2, "It writes its own goals and keeps what it learned. Now and then it stops to look back over "
                     "them."),
    ("A pointer to the nearest place it has not looked at", 2, "One line naming the nearest ground, way out or side "
                                                              "of a place it has not seen yet."),
    ("Walking to a spot or a place by name", 2, "It can ask to walk to a spot it sees, or to a place it has been, "
                                                "instead of pressing each step."),
    ("Choosing menu entries by name", 2, "It can pick a menu entry, such as an item or a move, by its name."),
)
GETS: tuple[tuple[str, int], ...] = tuple((text, rank) for text, rank, _ in GETS_MORE)
RANK = {"own": 0, "some": 1, "full": 2}


def level(key: str) -> Level:
    for item in LEVELS:
        if item.key == key:
            return item
    raise KeyError(key)


def level_table(key: str) -> dict[str, Any]:
    """The level's config as a dict, to fill in and give to ``harness.core.config.parse_config``."""
    level(key)
    with open(FOLDER / f"{key}.toml", "rb") as fh:
        return tomllib.load(fh)
