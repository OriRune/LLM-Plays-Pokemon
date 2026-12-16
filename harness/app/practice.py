"""The practice turns: can this model play, and how fast? (Run as ``python -m harness.app.practice JOB.json``.)

In order, each through the harness's own model client:

1. **Does it answer, and how is its thinking switched?** A small question with thinking off and on, each way the
   client knows (``reasoning_effort``; ``chat_template_kwargs``). A model that thinks although told not to gets room
   for it.
2. **Does it see the picture?** A number drawn on a picture; it has two tries.
3. **Does a long prompt arrive whole?** A secret word at the start of a text as long as the longest turns. Some
   programs cut what does not fit from the front without an error, and the rules of the game stand at the front. The
   tokens the server counted are checked too, for programs that cut from the middle.
4. **Ten turns of the real game** with full help, each from a different starting point: the room, a town, a talk,
   a choice, a battle, a menu. Counted: turns with a usable move. The first one is left out of the speed.

The speed is told as a range: over our own games the first ten turns of a game took about three quarters of the time a
turn takes later, and single games differ by a third either way.

Progress and the result go to standard output as JSON lines. A hosted model's practice has its own spending limit
(``PRACTICE_LIMIT``). Nothing is ever shown of the key.
"""
from __future__ import annotations

import base64
import contextlib
import io
import json
import random
import sys
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Mapping

from harness.app import gameconfig
from harness.app.gameconfig import Player
from harness.core.config import Config
from harness.core.interfaces import Scenario
from harness.core.model_client import ModelClient, ModelError, ModelResponse
from harness.core.spending import MeteredModel, SpendLimitReached, SpendMeter

PRACTICE_LIMIT = 0.25
"""Most dollars the practice turns of a hosted model may cost."""
TURNS: tuple[tuple[str, str], ...] = (
    ("s1_bedroom", "in the bedroom"),
    ("s2_pallet_outdoors", "outside, in the first town"),
    ("fx_dialog_open", "reading a sign"),
    ("fx_yes_no", "answering a question"),
    ("s3_lab_starter_chosen", "in the laboratory"),
    ("s4_lab_after_rival", "after the first battle"),
    ("fx_route1_overworld", "on the road"),
    ("fx_wild_battle_menu", "in a battle"),
    ("fx_battle_move_menu", "choosing a move"),
    ("fx_start_menu", "in the menu"),
)
LONG, MIDDLE = 25_000, 12_000
"""Tokens of the two long prompts: near the longest turns with full help, and a little over a usual one."""
WORDS_PER_TOKEN = 0.7
EARLY = 0.75
"""The first ten turns of a game take about this share of the time its later turns take (31 local games)."""
SLOWER, FASTER = 0.7, 1.4
WATCH_SPEED = 2.0
"""The game is shown at twice its own speed, so its frames take time too."""
GOOD, ENOUGH = 8, 5
"""Usable turns of ten: from ``GOOD`` it can play, from ``ENOUGH`` with a warning."""
STEPS = 4 + len(TURNS)
PREVIEW = "preview.png"
"""The game's picture of the practice turn going on, in the job's folder: the page shows it (before a turn, while the
model thinks; after it, with what it thought and what happened). ``picture`` in the progress counts the pictures."""
SAID_CHARS = 240

SECRET_WORDS = ("MARMALADE", "LANTERN", "BUTTERFLY", "TROMBONE", "PINEAPPLE", "SNOWFLAKE")
QUESTION = "A door is at (6,7). I stand at (6,10). How many steps up is the door? Answer with the number only."


@dataclass
class Problem:
    """Something that went wrong, in words a person can act on."""

    kind: str
    title: str
    text: str
    fix: str = ""


