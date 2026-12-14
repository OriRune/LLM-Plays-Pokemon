"""Reading a trial's records, with no window (WP8.35): the pieces of the finished-trial viewer
(harness.live.viewer) that turn turns.jsonl records into what a person reads, kept here so the web
console (harness.web.console) can use them without pygame. harness.live.viewer imports them from here.
"""
from __future__ import annotations

import json
import re
import tomllib
from datetime import datetime
from pathlib import Path
from typing import Any

from harness.core.memory import Change
from harness.core.reply import actions_text
from harness.core.runlog import TurnRecord
from harness.live.state import MemChange

NONE_MARKER = "(none)"  # what the prompt prints for an empty section


def prompt_sections(prompt: str) -> dict[str, str]:
    """The ``## Title`` sections of the user part of a recorded prompt, by title."""
    text = prompt.split("=== USER ===", 1)[-1]
    parts = re.split(r"^## (.+)$", text, flags=re.M)
    return {parts[i].strip(): parts[i + 1].strip("\n") for i in range(1, len(parts) - 1, 2)}


class ViewError(Exception):
    """The folder cannot be viewed."""


def resolve_trial_dir(path: Path | str) -> Path:
    """A trial folder, given either the trial itself or a run folder holding trials."""
    path = Path(path)
    if not path.is_dir():
        raise ViewError(f"{path}: not a folder")
    if (path / "turns.jsonl").exists():
        return path
    trials = sorted(p for p in path.glob("trial_*") if (p / "turns.jsonl").exists())
    if len(trials) == 1:
        return trials[0]
    if trials:
        names = ", ".join(p.name for p in trials)
        raise ViewError(f"{path} holds several trials ({names}); name one of them")
    raise ViewError(f"{path}: no turns.jsonl here or in a trial_N folder")


def describe_actions(record: TurnRecord) -> str:
    return actions_text(record.actions)


def _reasoning(record: TurnRecord) -> str:
    try:
        data = json.loads(record.reply_raw)
        if isinstance(data, dict) and isinstance(data.get("reasoning"), str):
            return data["reasoning"]
    except ValueError:
        pass
    return record.reply_raw


def _comment(record: TurnRecord) -> str:
    """The comment the model made on this turn, as kept (after any cut), or "" (also for one that only
    repeated the previous turn's words: the log keeps it, the window shows it once; and for one that
    ``[character] min_gap`` held back, WP8.23, which the live window never showed)."""
    info = record.extra.get("comment")
    shown = isinstance(info, dict) and not info.get("repeated") and info.get("held") is None
    text = info.get("text") if shown else None
    return text if isinstance(text, str) else ""


def dialog_message(text: Any) -> str | None:
    """The message part of a recorded ``dialog_text``: the choice lines (``> X``, ``  X``) of a
    question left out. None for no text, for a menu (more than three choices, counted cell by cell: a
    menu shown as a grid has several on one line) or when nothing is left."""
    if not isinstance(text, str) or not text.strip():
        return None
    lines = text.split("\n")
    choice = [line.startswith("> ") or line.startswith("  ") for line in lines]
    cells = sum(len([c for c in re.split(r" {2,}|> ", line) if c.strip()]) for line, c in zip(lines, choice) if c)
    if cells > 3:
        return None
    return "\n".join(line for line, c in zip(lines, choice) if not c).strip("\n") or None


def turn_texts(records: list[TurnRecord], index: int) -> list[str]:
    """The boxes of one recorded turn, in order: the one on screen when it began, those that went by
    while its buttons were pressed, and the one it ended on (the next turn's ``dialog_text``)."""
    r = records[index]
    out: list[str] = []
    start = dialog_message(r.extra.get("dialog_text"))
    if start:
        out.append(start)
    out += [t for t in r.extra.get("seen_text") or [] if isinstance(t, str) and t.strip()]
    if index + 1 < len(records):
        end = dialog_message(records[index + 1].extra.get("dialog_text"))
        if end:
            out.append(end)
    return out


