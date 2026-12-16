"""What the start page shows and asks for (``/start``, ``/api/app/...``), and the one folder it keeps things in.

The folder (``--data DIR``, else ``~/.local/share/llm-plays``) holds ``state.json`` (which file, which AI, which
choices), ``openrouter.key`` (readable by its owner only), ``states/`` (the starting points), ``configs/``, ``runs/``,
``saves/`` and ``practice/``. Making the starting points and the practice turns each run in a process of their own
that prints its progress; a game is started through ``harness.web.launcher.Launcher``, so it goes on when the page is
closed.

Everything the page is told is in plain words: ``AppError`` carries a title and what to do, never a name from the code.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any, Callable, Mapping

from harness.app import finder, gamefile, gameconfig, starting_points
from harness.app import practice as practice_module
from harness.app.gameconfig import DEFAULT_MONOLOGUE, MONOLOGUES, STARTS, Player
from harness.app.games import Game, Games, write_record
from harness.app.keys import KeyStore
from harness.app.levels import DEFAULT, GETS_MORE, LEVELS, MEMORY_GETS, NOTEPAD_GETS, RANK, STEP_NAMES, TESTED
from harness.core.config import ConfigError
from harness.web.launcher import LaunchError, Launcher
from harness.web.models import KEY_ENV, OPENROUTER, Fetch, http_json

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA = Path("~/.local/share/llm-plays")
BUDGET = 1_000_000
"""Turns a game may take: it ends when the person stops it."""
LIMITS = (1.0, 2.0, 5.0, 10.0, 0.0)
DEFAULT_LIMIT = 1.0
MOST_OTHERS = 5
MODELS_KEPT_S = 24 * 3600
ONLINE_ROOM = 32_768
TURN_IN, TURN_OUT = 5000, 200
"""Tokens of a usual turn with full help, for a first guess of the cost from the prices."""
PICKS: tuple[str, ...] = ("anthropic/claude-haiku-5.5", "openai/gpt-6-luna", "qwen/qwen3.8-flash")


class AppError(Exception):
    """Something the person has to know: ``title`` says what, ``text`` what to do. ``status`` is the HTTP status."""

    def __init__(self, title: str, text: str = "", status: int = 409):
        super().__init__(title)
        self.title, self.text, self.status = title, text, status

    def public(self) -> dict[str, Any]:
        return {"ok": False, "title": self.title, "text": self.text}


# --------------------------------------------------------------------------------------------------- jobs


class Job:
    """A process that prints its progress as JSON lines. ``state``: ``going``, ``done``, ``failed`` or ``stopped``."""

    def __init__(self, argv: list[str], env: Mapping[str, str], log: Path, on_done: Callable[["Job"], None]):
        self.progress: dict[str, Any] = {}
        self.result: dict[str, Any] = {}
        self.error = ""
        self.state = "going"
        self.started = time.monotonic()
        self._stopped = False
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "wb") as errors:
            self.proc = subprocess.Popen(argv, cwd=REPO_ROOT, env=dict(env), stdin=subprocess.DEVNULL,
                                         stdout=subprocess.PIPE, stderr=errors, text=True, encoding="utf-8")
        self.on_done = on_done
        self.thread = threading.Thread(target=self._read, name="app-job", daemon=True)
        self.thread.start()

    def _read(self) -> None:
        for line in self.proc.stdout or ():
            try:
                value = json.loads(line)
            except ValueError:
                continue
            if not isinstance(value, dict):
                continue
            if value.get("done"):
                self.result = value
            elif "error" in value:
                self.error = str(value["error"])
            else:
                self.progress = value
        self.proc.wait()
        state = "stopped" if self._stopped else "done" if self.result else "failed"
        if state == "done":
            try:
                self.on_done(self)
            except Exception as exc:  # noqa: BLE001 - told as a failure of the job
                state, self.error = "failed", f"{type(exc).__name__}: {exc}"
        self.state = state

    def stop(self) -> None:
        self._stopped = True
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.thread.join(5)

    def public(self) -> dict[str, Any]:
        return {"state": self.state, "seconds": round(time.monotonic() - self.started), **self.progress}


def _money(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 1000


def _monologue_of(body: Mapping[str, Any]) -> str | None:
    """How much the AI should talk, from a page's request: ``monologue`` (one of ``MONOLOGUES``), or from an older page
    ``character`` (true: the default, false: off); neither: the default. None for a value that is neither."""
    if "monologue" in body:
        chosen = body.get("monologue")
        return chosen if chosen in MONOLOGUES else None
    character = body.get("character", True)
    if not isinstance(character, bool):
        return None
    return DEFAULT_MONOLOGUE if character else "off"


# --------------------------------------------------------------------------------------------------- the site


class AppSite:
    """One person's setup. ``places`` are the ports looked at, ``openrouter`` the online service's address (tests give
    stand-ins), ``roots`` the folders the file browser may show."""

    def __init__(self, data: Path | str = DEFAULT_DATA, *, places: tuple[tuple[int, str], ...] = finder.USUAL,
                 openrouter: str = OPENROUTER, fetch: Fetch = http_json, roots: list[Path] | None = None,
                 environ: Mapping[str, str] | None = None, python: str = sys.executable,
                 say: Callable[[str], None] | None = None):
        self.data = Path(data).expanduser().absolute()
        self.data.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.places, self.openrouter, self.fetch, self.python = places, openrouter, fetch, python
        self.roots = roots if roots is not None else gamefile.default_roots()
        self.say = say or (lambda text: print(text, file=sys.stderr, flush=True))
        self.keys = KeyStore(self.data)
        self.base_environ = dict(os.environ if environ is None else environ)
        self.states = self.data / "states"
        self.runs = self.data / "runs"
        self.configs = self.data / "configs"
        for folder in (self.runs, self.configs):
            folder.mkdir(exist_ok=True)
        self.lock = threading.RLock()
        self.kept = self._load()
        self.found: dict[str, finder.Found] = {}
        self.points: Job | None = None
        self.practice: Job | None = None
        self.launch: str | None = None
        self.games = Games(self.runs, self.configs)
        self.launcher = Launcher(repo_root=REPO_ROOT, configs_dir=self.configs, runs_dir=self.runs,
                                 saves_dir=self.data / "saves", python=python, environ=self.keys.environ(self.base_environ),
                                 say=self.say)
        self._file: tuple[tuple[str, int, int], gamefile.GameFile] | None = None

    # ------------------------------------------------------------------ what is kept

    @property
    def _state_file(self) -> Path:
        return self.data / "state.json"

    def _load(self) -> dict[str, Any]:
        try:
            kept = json.loads(self._state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return kept if isinstance(kept, dict) else {}

    def _monologue_kept(self) -> str:
        """How much the AI talks, as last chosen: ``monologue``, or from the ``character`` choice kept before Dec 15,
        2026 (on: ``high``, off: ``off``)."""
        chosen = self.kept.get("monologue")
        if chosen in MONOLOGUES:
            return chosen
        return "off" if self.kept.get("character") is False else DEFAULT_MONOLOGUE

    def _keep(self, **values: Any) -> None:
        with self.lock:
            self.kept.update(values)
            tmp = self._state_file.with_name("state.json.writing")
            tmp.write_text(json.dumps(self.kept, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            os.replace(tmp, self._state_file)

    def close(self) -> None:
        """Stop what only the page needs; a game goes on."""
        for job in (self.points, self.practice):
            if job is not None and job.state == "going":
                job.stop()

    # ------------------------------------------------------------------ the game file

    def game(self) -> gamefile.GameFile | None:
        """The remembered file, checked again whenever it changed on disk."""
        path = self.kept.get("game")
        if not isinstance(path, str):
            return None
        try:
            stat = os.stat(path)
            stamp = (path, stat.st_size, stat.st_mtime_ns)
        except OSError:
            stamp = (path, -1, -1)
        with self.lock:
            if self._file is None or self._file[0] != stamp:
                self._file = (stamp, gamefile.check(Path(path)))
            return self._file[1]

    def choose_game(self, path: Path | str) -> dict[str, Any]:
        checked = gamefile.check(path)
        if checked.ok:
            self._file = None
            self._keep(game=checked.path)
            if not starting_points.ready(self.states, checked.sha1):
                self.make_points()
        return checked.public()

    def drop_game(self, name: str, size: Any) -> dict[str, Any]:
        path = gamefile.find_dropped(name, size, self.roots) if isinstance(size, int) else None
        if path is None:
            raise AppError("We could not find that file again", "Your browser does not tell us where a dropped file is, and "
                           "we did not see it in your folders. Press “Choose a file” to pick it.", 404)
        return self.choose_game(path)

    def make_points(self) -> None:
        game = self.game()
        if game is None or not game.ok:
            raise AppError("First choose your game file")
        with self.lock:
            if self.points is not None and self.points.state == "going":
                return
            self.points = Job([self.python, "-m", "harness.app.starting_points", "--rom", game.path, "--out", str(self.states)],
                              self.base_environ, self.data / "practice" / "starting_points.log", lambda job: None)

    def points_state(self, game: gamefile.GameFile | None) -> dict[str, Any]:
        if game is None or not game.ok:
            return {"state": "none"}
        job = self.points
        if job is not None and job.state == "going":
            return job.public()
        if self._points_ready(game.sha1):
            return {"state": "ready"}
        return {"state": "failed" if job is not None and job.state == "failed" else "none"}

    def _points_ready(self, sha1: str) -> bool:
        try:
            stamp = (sha1, (self.states / starting_points.MANIFEST).stat().st_mtime_ns)
        except OSError:
            return False
        if getattr(self, "_ready_for", None) == stamp:
            return True
        if starting_points.ready(self.states, sha1):
            self._ready_for = stamp
            return True
        return False

    # ------------------------------------------------------------------ the AI

    def look(self) -> list[dict[str, Any]]:
        found = finder.look([*self.places, *((root, finder.OTHER) for root in self._others())])
        with self.lock:
            self.found = {f.id: f for f in found}
        return [self._found_public(f) for f in found]

    def _others(self) -> list[str]:
        """The addresses the person gave, still checked: only this computer's."""
        out = []
        for text in self.kept.get("others") or []:
            try:
                out.append(finder.address(text))
            except finder.AddressError:
                pass
        return out

    def add_address(self, typed: Any) -> list[dict[str, Any]]:
        """A model program that is not on one of the usual places; kept when it answers with models."""
        try:
            root = finder.address(typed)
        except finder.AddressError as exc:
            raise AppError("This address does not work", str(exc), 400) from None
        mine = next((name for port, name in self.places if root.endswith(f":{port}")), None)
        if not finder.look_at(root, mine or finder.OTHER):
            raise AppError("We found no model there", "Is the program open, with a model loaded? Many programs also need their "
                           "server switched on; that is where they show this address.")
        if mine is None:
            self._keep(others=[*(r for r in self._others() if r != root), root][-MOST_OTHERS:])
        return self.look()

    @staticmethod
    def _found_public(f: finder.Found) -> dict[str, Any]:
        return {"id": f.id, "name": f.name, "program": f.program, "pictures": f.pictures, "cloud": f.cloud}

    def more_room(self) -> dict[str, Any]:
        """Make the Ollama model that was just tried with more room, and try that one."""
        player = self._player()
        if player is None or player.program != "Ollama" or player.cloud or player.way != "here":
            raise AppError("This only works for a model in Ollama")
        if self.practice is not None and self.practice.state == "going":
            raise AppError("The practice turns are still going")
        try:
            made = finder.more_room(player.base_url, player.model)
        except finder.RoomError as exc:
            raise AppError("Ollama could not give it more room", str(exc)) from None
        self.look()
        chosen = next((f for f in self.found.values() if f.base_url == player.base_url
                       and f.model.removesuffix(":latest") == made), None)
        if chosen is None:
            raise AppError("Ollama made it, but does not list it yet", "Press “Look again” in a moment.")
        return self.try_out({"way": "here", "id": chosen.id})

    def _player(self) -> Player | None:
        ai = self.kept.get("ai")
        return Player.of(ai["player"]) if isinstance(ai, dict) and isinstance(ai.get("player"), dict) else None

    def save_key(self, key: Any) -> dict[str, Any]:
        """Keep the key once OpenRouter accepted it. Nothing said here ever holds the key."""
        text = str(key or "").strip()
        try:
            if not text.isascii() or " " in text or len(text) < 16:
                raise ValueError("That does not look like a key. It is one long word that usually starts with sk-or-.")
            answer = self.fetch(f"{self.openrouter}/credits", {"Authorization": f"Bearer {text}"})
            self.keys.save(text)
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise AppError("OpenRouter did not accept this key", "Check that you copied all of it. You can make a new one "
                               "on openrouter.ai, under Keys.") from None
            raise AppError("OpenRouter has a problem right now", "Try again in a few minutes.") from None
        except (OSError, TimeoutError):
            raise AppError("OpenRouter did not answer", "Is this computer online?") from None
        except ValueError as exc:
            raise AppError("This is not a key", str(exc) if "key" in str(exc) else "OpenRouter's answer made no sense.") from None
        self.launcher.environ = self.keys.environ(self.base_environ)
        body = answer.get("data") if isinstance(answer, dict) and isinstance(answer.get("data"), dict) else {}
        try:
            left = round(float(body["total_credits"]) - float(body["total_usage"]), 2)
        except (KeyError, TypeError, ValueError):
            left = None
        self._keep(credit=left)
        return {"credit": left}

    def forget_key(self) -> None:
        self.keys.forget()
        self.launcher.environ = self.keys.environ(self.base_environ)
        ai = self.kept.get("ai")
        if isinstance(ai, dict) and (ai.get("player") or {}).get("way") == "online":
            self._keep(ai=None)
        self._keep(credit=None)

    def online_models(self, again: bool = False) -> list[dict[str, Any]]:
        """OpenRouter's models that could play: they write text and hold a long turn. Asked once a day."""
        cache = self.data / "online_models.json"
        if not again:
            try:
                kept = json.loads(cache.read_text(encoding="utf-8"))
                if time.time() - kept["at"] < MODELS_KEPT_S and kept["from"] == self.openrouter:
                    return kept["models"]
            except (OSError, ValueError, KeyError, TypeError):
                pass
        try:
            data = self.fetch(f"{self.openrouter}/models", {})
            rows = data["data"]
        except (OSError, ValueError, KeyError, TypeError):
            raise AppError("OpenRouter did not answer", "Is this computer online?") from None
        models = []
        for m in rows:
            if not isinstance(m, dict) or not isinstance(m.get("id"), str):
                continue
            shape = m.get("architecture") if isinstance(m.get("architecture"), dict) else {}
            writes, room = shape.get("output_modalities") or ["text"], m.get("context_length")
            price = m.get("pricing") if isinstance(m.get("pricing"), dict) else {}
            try:
                cost_in, cost_out = float(price["prompt"]) * 1e6, float(price["completion"]) * 1e6
            except (KeyError, TypeError, ValueError):
                continue
            if "text" not in writes or not isinstance(room, int) or room < ONLINE_ROOM or cost_in < 0 or cost_out < 0:
                continue
            models.append({"id": m["id"], "name": str(m.get("name") or m["id"]), "price_in": round(cost_in, 6),
                           "price_out": round(cost_out, 6), "pictures": "image" in (shape.get("input_modalities") or []),
                           "per_100": round((TURN_IN * cost_in + TURN_OUT * cost_out) / 1e4, 6),
                           "pick": PICKS.index(m["id"]) if m["id"] in PICKS else None})
        models.sort(key=lambda m: (m["pick"] is None, m["pick"] or 0, m["name"].casefold()))
        cache.write_text(json.dumps({"at": time.time(), "from": self.openrouter, "models": models}, ensure_ascii=False),
                         encoding="utf-8")
        return models

    def try_out(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Start the practice turns for a model of one of the lists."""
        game = self.game()
        if game is None or not game.ok or not self._points_ready(game.sha1):
            raise AppError("First choose your game file", "The practice turns are played in your own copy of the game.")
        if body.get("way") == "online":
            if not self.keys.read():
                raise AppError("First give us your OpenRouter key")
            row = next((m for m in self.online_models() if m["id"] == body.get("id")), None)
            if row is None:
                raise AppError("Choose a model from the list")
            player = Player("online", self.openrouter, row["id"], row["name"], "OpenRouter", api_key_env=KEY_ENV,
                            pictures=row["pictures"], price_in=row["price_in"], price_out=row["price_out"])
            says = row["pictures"]
        else:
            found = self.found.get(str(body.get("id")))
            if found is None:
                raise AppError("This model is not in the list any more", "Press “Look again”.")
            busy = next((r for r in self.launcher.live_runs() if str(r.get("base_url")) == found.base_url), None)
            if busy:
                raise AppError("This program is busy with your game", "Stop that game first: one program can play one game.")
            player = Player("here", found.base_url, found.model, found.name, found.program, found.cloud,
                            pictures=found.pictures is not False)
            says = found.pictures
        with self.lock:
            if self.practice is not None and self.practice.state == "going":
                raise AppError("The practice turns are still going")
            out = self.data / "practice"
            out.mkdir(exist_ok=True)
            (out / practice_module.PREVIEW).unlink(missing_ok=True)  # never the last model's picture
            job = out / "job.json"
            job.write_text(json.dumps({"player": asdict(player), "rom": game.path, "states": str(self.states), "out": str(out),
                                       "says_pictures": says},
                                      ensure_ascii=False), encoding="utf-8")
            self._keep(ai={"player": asdict(player), "id": str(body.get("id")), "result": None})
            self.practice = Job([self.python, "-m", "harness.app.practice", str(job)], self.keys.environ(self.base_environ),
                                out / "practice.log", self._practised)
        return {}

    def _practised(self, job: Job) -> None:
        result = job.result.get("result") or {}
        ai = dict(self.kept.get("ai") or {})
        player = {**(ai.get("player") or {}), **{k: result[k] for k in ("pictures", "thinks", "thinking_style") if k in result}}
        self._keep(ai={**ai, "player": player, "result": result})

    def practice_picture(self) -> bytes | None:
        """The game's picture of the practice turn going on, while the practice turns go on."""
        if self.practice is None or self.practice.state != "going":
            return None
        try:
            return (self.data / "practice" / practice_module.PREVIEW).read_bytes()
        except OSError:
            return None

    def stop_trying(self) -> None:
        if self.practice is not None and self.practice.state == "going":
            self.practice.stop()
        self._keep(ai=None)

    # ------------------------------------------------------------------ play

    def play(self, body: Mapping[str, Any]) -> dict[str, Any]:
        game, player = self.game(), self._player()
        if game is None or not game.ok or not self._points_ready(game.sha1):
            raise AppError("First choose your game file")
        result = (self.kept.get("ai") or {}).get("result") or {}
        if player is None or not result.get("ok"):
            raise AppError("First choose an AI and try it out")
        if player.way == "online" and not self.keys.read():
            raise AppError("First give us your OpenRouter key")
        self._one_at_a_time()
        level, start = str(body.get("level") or DEFAULT), str(body.get("start") or "beginning")
        limit = body.get("limit", DEFAULT_LIMIT)
        if start not in STARTS or not _money(limit):
            raise AppError("Something on the page was not filled in", "Load the page again.", 400)
        monologue = _monologue_of(body)
        if monologue is None:
            raise AppError("Something on the page was not filled in", "Load the page again.", 400)
        path = self._config(player, level, start, monologue, float(limit), result.get("cost_a_turn"))
        self._keep(level=level, start=start, monologue=monologue, character=monologue != "off", limit=float(limit))
        self._launch(path, lambda: self.launcher.start({"config": path.name, "budget": BUDGET}), player)
        return {}

    def _one_at_a_time(self) -> None:
        if self.playing()["going"]:
            raise AppError("A game is going on already", "One game at a time. Watch it, and save and stop it there before you "
                           "start another one.")

    def _config(self, player: Player, level: str, start: str, monologue: str, limit: float, cost_a_turn: Any) -> Path:
        """The config of a game as chosen, checked and written."""
        if level not in RANK:
            raise AppError("Something on the page was not filled in", "Load the page again.", 400)
        if level == "own" and not player.pictures:
            raise AppError("This AI cannot see the picture", "On its own it would get nothing at all. Choose more help.")
        try:
            config = gameconfig.build(level, player, rom=Path(self.game().path), states=self.states, runs=self.runs,
                                      saves=self.data / "saves", start=start, monologue=monologue, limit=limit)
        except ConfigError as exc:
            self.say(f"app: the game's config does not load: {exc}")
            raise AppError("These choices do not go together", "Try another help level.") from None
        path = gameconfig.write(config, self.configs)
        write_record(path, player, level=level, start=start, character=monologue != "off", monologue=monologue,
                     cost_a_turn=cost_a_turn if _money(cost_a_turn) else None)
        return path

    def _launch(self, made: Path | None, start: Callable[[], dict[str, Any]], player: Player) -> None:
        """Start the run; ``made`` is the config written for it, taken away again when it cannot start."""
        try:
            self.launch = start()["id"]
        except LaunchError as exc:
            if made is not None:
                made.unlink(missing_ok=True)
                made.with_suffix(".json").unlink(missing_ok=True)
            self.say(f"app: not started: {exc}")
            if exc.status == 409 and player.way == "here":
                raise AppError("Another game is already using this AI", "Watch that one, or stop it before you start a new "
                               "game.") from None
            raise AppError("The game could not be started", "Try again. If it keeps happening, try another AI.") from None

    # ------------------------------------------------------------------ my games

    def list_games(self) -> list[dict[str, Any]]:
        live = {Path(r["run"]).name for r in self.launcher.live_runs() if r["how"] != "log moving, no --serve"}
        return [self.games.public(g, g.tip.name in live) for g in self.games.all()]

    def _ready_to_answer(self, player: Player) -> None:
        """The AI of a saved game is there; else say what to open."""
        if player.way == "online":
            if not self.keys.read():
                raise AppError("Your OpenRouter key is not here any more", "Give it again under “New game”, “Your AI”.")
            if not any(m["id"] == player.model for m in self.online_models()) \
                    and not any(m["id"] == player.model for m in self.online_models(again=True)):
                raise AppError(f"OpenRouter does not offer {player.name} any more", "Continue with a different AI.")
            return
        program = player.program or "the program it ran in"
        root = player.base_url.removesuffix("/v1")
        found = finder.look_at(root, next((name for p, name in self.places if root.endswith(f":{p}")), program))
        if any(f.model == player.model for f in found):
            return
        if found:
            raise AppError(f"{player.name} is not there", f"{found[0].program} is running, but with other models. Load "
                           f"{player.name} in it, then try again. Or continue with a different AI.")
        raise AppError(f"{program[:1].upper()}{program[1:]} is not running", f"Open it and load {player.name}, then try again. Or continue "
                       "with a different AI.")

    def continue_game(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Go on with a game from its newest save. ``other``: with the AI that was tried out last. ``level`` and
        ``monologue`` (or, from an older page, ``character``) may be given anew; ``more`` is what it may spend from now on
        (0: no limit)."""
        rom, game = self.game(), self.games.find(body.get("id"))
        if rom is None or not rom.ok or not self._points_ready(rom.sha1):
            raise AppError("First choose your game file", "It is not where it was. Choose it again under “New game”.")
        if game is None:
            raise AppError("This game is not there any more", "Load the page again.", 404)
        self._one_at_a_time()
        level, more = body.get("level"), body.get("more")
        given = "monologue" in body or "character" in body
        monologue = _monologue_of(body) if given else None
        if not (level is None or isinstance(level, str)) or (given and monologue is None) \
                or not (more is None or _money(more)):
            raise AppError("Something on the page was not filled in", "Load the page again.", 400)
        player, cost = game.player, game.cost_a_turn
        if body.get("other") is True:
            ai = self.kept.get("ai") or {}
            new = self._player()
            if new is None or not (ai.get("result") or {}).get("ok"):
                raise AppError("First choose an AI and try it out")
            player, cost = new, ai["result"].get("cost_a_turn")
        if player.way == "online" and more is None and (game.limit_reached or body.get("other") is True):
            raise AppError("How much may it still spend?", "Choose a new limit first.")
        self._ready_to_answer(player)
        limit = game.limit if more is None else 0.0 if more == 0 else round(game.spent + float(more), 4)
        changed = player != game.player or (level or game.level) != game.level \
            or (monologue is not None and monologue != game.monologue)
        made = None
        if changed:
            keep = game.monologue if game.monologue in MONOLOGUES else DEFAULT_MONOLOGUE  # a game from before the setting
            made = self._config(player, level or game.level or DEFAULT, game.start,
                                keep if monologue is None else monologue, limit, cost)
        else:
            run = replace(game.config.run, rom_path=rom.path, states_dir=str(self.states), runs_dir=str(self.runs),
                          saves_dir=str(self.data / "saves"), spend_limit_usd=limit if player.way == "online" else 0.0,
                          spend_limit_includes_earlier=player.way == "online" and limit > 0,
                          **({"price_in_per_m": player.price_in, "price_out_per_m": player.price_out}
                             if player.way == "online" and limit > 0 else {}))
            now = gameconfig.without_thinking(replace(game.config, run=run), player)
            if now != game.config or game.config_file is None:
                made = gameconfig.write(now, self.configs)
                write_record(made, player, level=game.level or DEFAULT, start=game.start, character=game.character,
                             monologue=game.monologue, cost_a_turn=cost)
        name = made.name if made is not None else game.config_file
        save = str(game.save.state.resolve().relative_to(self.runs.resolve()))
        self._launch(made, lambda: self.launcher.resume({"checkpoint": save, "config": name, "budget": BUDGET}), player)
        return {}

    def playing(self) -> dict[str, Any]:
        """The game this page started last, and whether any game is going on."""
        out: dict[str, Any] = {"going": any(r["how"] != "log moving, no --serve" for r in self.launcher.live_runs())}
        launch = self.launcher.launches.get(self.launch or "")
        if launch is not None:
            out["state"] = launch.status
            if launch.status == "failed":
                self.say(f"app: {launch.message} (log: {launch.log})")
                out["title"] = "The game stopped right after it began"
                out["text"] = ("The AI did not answer. Is its program still running?" if launch.exit_code == 5 else
                               "Something went wrong on our side. Try once more; if it happens again, try another AI.")
        return out

    # ------------------------------------------------------------------ the page

    def state(self) -> dict[str, Any]:
        """Everything the page needs to draw itself."""
        game = self.game()
        ai = self.kept.get("ai") if isinstance(self.kept.get("ai"), dict) else None
        player = self._player()
        practice = self.practice.public() if self.practice is not None and self.practice.state != "done" else None
        if practice is not None and practice["state"] == "failed":
            self.say(f"app: the practice turns broke off: {self.practice.error}")
        return {
            "ok": True,
            "game": None if game is None else {**{k: v for k, v in game.public().items() if k != "sha1"},
                                               "file": Path(game.path).name},
            "points": self.points_state(game),
            "ai": None if ai is None or player is None else {
                "id": ai.get("id"), "way": player.way, "name": player.name, "program": player.program, "cloud": player.cloud,
                "pictures": player.pictures, "result": ai.get("result")},
            "practice": practice,
            "key": self.keys.read() is not None,
            "credit": self.kept.get("credit"),
            "levels": [asdict(lv) for lv in sorted(LEVELS, key=lambda lv: RANK[lv.key])],  # least help first: each card adds to the one above
            "gets": [{"text": text, "from": rank, "more": more, "memory": text == MEMORY_GETS, "notepad": text == NOTEPAD_GETS}
                     for text, rank, more in GETS_MORE],
            "steps": list(STEP_NAMES), "tested": TESTED,
            "rank": RANK,
            "chosen": {"level": self.kept.get("level", DEFAULT), "start": self.kept.get("start", "beginning"),
                       "monologue": self._monologue_kept(), "limit": self.kept.get("limit", DEFAULT_LIMIT)},
            "limits": list(LIMITS),
            "playing": self.playing(),
        }

    def get(self, what: str) -> dict[str, Any]:
        if what == "state":
            return self.state()
        if what == "games":
            return {"ok": True, "games": self.list_games(), "playing": self.playing()}
        raise KeyError(what)

    def post(self, what: str, body: Mapping[str, Any]) -> dict[str, Any]:
        """One request of the page. ``KeyError``: no such request."""
        if what == "game/check":
            return {"ok": True, "game": self.choose_game(str(body.get("path") or ""))}
        if what == "game/dropped":
            return {"ok": True, "game": self.drop_game(str(body.get("name") or ""), body.get("size"))}
        if what == "game/browse":
            folder = body.get("folder")
            try:
                return {"ok": True, **gamefile.browse(folder if isinstance(folder, str) else None, self.roots)}
            except (PermissionError, FileNotFoundError) as exc:
                raise AppError("We cannot show that folder", str(exc), 403) from None
        if what == "points/make":
            self.make_points()
            return self.state()
        if what == "ai/look":
            return {"ok": True, "found": self.look()}
        if what == "ai/address":
            return {"ok": True, "found": self.add_address(body.get("address"))}
        if what == "ai/try":
            self.try_out(body)
            return self.state()
        if what == "ai/stop":
            self.stop_trying()
            return self.state()
        if what == "ai/more-room":
            self.more_room()
            return self.state()
        if what == "key/save":
            return {"ok": True, **self.save_key(body.get("key"))}
        if what == "key/forget":
            self.forget_key()
            return self.state()
        if what == "online/models":
            return {"ok": True, "models": self.online_models(body.get("again") is True)}
        if what == "play":
            self.play(body)
            return self.state()
        if what == "games/continue":
            self.continue_game(body)
            return self.state()
        raise KeyError(what)