@dataclass
class Result:
    ok: bool = False
    title: str = ""
    problems: list[Problem] = field(default_factory=list)
    usable: int = 0
    played: int = 0
    pictures: bool = False
    thinks: str = "when_asked"
    thinking_style: str = "reasoning_effort"
    room: str = "whole"
    """``whole`` (the longest turns fit), ``tight`` (usual turns fit) or ``small``."""
    room_words: int | None = None
    more_room: bool = False
    """The program can give the model more room at the press of a button (Ollama)."""
    seconds_a_turn: float | None = None
    turns_an_hour: tuple[int, int] | None = None
    cost: float | None = None
    """Dollars the practice cost; None when the provider does not say."""
    cost_a_turn: float | None = None
    example: str = ""
    """What the model thought on one of the turns."""

    def public(self) -> dict[str, Any]:
        return asdict(self)


class Stop(Exception):
    """The practice ends here with this problem."""

    def __init__(self, problem: Problem):
        super().__init__(problem.title)
        self.problem = problem


# ------------------------------------------------------------------------------------------------ plain words


def explain(exc: ModelError, player: Player) -> Problem:
    """What a failed call means to a person and what to do about it."""
    online, who = player.way == "online", player.program or "the program"
    text = f"{exc.message} {exc.body}".lower()
    if isinstance(exc, SpendLimitReached):
        if "does not report" in exc.message:
            return Problem("no_cost", "We cannot count what this model costs",
                           "It does not say what a call costs, so we could not stop in time.", "Choose another model.")
        return Problem("expensive", "This model is expensive",
                       f"The practice turns alone would cost more than {PRACTICE_LIMIT * 100:.0f} cents, so we stopped.",
                       "Choose a cheaper model.")
    if exc.status in (401, 403) and online:
        return Problem("key", "OpenRouter did not accept your key", "It may be mistyped, switched off or deleted.",
                       "Paste the key again, or make a new one on openrouter.ai.")
    if exc.status == 402:
        return Problem("credit", "There is no credit left", "Your OpenRouter account cannot pay for this model.",
                       "Add credit on openrouter.ai, or choose a model on this computer.")
    if exc.status == 429:
        return Problem("busy", "The model is too busy right now", "Its provider asks us to wait.",
                       "Try again in a few minutes, or choose another model.")
    if exc.status == 404:
        return Problem("gone", "This model is not there any more", f"{'OpenRouter' if online else who} does not know it.",
                       "Look again and choose one from the list.")
    if any(w in text for w in ("out of memory", "insufficient memory", "more system memory", "failed to allocate")):
        return Problem("memory", "This model is too big for this computer", "There is not enough memory to load it.",
                       "Choose a smaller model, or close other programs and try again.")
    if exc.kind == "timeout":
        return Problem("slow", "The model took too long to answer", "We waited five minutes.",
                       "Try again: loading can be slow the first time. If it stays like this, choose a smaller model.")
    if exc.kind == "connection":
        return Problem("silent", "The model does not answer" if online else f"{who} does not answer",
                       "Is this computer online?" if online else "It was closed, or it stopped while loading the model.",
                       "Check it, then try again.")
    said = exc.message.split(": ", 1)[-1].strip()[:200]
    return Problem("refused", "The model could not answer", f"{'OpenRouter' if online else who} said: {said}",
                   "Try again, or choose another model.")


def _log(text: str) -> None:
    """A line for the practice log (standard error), for when a result needs explaining."""
    print(f"practice: {text}", file=sys.stderr, flush=True)


# ---------------------------------------------------------------------------------------------- the questions


def number_picture(number: int) -> bytes:
    """A picture of the game's size in the prompt with a large number on it."""
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (720, 480), (240, 236, 220))
    draw = ImageDraw.Draw(image)
    draw.rectangle((90, 110, 630, 370), fill=(32, 48, 88))
    draw.text((360, 240), str(number), fill=(255, 255, 255), font=ImageFont.load_default(size=190), anchor="mm")
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def long_text(tokens: int, secret: str) -> str:
    """About ``tokens`` tokens of plain sentences with the secret word in the first line."""
    lines = [f"The secret word is {secret}."]
    count = 10
    n = 0
    while count < tokens:
        n += 1
        lines.append(f"Line {n}: the grass is green and the road goes on to the next town.")
        count += 17 + len(str(n)) // 3
    lines.append("What was the secret word in the first line? Answer with that one word only.")
    return "\n".join(lines)


