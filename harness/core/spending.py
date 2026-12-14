"""The spending limit of a run (``run.spend_limit_usd``, WP8.63): an online model must never cost more than
the person said.

``SpendMeter`` counts what every model call of the run cost (play, retries, reflections, the goal ladder and
menu, the story, recaps, the character sheet) and ``MeteredModel`` is the model the loop is given: it asks the
meter before each call and tells it the cost after. When the money spent plus the cost of the last call would
pass the limit, the next call is not made (``SpendLimitReached``, a ``ModelError`` of kind ``config``, so nothing
waits or retries) and the loop saves and stops at the turn boundary as the operator's ``quit`` does, with
``stopped_because`` in ``trial.json``, in the ``trial_end`` event and on the viewer's end banner. The last call's
cost is an estimate of the next one's, so the limit can be passed by at most one call.

What a call cost, in this order:

- the cost the server reports (``usage.cost``: OpenRouter does; a subscription CLI reports 0);
- else the configured prices (``run.price_in_per_m`` and ``price_out_per_m``, dollars per million tokens) times
  the tokens the server counted, or, for a call it did not count, an estimate from the text;
- else, when an earlier call did report a cost, the largest cost seen so far: a call whose thinking the harness cut
  short, or that broke off in the middle, ends before the server says what it cost but is billed all the same;
- else the run stops with "this provider does not report what a call costs": a limit nobody can count is no limit.

With ``run.spend_limit_includes_earlier`` the runs this one was resumed from count too (their ``spending.json``, or
what their logs say). The totals are kept in ``<run folder>/spending.json``, rewritten after every call; it is
written only in runs with a limit, and nothing else of a run changes."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from harness.core.config import Config
from harness.core.model_client import ModelError, ModelResponse, estimate_tokens

SPENDING_FILE = "spending.json"
_EPS = 1e-9

NO_COST_TEXT = ("This provider does not report what a call costs, so the spending limit of {limit} cannot be kept. "
                "Give the model's prices (run.price_in_per_m and run.price_out_per_m), or turn the limit off.")


class SpendLimitReached(ModelError):
    """The call was not made: it could pass the limit (or the limit cannot be counted)."""

    def __init__(self, message: str):
        super().__init__("config", message)


def dollars(value: float) -> str:
    """``$1``, ``$0.13``, ``$0.004``: short, and never ``$0.00`` for money that was spent."""
    if value == int(value):
        return f"${int(value)}"
    return f"${value:.2f}" if value >= 0.1 else f"${value:.2g}" if value >= 1e-4 else f"${value:.6f}"


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0 or value != value:
        return None
    return float(value)


def _prompt_tokens(messages: Sequence[Any]) -> int:
    """A rough count of a prompt's tokens from its text (a picture counts as 1,000)."""
    total = 0
    for message in messages:
        content = message.get("content") if isinstance(message, Mapping) else None
        parts = content if isinstance(content, (list, tuple)) else [{"type": "text", "text": content or ""}]
        for part in parts:
            if isinstance(part, Mapping) and isinstance(part.get("text"), str):
                total += estimate_tokens(part["text"])
            else:
                total += 1000
    return total