def _change_lines(changes: Any) -> list[str]:
    """Plain lines for the knowledge-base changes a record holds (``Change.to_json`` dicts)."""
    lines: list[str] = []
    for c in changes if isinstance(changes, list) else []:
        try:
            fields = {k: v for k, v in c.items() if k != "by"}
            lines.append(("operator " if c.get("by") == "operator" else "") + Change(**fields).line())
        except (TypeError, ValueError):
            lines.append(str(c))
    return lines


def record_changes(r: TurnRecord) -> list[MemChange]:
    """The memory writes a record holds, in the order they happened: the turn's own, then the look back after it."""
    out: list[MemChange] = []
    for source in (r.extra.get("knowledge"), r.extra.get("reflection")):
        if isinstance(source, dict):
            out += [c for c in (MemChange.from_json(x) for x in source.get("changes") or []) if c is not None]
    return out


def apply_change(goals: list[str], entries: dict[str, str], change: MemChange, side_goals: list[str] | None = None,
                 set_aside: list[dict] | None = None, pinned: list[str] | None = None) -> None:
    """Replay one write onto the memory (``goals``, ``entries`` by name, the ``side_goals``, the
    ``set_aside`` list of ``{"text", "turn"}`` and the operator's ``pinned`` goals)."""
    if change.kind == "pinned":
        if pinned is not None:
            pinned[:] = [str(g) for g in (change.new or [])]
    elif change.kind == "set_aside":
        if set_aside is not None:
            set_aside[:] = [dict(a) for a in (change.new or []) if isinstance(a, dict)]
    elif change.kind == "goals":
        goals[:] = [str(g) for g in (change.new or [])]
    elif change.kind == "side_goals":
        if side_goals is not None:
            side_goals[:] = [str(g) for g in (change.new or [])]
    elif change.kind in ("added", "replaced", "restored") and change.name is not None:
        entries[change.name] = "" if change.new is None else str(change.new)
    elif change.kind in ("deleted", "archived") and change.name is not None:
        entries.pop(change.name, None)



def record_calls(r: TurnRecord) -> list[dict[str, Any] | None]:
    """The model calls a turn made, as ``ModelStats.add_call`` keywords (None for a call that failed).

    A record keeps its totals and the earlier, rejected calls (``attempts``); the last call's own
    numbers are what is left of the totals."""
    calls = r.extra.get("model_calls")
    if not isinstance(calls, list) or not calls:
        if r.prompt_tokens is None and r.completion_tokens is None and r.latency_s is None:
            return []
        calls = [{}]
    out: list[dict[str, Any] | None] = []
    spent_in = sum(a.prompt_tokens or 0 for a in r.attempts)
    spent_out = sum(a.completion_tokens or 0 for a in r.attempts)
    spent_s = sum(a.latency_s or 0.0 for a in r.attempts)
    for i, call in enumerate(calls):
        call = call if isinstance(call, dict) else {}
        if "error" in call:
            out.append(None)
            continue
        if i < len(r.attempts):
            a = r.attempts[i]
            numbers = dict(prompt_tokens=a.prompt_tokens, completion_tokens=a.completion_tokens, latency_s=a.latency_s,
                           invalid_reason=a.invalid_reason, truncated=a.truncated)
        else:
            reason = r.invalid_reason if r.skipped and not str(r.invalid_reason or "").startswith("model_error") else None
            numbers = dict(
                prompt_tokens=None if r.prompt_tokens is None else r.prompt_tokens - spent_in,
                completion_tokens=None if r.completion_tokens is None else r.completion_tokens - spent_out,
                latency_s=None if r.latency_s is None else max(0.0, r.latency_s - spent_s),
                invalid_reason=reason, truncated=r.truncated)
        out.append({**numbers, "cached_tokens": call.get("cached_tokens"), "first_token_s": call.get("first_token_s"),
                    "timings": call.get("server_timings")})
    return out


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        with open(path, "rb") as fh:
            return tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _seconds_between(first: str, later: str) -> float | None:
    try:
        return (datetime.fromisoformat(later) - datetime.fromisoformat(first)).total_seconds()
    except ValueError:
        return None