def _said(response: ModelResponse) -> str:
    return response.text.upper()


class Practice:
    """``client`` makes a model for a config; tests give a scripted one."""

    def __init__(self, player: Player, paths: Mapping[str, Path], tell: Callable[[dict[str, Any]], None],
                 client: Callable[[Config], Any] | None = None, rng: random.Random | None = None,
                 says_pictures: bool | None = None):
        self.player = player
        self.says_pictures = says_pictures
        """What the model's program said about pictures (None: it did not say). A yes earns more tries."""
        self.paths = dict(paths)
        self.tell = tell
        self.client = client or (lambda config: ModelClient(config.model))
        self.rng = rng or random.Random()
        self.result = Result()
        self.meter: SpendMeter | None = None
        self.calls = 0
        self.pictures = 0
        if player.way == "online":
            self.meter = SpendMeter(PRACTICE_LIMIT, price_in=player.price_in, price_out=player.price_out,
                                    say=lambda text: None)

    # ------------------------------------------------------------------ calls

    def config(self) -> Config:
        built = gameconfig.build("full", self.player, rom=self.paths["rom"], states=self.paths["states"],
                                 runs=self.paths["out"], saves=self.paths["out"] / "saves", monologue="off")
        # no personality: each practice turn is a game of its own, and would pay for a character sheet every time
        # nobody waits ten minutes for a server that went away here, and a turn writes no checkpoints it can go on from
        return replace(built, model=replace(built.model, outage_wait_s=0.0, connection_retries=1),
                       run=replace(built.run, max_idle_frames=0, event_checkpoints=False))

    def model(self, config: Config) -> Any:
        made = self.client(config)
        return MeteredModel(made, self.meter) if self.meter is not None else made

    def ask(self, content: Any, *, thinking: str = "off", max_tokens: int = 60) -> ModelResponse:
        self.calls += 1
        if self.player.thinks == "always":
            max_tokens = max(max_tokens, gameconfig.ALWAYS_THINKS_TOKENS)
            thinking = "off"
        return self.model(self.config()).complete([{"role": "user", "content": content}], seed=self.calls,
                                                  max_tokens=max_tokens, thinking=thinking)

    # ------------------------------------------------------------------ the checks

    def thinking(self) -> None:
        """Find the way thinking is switched off and on; the first call also loads the model."""
        fallback: Player | None = None
        first: ModelError | None = None
        for style in ("reasoning_effort", "chat_template_kwargs"):
            trying = replace(self.player, thinking_style=style, thinks="when_asked")
            self.player = trying
            try:
                off = self.ask(QUESTION, thinking="off", max_tokens=200)
            except SpendLimitReached:
                raise
            except ModelError as exc:
                first = first or exc
                if exc.kind != "http" or exc.status not in (400, 404, 422, 500, 501, 502):
                    raise
                if exc.status == 404 and "reason" not in exc.message.lower():
                    raise
                continue
            if off.thinking.strip():
                continue  # it thinks although told not to
            fallback = fallback or replace(trying, thinks="never")
            try:
                on = self.ask(QUESTION, thinking="medium", max_tokens=1000)
            except SpendLimitReached:
                raise
            except ModelError:
                continue
            if on.thinking.strip() or on.thinking_cut:
                return
        self.player = fallback or replace(self.player, thinks="always", thinking_style="none")
        if fallback is None:
            try:
                answer = self.ask(QUESTION)
            except ModelError as exc:
                raise (first if first is not None and not isinstance(exc, SpendLimitReached) else exc) from None
            if not answer.thinking.strip():
                self.player = replace(self.player, thinks="never", thinking_style="none")

    def picture(self) -> bool:
        tries = 3 if self.says_pictures else 2
        for n in range(1, tries + 1):
            number = self.rng.randint(100, 999)
            url = "data:image/png;base64," + base64.b64encode(number_picture(number)).decode("ascii")
            try:
                answer = self.ask([{"type": "text", "text": "Which number is in this picture? Answer with the number only."},
                                   {"type": "image_url", "image_url": {"url": url}}])
            except SpendLimitReached:
                raise
            except ModelError as exc:
                if exc.kind in ("timeout", "connection") or exc.status in (401, 402, 403, 429):
                    raise
                _log(f"picture test {n} of {tries}: the server refused it ({exc.kind} {exc.status}): {str(exc)[:200]}")
                if self.says_pictures and n < tries:
                    continue  # its program says it can see: one refusal may be passing
                return False  # a model without eyes is refused by its server
            _log(f"picture test {n} of {tries}: showed {number}, it answered {answer.text.strip()[:80]!r}")
            if str(number) in "".join(c for c in answer.text if c.isdigit()):
                return True
        return False

    def arrives(self, tokens: int) -> tuple[bool, int | None]:
        """Whether a text of that length arrives whole, and the tokens the server counted."""
        secret = self.rng.choice(SECRET_WORDS)
        try:
            answer = self.ask(long_text(tokens, secret))
        except SpendLimitReached:
            raise
        except ModelError as exc:
            if exc.kind == "http" and exc.status in (400, 413, 422, 500):  # "the prompt is longer than the context"
                return False, None
            if exc.kind == "timeout":
                raise Stop(Problem("slow", "The longest turns would take too long",
                                   "The model needed more than five minutes just to read one.",
                                   "Choose a smaller model.")) from None
            raise
        counted = answer.prompt_tokens
        whole = secret in _said(answer) and (counted is None or counted >= tokens * 0.75)
        return whole, counted

    def room(self) -> None:
        whole, counted = self.arrives(LONG)
        if whole:
            return
        ollama = self.player.program == "Ollama" and not self.player.cloud
        middle, counted_middle = self.arrives(MIDDLE)
        self.result.room = "tight" if middle else "small"
        known = self.holds()
        tokens = known or (MIDDLE if middle else counted_middle or counted)
        self.result.room_words = round(tokens * WORDS_PER_TOKEN / 500) * 500 or None if tokens else None
        self.result.more_room = ollama
        holds = (f"It can hold about {self.result.room_words:,} words at a time." if self.result.room_words
                 else "It cannot hold a long turn.")
        need = f"With full help, the longest turns need about {round(30_000 * WORDS_PER_TOKEN / 5000) * 5000:,}."
        fix = {
            "Ollama": "Press “Give it more room”. If it gets too slow then, choose a smaller model.",
            "LM Studio": "In LM Studio, open the model’s settings, set “Context Length” to 32768, load it again, then try again.",
            "llama.cpp": "Start llama.cpp with a context of 32768 (its option -c 32768), then try again.",
        }.get(self.player.program if not (self.player.cloud and self.player.program == "Ollama") else "",
              "Choose a model with a longer context (32,768 or more), or give it that in its own program.")
        if middle:
            self.result.problems.append(Problem(
                "tight", "It has little room", f"{holds} {need} Those few turns will fail.", fix))
        else:
            raise Stop(Problem("room", "This model has too little room", f"{holds} {need}", fix))

    def holds(self) -> int | None:
        """The room the program says the loaded model has (GET only)."""
        from harness.app.finder import get_json

        if self.player.way == "online":
            return None
        if self.player.program == "Ollama":
            try:
                rows = get_json(self.player.base_url.removesuffix("/v1") + "/api/ps").get("models") or []
            except (OSError, ValueError, AttributeError):
                return None
            sizes = [r.get("context_length") for r in rows if isinstance(r, dict) and self.player.model in (r.get("name"), r.get("model"))]
            return next((s for s in sizes if isinstance(s, int) and s > 0), None)
        asked = getattr(self.client(self.config()), "context_window", None)
        return asked() if callable(asked) else None

    # ------------------------------------------------------------------ the turns

    def turns(self, step: int) -> None:
        from harness.core.loop import run_trial
        from harness.core.runlog import RunLog, read_trial
        from harness.emu.bridge import MgbaBridge
        from harness.emu.watched import GBA_FRAME_RATE
        from harness.gen3.adapter import Gen3Adapter

        config = self.config()
        bridge = MgbaBridge(config.run.rom_path)
        adapter = Gen3Adapter(bridge, map_style=config.prompt.map_style, menu_choice=config.help.menu_choice,
                              choice_types=config.prompt.choice_types, naming=config.help.naming)
        log = RunLog(config)
        model = self.model(config)
        seconds: list[float] = []
        costs: list[float] = []
        failed: ModelError | None = None
        in_a_row = 0
        last: dict[str, str] = {}
        for n, (state, where) in enumerate(TURNS, 1):
            at = {"step": step + n - 1, "steps": STEPS, "turn": n, "turns": len(TURNS),
                  "text": f"Turn {n} of {len(TURNS)}, {where}"}
            # a save is a PNG of its screen; the last turn's words stay up while this one thinks
            self.tell({**at, **self._show(self.paths["states"] / f"{state}.state"), **last})
            trial = log.trial(n, seed=n, idle_frames=0)
            before_cost = self.meter.total if self.meter is not None else 0.0
            before = bridge.frame_count()
            scenario = Scenario("practice", "one practice turn", self.paths["states"] / f"{state}.state", None, 1)
            run_trial(config, adapter, model, trial, scenario, seed=n, idle_frames=0, rolling_checkpoint=False)
            frames = max(0, bridge.frame_count() - before)
            records = read_trial(trial.path).records
            self.result.played += 1
            record = records[0] if records else None
            usable = record is not None and not record.skipped
            shown = self._show(bridge.frame(), self._thought(record) if usable else "",
                               (record.feedback if usable else "") or ("" if usable else "No usable answer this turn."))
            self.tell({**at, **shown})
            last = {"last_thought": shown.get("thought", ""), "last_happened": shown.get("happened", "")} if shown else {}
            if usable:
                self.result.usable += 1
                self.result.example = self._thought(record) or self.result.example
                in_a_row = 0
            else:
                in_a_row += 1
                failed = self._failure(record) or failed
            if self.meter is not None:
                costs.append(self.meter.total - before_cost)
                if n < len(TURNS) and self.meter.blocked():
                    raise SpendLimitReached(self.meter.blocked() or "")
            if n > 1 and record is not None and record.latency_s:
                seconds.append(record.latency_s / EARLY + frames / GBA_FRAME_RATE / WATCH_SPEED)
            if in_a_row == 4 and not self.result.usable:
                break  # it is not going to start now
        if seconds:
            self.result.seconds_a_turn = round(sum(seconds) / len(seconds), 1)
            self.result.turns_an_hour = hourly(self.result.seconds_a_turn)
        if costs:
            self.result.cost_a_turn = sum(costs) / len(costs) / EARLY
        if failed is not None and self.result.usable < GOOD:
            self.result.problems.append(explain(failed, self.player))

    def _show(self, picture: Any, thought: str = "", happened: str = "") -> dict[str, Any]:
        """Write ``picture`` (an image, or a file PIL opens) as the preview; the progress fields that go with it. A
        picture that cannot be written is left out: the practice never stops for it."""
        from PIL import Image
        try:
            image = picture if isinstance(picture, Image.Image) else Image.open(picture)
            path = Path(self.paths["out"]) / PREVIEW  # KeyError: a caller with no folder of its own
            writing = path.with_name(PREVIEW + ".writing")
            image.convert("RGB").save(writing, format="PNG")
            writing.replace(path)
        except (OSError, ValueError, KeyError):
            return {}
        self.pictures += 1
        return {"picture": self.pictures, "thought": thought[:SAID_CHARS], "happened": happened[:SAID_CHARS]}

    @staticmethod
    def _thought(record: Any) -> str:
        try:
            said = json.loads(record.reply_raw or "")
        except ValueError:
            return ""
        return str(said.get("reasoning") or "")[:300] if isinstance(said, dict) else ""

    @staticmethod
    def _failure(record: Any) -> ModelError | None:
        """The server's failure behind a skipped turn, or None when the model answered something unusable."""
        for call in reversed((record.extra or {}).get("model_calls") or [] if record is not None else []):
            error = call.get("error") if isinstance(call, dict) else None
            if isinstance(error, dict) and error.get("kind"):
                return ModelError(str(error["kind"]), str(error.get("message") or ""), status=error.get("status"),
                                  body=str(error.get("body") or ""))
        return None

    # ------------------------------------------------------------------ all of it

    def run(self) -> Result:
        result = self.result
        try:
            self.tell({"step": 0, "steps": STEPS, "text": "Waking the model. The first time can take a few minutes."})
            self.thinking()
            self.tell({"step": 1, "steps": STEPS, "text": "Showing it a picture"})
            result.pictures = self.picture()
            if not result.pictures and self.says_pictures:
                result.problems.append(Problem(
                    "pictures", "It did not read our test picture",
                    "Its program says it can see pictures, but it did not read the number we showed it, so it will "
                    "play from text alone. That works, with a little less to go on.",
                    "Press “Try again” to test it once more."))
            self.player = replace(self.player, pictures=result.pictures)
            self.tell({"step": 2, "steps": STEPS, "text": "Giving it a very long text to read"})
            self.room()
            self.tell({"step": 3, "steps": STEPS, "text": "Opening the game"})
            self.turns(4)
            self.verdict()
        except Stop as stop:
            result.problems.insert(0, stop.problem)
        except ModelError as exc:
            result.problems.insert(0, explain(exc, self.player))
        result.ok = result.ok and not any(p.kind in ("expensive", "no_cost") for p in result.problems)
        result.title = result.title or (result.problems[0].title if result.problems else "This model cannot play")
        result.thinks, result.thinking_style = self.player.thinks, self.player.thinking_style
        if self.meter is not None:
            result.cost = round(self.meter.total, 6)
        return result

    def verdict(self) -> None:
        result = self.result
        if result.usable >= ENOUGH:
            result.ok = True
            result.title = "This one can play"
            if result.usable < GOOD:
                result.title = "It can play, but it stumbles"
                result.problems.append(Problem(
                    "stumbles", f"{result.played - result.usable} of {result.played} turns gave no usable move",
                    "Its answers were often not in the form the game needs. A lost turn does no harm; it only costs time.",
                    "A larger model usually does better."))
        elif not any(p.kind != "tight" for p in result.problems):
            result.problems.insert(0, Problem(
                "answers", "This model does not answer in a usable way",
                f"Only {result.usable} of {result.played} answers had a move in them.",
                "Choose another model. Larger ones usually manage."))
        else:
            result.problems.sort(key=lambda p: p.kind == "tight")