class SpendMeter:
    """What the run has spent. ``earlier`` is what the runs before it spent (0 unless they are to count)."""

    def __init__(self, limit: float, *, price_in: float = 0.0, price_out: float = 0.0, earlier: float = 0.0,
                 path: Path | None = None, say: Callable[[str], None] | None = None):
        self.limit = float(limit)
        self.price_in, self.price_out = float(price_in), float(price_out)
        self.earlier = float(earlier)
        self.path = path
        self.say = say or (lambda text: print(f"[harness] {text}", file=sys.stderr, flush=True))
        self.spent = 0.0
        self.calls = 0
        self.estimated_calls = 0
        self.last: float | None = None      # the last call's cost: the estimate of the next one's
        self.largest: float | None = None   # the largest cost a server reported
        self.stopped: str | None = None     # why no further call is made, in plain words
        self._uncounted = 0                 # cut calls before any cost was known, charged once one is
        self._told = False

    @property
    def total(self) -> float:
        return self.earlier + self.spent

    @property
    def has_price(self) -> bool:
        return self.price_in > 0 or self.price_out > 0

    def blocked(self) -> str | None:
        """Why the next call may not be made, or None. Once blocked it stays so."""
        if self.stopped is None and self.total + (self.last or 0.0) > self.limit + _EPS:
            self.stopped = (f"The spending limit of {dollars(self.limit)} is used up: this game has spent "
                            f"{dollars(self.total)}, and one more turn could go over it.")
            self._write()
        elif self.stopped is None and self.total >= self.limit - _EPS and self.total > 0:
            self.stopped = f"The spending limit of {dollars(self.limit)} is used up."
            self._write()
        return self.stopped

    def answered(self, messages: Sequence[Any], response: ModelResponse) -> None:
        """Count one answered call."""
        cost = _number(getattr(response, "cost_usd", None))
        if cost is not None:
            self.largest = cost if self.largest is None else max(self.largest, cost)
            if self._uncounted:
                self._charge(self._uncounted * self.largest, calls=0)
                self._uncounted = 0
            self._charge(cost)
            return
        if self.has_price:
            self._tell(f"this provider does not report what a call costs; counting it from the prices given "
                       f"(${self.price_in:g} and ${self.price_out:g} per million tokens in and out)")
            asked = response.prompt_tokens if response.prompt_tokens is not None else _prompt_tokens(messages)
            wrote = response.completion_tokens
            if wrote is None:
                wrote = (getattr(response, "thinking_tokens", None) or 0) + estimate_tokens(response.text or "")
            self._charge((asked * self.price_in + wrote * self.price_out) / 1e6, estimated=True)
            return
        if self.largest is not None:
            self._charge(self.largest, estimated=True)
            return
        if getattr(response, "thinking_cut", False):  # the harness hung up before the server could say
            self._uncounted += 1
            self.calls += 1
            self._write()
            return
        self.calls += 1
        self.stopped = NO_COST_TEXT.format(limit=dollars(self.limit))
        self._write()

    def failed(self, messages: Sequence[Any], error: ModelError) -> None:
        """Count a call that failed after the server had begun to work on it: it may be billed."""
        began = error.kind in ("timeout", "malformed") or (
            error.kind == "connection" and ("middle of the stream" in error.message or "stream ended" in error.message))
        if not began:
            return
        if self.has_price:
            self._charge(_prompt_tokens(messages) * self.price_in / 1e6, estimated=True)
        elif self.largest is not None:
            self._charge(self.largest, estimated=True)
        else:
            self._uncounted += 1

    def _charge(self, cost: float, *, calls: int = 1, estimated: bool = False) -> None:
        self.spent += cost
        self.calls += calls
        self.estimated_calls += bool(estimated)
        if calls:
            self.last = cost
        self._write()

    def _tell(self, text: str) -> None:
        if not self._told:
            self._told = True
            self.say(text)

    def state(self) -> dict[str, Any]:
        return {"limit_usd": self.limit, "spent_usd": round(self.spent, 8), "earlier_usd": round(self.earlier, 8),
                "calls": self.calls, "estimated_calls": self.estimated_calls, "stopped_because": self.stopped}

    def _write(self) -> None:
        if self.path is None:
            return
        tmp = self.path.with_name("." + self.path.name + ".writing")
        try:
            tmp.write_text(json.dumps(self.state(), indent=1) + "\n", encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError as exc:  # the count in memory still holds
            self._tell(f"could not write {self.path}: {exc}")


class MeteredModel:
    """``model`` with a meter: the same calls, each asked for and counted. Anything else is the model's own."""

    def __init__(self, model: Any, meter: SpendMeter):
        self.__dict__["model"] = model
        self.__dict__["spending"] = meter

    def complete(self, messages: Sequence[Any], **kwargs: Any) -> ModelResponse:
        meter: SpendMeter = self.spending
        why = meter.blocked()
        if why is not None:
            raise SpendLimitReached(why)
        try:
            response = self.model.complete(messages, **kwargs)
        except ModelError as exc:
            meter.failed(messages, exc)
            raise
        meter.answered(messages, response)
        return response

    def __getattr__(self, name: str) -> Any:
        return getattr(self.__dict__["model"], name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(self.__dict__["model"], name, value)  # ``on_delta`` belongs to the client


def metered(model: Any, config: Config, *, earlier: float = 0.0, path: Path | None = None,
            say: Callable[[str], None] | None = None) -> Any:
    """``model`` under the run's spending limit; ``model`` itself when the run has none."""
    run = config.run
    if run.spend_limit_usd <= 0:
        return model
    return MeteredModel(model, SpendMeter(run.spend_limit_usd, price_in=run.price_in_per_m, price_out=run.price_out_per_m,
                                          earlier=earlier, path=path, say=say))


# ------------------------------------------------------------------------------------- what earlier runs spent


def _costs(value: Any) -> float:
    """Every ``cost_usd`` in a logged record, wherever it stands."""
    if isinstance(value, dict):
        return sum((_number(v) or 0.0) if k == "cost_usd" else _costs(v) for k, v in value.items())
    if isinstance(value, list):
        return sum(_costs(v) for v in value)
    return 0.0


def run_spent(run_dir: Path) -> float:
    """What one run spent: its ``spending.json``, else the costs its logs hold (older logs leave out the story's
    and the goal menu's calls, so that is a lower bound)."""
    try:
        data = json.loads((Path(run_dir) / SPENDING_FILE).read_text(encoding="utf-8"))
        spent = _number(data.get("spent_usd"))
        if spent is not None:
            return spent
    except (OSError, ValueError, AttributeError):
        pass
    total = 0.0
    for name in ("turns.jsonl", "story.jsonl"):
        for log in sorted(Path(run_dir).glob(f"trial_*/{name}")):
            try:
                with open(log, encoding="utf-8") as fh:
                    for line in fh:
                        if "cost_usd" in line:
                            try:
                                total += _costs(json.loads(line))
                            except ValueError:
                                continue
            except OSError:
                continue
    return total


def earlier_spent(origin: Mapping[str, Any], runs_dir: Path) -> float:
    """What the run ``origin`` names (``saves.source_info``) and the runs it was resumed from spent, the turns played
    after the checkpoint included: the money is gone either way."""
    from harness.core.story import _resumed_from

    total, seen = 0.0, set()
    info: Mapping[str, Any] | None = origin
    while isinstance(info, Mapping) and info.get("run"):
        run = Path(runs_dir) / str(info["run"])
        if run.name in seen or not run.is_dir():
            break
        seen.add(run.name)
        total += run_spent(run)
        info = _resumed_from(run / str(info.get("trial") or "trial_1"))
    return total
