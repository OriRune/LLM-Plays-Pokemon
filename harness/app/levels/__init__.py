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
    about: str
    result: str
    """What Claude Haiku 5.5 did with this level's help, one game each (Nov 30, 2026)."""
    reached: int
    """Steps of the eight up to the first badge that game reached (``harness.gen3.milestones``)."""


#: Most help first, as the page lists them.
LEVELS: tuple[Level, ...] = (
    Level("full", "Full help", "It also gets a map, a memory it writes itself, and can walk straight to a place it names.",
          "first gym badge at turn 454", 8),
    Level("some", "Some help", "We also tell it what the screen says, where it is and how its team is doing.",
          "first Pokémon at turn 98, first rival battle at 105", 3),
    Level("own", "On its own", "The AI gets the picture and nothing else. An experiment: even strong models get almost "
                               "nowhere.", "never left the bedroom in 200 turns", 0),
)
STEPS = 8

#: What the AI gets, and from which level on (0 own, 1 some, 2 full).
GETS: tuple[tuple[str, int], ...] = (
    ("The game picture", 0),
    ("The words on screen", 1),
    ("Its place, team and bag", 1),
    ("What its last move did", 1),
    ("A notepad it writes itself", 1),
    ("A map of what it has seen", 2),
    ("Its own goals, and a memory of what it learned", 2),
    ("A pointer to the next place to look at", 2),
    ("Walking to a place by name", 2),
)
RANK = {"own": 0, "some": 1, "full": 2}
MEMORY_GETS, NOTEPAD_GETS = GETS[6][0], GETS[4][0]
"""The line a personality brings at every level (it needs a memory of its own), and the one that memory replaces."""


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
