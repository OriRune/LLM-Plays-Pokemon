"""The config of a person's game: a help level, their AI and their choices put together, then checked by the loader."""
from __future__ import annotations

import re
from dataclasses import dataclass, fields, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from harness.app.levels import level_table
from harness.app.starting_points import BEDROOM, BEGINNING
from harness.core.config import Config, parse_config, to_toml

#: Where a game starts: key -> (scenario, the state it needs).
STARTS = {"beginning": ("new_game_run", BEGINNING), "bedroom": ("open_run", BEDROOM)}
ALWAYS_THINKS_TOKENS = 3000
"""Reply room for a model whose thinking cannot be switched off: it counts its thinking in it."""


@dataclass(frozen=True)
class Player:
    """The AI that plays, as the practice turns found it."""

    way: str
    """``here`` (a program on this computer) or ``online``."""
    base_url: str
    model: str
    name: str
    program: str = ""
    cloud: bool = False
    api_key_env: str = ""
    pictures: bool = True
    thinks: str = "when_asked"
    """``when_asked``, ``never`` or ``always``."""
    thinking_style: str = "reasoning_effort"
    price_in: float = 0.0
    price_out: float = 0.0
    """Dollars per million tokens from the provider's list, for a call whose cost it does not report."""

    @classmethod
    def of(cls, data: Mapping[str, Any]) -> "Player":
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in names})


MONOLOGUES = ("off", "low", "high", "always")
"""How much the AI talks as it plays (the Play step; the user's decision of Dec 15, 2026): ``off`` is no personality
at all, the others are ``[character] monologue`` (``harness.core.monologue``)."""
DEFAULT_MONOLOGUE = "high"


def build(level: str, player: Player, *, rom: Path, states: Path, runs: Path, saves: Path, start: str = "bedroom",
          monologue: str = DEFAULT_MONOLOGUE, limit: float = 0.0) -> Config:
    """Raises ``ConfigError`` when the pieces do not fit together, ``KeyError`` for an unknown level, start or
    monologue.

    ``monologue`` other than ``off`` is a personality (on by default since Dec 14, 2026), which brings what it needs
    at every level: the comment field and the memory it writes itself, which takes the place of the notepad where a
    level has one; its value is how often the AI is asked for a comment. ``off`` is no personality at all."""
    if monologue not in MONOLOGUES:
        raise KeyError(monologue)
    character = monologue != "off"
    table = level_table(level)
    model, helps, run = table["model"], table["help"], table["run"]
    model |= {"base_url": player.base_url, "name": player.model}
    if player.way == "online":
        model["allow_remote_url"] = True
        model["api_key_env"] = player.api_key_env
    if player.thinks == "when_asked":
        model["thinking_style"] = player.thinking_style
    else:
        model |= {"thinking": "off", "thinking_style": "none" if player.thinks == "always" else player.thinking_style}
        model.pop("thinking_max_tokens", None)
        helps["thinking_on_demand"] = False
        if player.thinks == "always":
            model["max_tokens"] = ALWAYS_THINKS_TOKENS
    if not player.pictures:
        helps["screenshot"] = False
    scenario, _ = STARTS[start]
    if level == "full":
        helps["naming"] = start == "beginning"  # it types its own names; only the opening asks for any so early
    helps["character"] = bool(character)
    if character:
        helps |= {"commentary": True, "knowledge_base": True, "notes": False}  # the memory replaces the notepad
        table.setdefault("character", {})["monologue"] = monologue
    run |= {"scenario": scenario, "rom_path": str(rom), "states_dir": str(states), "runs_dir": str(runs), "saves_dir": str(saves),
            "stop_on_cut_prompts": True}
    if player.way == "online" and limit > 0:
        run |= {"spend_limit_usd": float(limit), "spend_limit_includes_earlier": True,
                "price_in_per_m": float(player.price_in), "price_out_per_m": float(player.price_out)}
    return parse_config(table)


def without_thinking(config: Config, player: Player) -> Config:
    """A game's config as it goes on now that the app plays with thinking off (Dec 15, 2026): no thinking on demand, no
    thinking asked for and no thinking cap. A game made before kept its own config when continued with the same
    choices, so "My games" would have gone on thinking; this makes it go on as a new game would. A model that always
    thinks is left as ``build`` made it (its thinking cannot be switched off). The launcher records the difference in
    the new run's ``run.json`` (``changed_from``), as it does for a changed monologue."""
    if player.thinks == "always":
        return config
    model = replace(config.model, thinking="off", thinking_max_tokens=0)
    return replace(config, model=model, help=replace(config.help, thinking_on_demand=False))


def write(config: Config, folder: Path, now: datetime | None = None) -> Path:
    """Write the game's config as a new file in ``folder`` and return it."""
    folder.mkdir(parents=True, exist_ok=True)
    short = re.sub(r"[^A-Za-z0-9]+", "-", config.model.name.split("/")[-1]).strip("-")[:40] or "game"
    stem = f"{(now or datetime.now()):%Y%m%d-%H%M%S}_{short}"
    path, n = folder / f"{stem}.toml", 1
    while path.exists():
        n += 1
        path = folder / f"{stem}-{n}.toml"
    path.write_text("# Written by the start page of LLM Plays Pokemon.\n\n" + to_toml(config), encoding="utf-8")
    return path