def hourly(seconds: float) -> tuple[int, int]:
    """Turns an hour as a rounded range."""
    def rounded(value: float) -> int:
        step = 100 if value >= 500 else 50 if value >= 150 else 10 if value >= 20 else 1
        return max(1, int(round(value / step)) * step)

    middle = 3600.0 / max(seconds, 0.1)
    low, high = rounded(middle * SLOWER), rounded(middle * FASTER)
    return low, max(high, low + 1)


def main(argv: list[str] | None = None) -> int:
    """``JOB.json``: ``{"player": {...}, "rom", "states", "out"}``."""
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: python -m harness.app.practice JOB.json", file=sys.stderr)
        return 2
    job = json.loads(Path(args[0]).read_text(encoding="utf-8"))
    stdout = sys.stdout

    def say(value: dict[str, Any]) -> None:
        print(json.dumps(value, ensure_ascii=False), file=stdout, flush=True)

    try:
        with contextlib.redirect_stdout(sys.stderr):
            practice = Practice(Player.of(job["player"]), {k: Path(job[k]) for k in ("rom", "states", "out")}, say,
                                says_pictures=job.get("says_pictures"))
            result = practice.run()
    except Exception as exc:  # noqa: BLE001 - the page shows it, whatever it is
        say({"error": f"{type(exc).__name__}: {exc}"})
        return 1
    say({"done": True, "result": result.public()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
