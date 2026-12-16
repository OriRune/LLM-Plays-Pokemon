"""The person's games: what the "My games" page lists, read from the run folders.

A game that was stopped and continued is several run folders, each naming the one it was resumed from; here it is one
``Game``: its tip (the run played last) and the runs before it. Only files are read. A run that never got as far as a
save (the AI did not answer at all) is no game of its own, and a failed attempt to continue does not hide the save it
started from.
"""
from __future__ import annotations

import base64
import io
import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from harness.app.gameconfig import Player
from harness.app.levels import RANK, STEPS, level
from harness.core.config import Config, ConfigError, load_config
from harness.core.saves import Checkpoint, SaveError, newest_checkpoint
from harness.core.spending import SPENDING_FILE, _costs, run_spent
from harness.core.story import _resumed_from

#: A level is known by its preset: each of the three has its own.
LEVEL_OF = {"full": "full", "baseline": "some", "pixels_only": "own"}
MOST_RUNS = 500


def _read(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def record_path(config: Path) -> Path:
    """Beside a game's config: the choices it was made from (the AI's plain name, the level ...). Never the key."""
    return config.with_suffix(".json")


def write_record(config: Path, player: Player, *, level: str, start: str, character: bool, cost_a_turn: float | None,
                 monologue: str | None = None) -> None:
    from dataclasses import asdict

    record_path(config).write_text(json.dumps({"player": asdict(player), "level": level, "start": start, "character": character,
                                               **({"monologue": monologue} if monologue else {}),
                                               "cost_a_turn": cost_a_turn}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def player_of(config: Config) -> Player:
    """The AI of a game without a record, as far as its config tells."""
    model = config.model
    thinks = "when_asked" if config.help.thinking_on_demand or model.thinking != "off" else "never"
    return Player("online" if model.api_key_env else "here", model.base_url, model.name, model.name.split("/")[-1],
                  "OpenRouter" if model.api_key_env else "", api_key_env=model.api_key_env, pictures=config.help.screenshot,
                  thinks=thinks, thinking_style=model.thinking_style, price_in=config.run.price_in_per_m,
                  price_out=config.run.price_out_per_m)


def picture(state: Path) -> str | None:
    """The save's own picture (a save file is a picture with the save inside it) as a ``data:`` address, alone."""
    from PIL import Image

    try:
        with Image.open(state) as im:
            out = io.BytesIO()
            im.convert("RGB").save(out, "PNG")
    except (OSError, ValueError, SyntaxError):
        return None
    return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode("ascii")


@dataclass
class Game:
    """One game: ``id`` is the folder name of its first run, which stays the same however often it is continued."""

    id: str
    tip: Path
    """The run played last (the one its newest save is in)."""
    runs: list[Path]
    """First to last."""
    save: Checkpoint
    played: float
    config: Config
    config_file: str | None
    """The config's name in the app's folder, when it is still there."""
    player: Player
    level: str | None
    start: str
    character: bool
    cost_a_turn: float | None
    spent: float
    ended: dict[str, Any]

    @property
    def monologue(self) -> str:
        """How much the AI talks in it: ``off`` (no personality), else its ``[character] monologue`` (``moments`` for a
        game made before the setting, Dec 15, 2026)."""
        return self.config.character.monologue if self.character else "off"

    @property
    def limit(self) -> float:
        return self.config.run.spend_limit_usd

    @property
    def limit_reached(self) -> bool:
        """Its spending limit leaves no room to go on."""
        if self.limit <= 0:
            return False
        told = _read(self.tip / "spending.json").get("stopped_because")
        return bool(told) or self.spent >= self.limit * 0.98

    def why(self) -> str:
        """Why it is not going on, in a sentence."""
        because, reason = self.ended.get("stopped_because"), self.ended.get("end_reason")
        if because:
            return str(because)
        if not self.ended:
            return "It broke off, maybe because the computer was switched off. It goes on from its last save."
        if reason == "stopped":
            return "You stopped it."
        if reason == "error":
            return ("The AI stopped answering." if "model server" in str(self.ended.get("error")) else
                    "Something went wrong on our side. It goes on from its last save.")
        return "It played all the turns it was given."


class Games:
    """Reads the runs folder, keeping what cannot have changed."""

    def __init__(self, runs: Path, configs: Path):
        self.runs, self.configs = Path(runs), Path(configs)
        self._saves: dict[Path, tuple[Any, Checkpoint | None]] = {}
        self._spent: dict[Path, tuple[Any, float]] = {}
        self._read_to: dict[Path, tuple[int, int, float]] = {}
        self._pictures: dict[Path, tuple[Any, str | None]] = {}
        self.lock = threading.Lock()

    @staticmethod
    def _stamp(path: Path) -> Any:
        try:
            stat = path.stat()
            return stat.st_mtime_ns, stat.st_size
        except OSError:
            return None

    def _save(self, run: Path) -> Checkpoint | None:
        trial = run / "trial_1"
        stamp = (self._stamp(trial / "checkpoints"), self._stamp(trial / "start"))
        kept = self._saves.get(run)
        if kept is None or kept[0] != stamp:
            try:
                kept = (stamp, newest_checkpoint(trial))
            except SaveError:
                kept = (stamp, None)
            self._saves[run] = kept
        return kept[1]

    def _money(self, run: Path) -> float:
        if (run / SPENDING_FILE).is_file():
            stamp = self._stamp(run / SPENDING_FILE)
            kept = self._spent.get(run)
            if kept is None or kept[0] != stamp:
                kept = self._spent[run] = (stamp, run_spent(run))
            return kept[1]
        # no limit, so no meter: the costs in its logs, read on from where the last look stopped (a game that goes on
        # for days must not be read whole again every few seconds while My games is open)
        return sum(self._logged(log) for name in ("turns.jsonl", "story.jsonl") for log in sorted(run.glob(f"trial_*/{name}")))

    def _logged(self, log: Path) -> float:
        try:
            stat = log.stat()
        except OSError:
            return 0.0
        ino, done, total = self._read_to.get(log, (stat.st_ino, 0, 0.0))
        if ino != stat.st_ino or stat.st_size < done:  # another file now: from the start
            done, total = 0, 0.0
        if stat.st_size > done:
            try:
                with open(log, "rb") as fh:
                    fh.seek(done)
                    for line in fh:
                        if not line.endswith(b"\n"):
                            break  # being written: the next look reads it whole
                        done += len(line)
                        if b"cost_usd" in line:
                            try:
                                total += _costs(json.loads(line))
                            except ValueError:
                                continue
            except OSError:
                pass
        self._read_to[log] = (stat.st_ino, done, total)
        return total

    def picture(self, game: Game) -> str | None:
        state = game.save.state
        stamp = self._stamp(state)
        kept = self._pictures.get(state)
        if kept is None or kept[0] != stamp:
            kept = self._pictures[state] = (stamp, picture(state))
        return kept[1]

    def _played(self, run: Path, save: Checkpoint) -> float:
        times = [p.stat().st_mtime for p in (run / "trial_1" / "turns.jsonl", save.state) if p.is_file()]
        return max(times, default=0.0)

    def all(self) -> list[Game]:
        """Every game, the one played last first."""
        with self.lock:
            try:
                runs = sorted((p for p in self.runs.iterdir() if p.is_dir() and not p.is_symlink() and not p.name.startswith(".")
                               and (p / "config.toml").is_file()), reverse=True)[:MOST_RUNS]
            except OSError:
                return []
            names = {r.name for r in runs}
            parent: dict[str, str | None] = {}
            for run in runs:
                origin = (_resumed_from(run / "trial_1") or {}).get("run")
                parent[run.name] = origin if origin in names and origin != run.name else None
            groups: dict[str, list[Path]] = {}
            for run in runs:
                groups.setdefault(self._chain(run.name, parent)[0], []).append(run)
            found = [g for root, members in groups.items() if (g := self._game(root, members, parent)) is not None]
        return sorted(found, key=lambda g: g.played, reverse=True)

    @staticmethod
    def _chain(name: str, parent: dict[str, str | None]) -> list[str]:
        """The run and those before it, first to last."""
        out = [name]
        while (before := parent.get(out[-1])) is not None and before not in out:
            out.append(before)
        return out[::-1]

    def _game(self, root: str, members: Iterable[Path], parent: dict[str, str | None]) -> Game | None:
        best: tuple[float, str, Path, Checkpoint] | None = None
        for run in members:
            save = self._save(run)
            if save is None or (save.kind == "start" and parent.get(run.name) is not None):
                continue  # nothing was played in it: the run it came from still holds the newest save
            key = (self._played(run, save), run.name, run, save)
            if best is None or key[:2] > best[:2]:
                best = key
        if best is None:
            return None
        played, _, tip, save = best
        try:
            config = load_config(tip / "config.toml")
        except ConfigError:
            return None
        name = _read(tip / "run.json").get("config_file")
        file = name if isinstance(name, str) and name == Path(name).name and (self.configs / name).is_file() else None
        record = _read(record_path(self.configs / file)) if file else {}
        told = record.get("player")
        try:
            player = Player.of(told) if isinstance(told, dict) and told.get("model") == config.model.name else player_of(config)
        except TypeError:
            player = player_of(config)
        runs = [self.runs / n for n in self._chain(tip.name, parent)]
        cost = record.get("cost_a_turn")
        return Game(root, tip, runs, save, played, config, file, player, LEVEL_OF.get(config.help.preset),
                    "beginning" if config.run.scenario == "new_game_run" else "bedroom", bool(config.help.character),
                    cost if isinstance(cost, (int, float)) and not isinstance(cost, bool) else None,
                    sum(self._money(r) for r in runs) if player.way == "online" else 0.0, _read(tip / "trial_1" / "trial.json"))

    def find(self, game_id: Any) -> Game | None:
        return next((g for g in self.all() if g.id == game_id), None)

    def public(self, game: Game, going: bool) -> dict[str, Any]:
        """The game as the page shows it."""
        shown = game.save.game
        badges = shown.get("badges")
        place = str(shown.get("place") or shown.get("location") or "Somewhere")
        done = len(shown.get("milestones") or [])
        return {
            "id": game.id, "place": place[:1].upper() + place[1:], "turn": game.save.turn,
            "badges": badges if isinstance(badges, int) else 0,
            "steps": None if badges else [min(done, STEPS), STEPS], "party": shown.get("party") or "",
            "ai": {"name": game.player.name, "way": game.player.way, "program": game.player.program, "cloud": game.player.cloud,
                   "pictures": game.player.pictures, "cost_a_turn": game.cost_a_turn},
            "level": game.level, "level_name": level(game.level).name if game.level in RANK else None,
            "character": game.character, "monologue": game.monologue if game.monologue != "moments" else "high",
            "spent": round(game.spent, 6), "limit": game.limit, "limit_reached": game.limit_reached,
            "played": round(game.played), "going": going, "why": "" if going else game.why(), "picture": self.picture(game),
        }
