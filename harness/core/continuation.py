"""What an ordinary resume leaves out, put back for a faithful continuation (WP5.11).

A trial resumed from a checkpoint starts with an empty turn history and a stuck detector whose counters stand at
zero (``loop._inherit_stuck`` takes only what had been met), so a fix that reacts to a stall, or reads recent turns,
is missing from its own test. ``tools/continue_from.py`` therefore starts a trial some turns before the decision it
tests, hands the logged replies back, and passes ``restorer(...)`` as ``ResumeFrom.restore``. Ordinary resumes pass
nothing and are unchanged.

Put back here, from the checkpoint's ``.loop.json`` and the log of the same trial up to the checkpoint:

* the stuck detector as it was saved (``StuckDetector.from_state``): windows, notices, levels, gaps;
* the turns a reflection recounts (``_remember_turn``), the goal menu's per-turn record and the goal review's stretch;
* the turn of the last reflection, the last one that worked, and how many there were;
* the turn of the last escalation of a series.

The history lines, the feedback and text of the last act and the walk reminder are rebuilt by the turns replayed from
the checkpoint when it is far enough back. When it is not, ``recent=True`` puts them back from the log, in the words
the log's code wrote. Not put back at all: a notice about the model's own writes and the entries it recalled (both last
one turn: only a start with no turn replayed lacks them), the last comment, the goals at the last escalation (only
``extra.escalation.kept_goals`` reads them), the adapter's act clock at each earlier turn (``person_check``) and a
conversation that was open when the checkpoint was written (its "same text as the last N times" is then not said).
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Sequence

from harness.core.memory import HistoryEntry
from harness.core.reply import actions_text, objects_in, presses_cut_text, recall_cut_text, skip_reason, skipped_turn_text
from harness.core.runlog import TurnRecord
from harness.core.stuck import StuckDetector

LOOP_SUFFIX = ".loop.json"


def restorer(checkpoint: Path, records: Sequence[TurnRecord], *, recent: bool = False) -> Callable[[Any], None]:
    """The function to give ``resume_run(..., restore=)``: ``checkpoint`` is the one the trial resumes from and
    ``records`` the logged turns of the trial that wrote it, up to it, oldest first. ``recent``: put the history
    lines and what the last act left back too (module docstring)."""
    sidecar = json.loads(checkpoint.with_name(checkpoint.name + LOOP_SUFFIX).read_text(encoding="utf-8"))
    turn = int(sidecar["turn"])
    kept = [r for r in records if r.turn <= turn]
    if kept and kept[-1].extra.get("reflection") is not None:
        raise ValueError(f"turn {turn} held a reflection that ran after the checkpoint was written: take another one")

    def restore(loop: Any) -> None:
        loop.detector = StuckDetector.from_state(loop.config.stuck, sidecar["stuck"])
        remember = bool(loop.config.help.reflection)
        for r in kept:
            if remember:   # without its milestones: clearing what they clear is already in the saved memory
                loop._remember_turn(replace(r, milestones_new=[]), r.extra.get("dialog_text"))
                loop._stretch["milestones"] += len(r.milestones_new)
            if r.extra.get("escalation"):
                loop._escalation_turn = r.turn
            menu = r.extra.get("goal_menu")
            if isinstance(menu, dict) and menu.get("offered"):
                loop._menu_turn = r.turn
            info = r.extra.get("reflection")
            if not isinstance(info, dict) or info.get("skipped"):
                continue
            loop.last_reflection_turn = r.turn
            if info.get("invalid_reason"):
                loop.result.reflection_failures += 1
                continue
            loop.result.reflections += 1
            loop._looked_back_turn = r.turn
            loop._stretch = {"turns_new": 0, "turns_counted": 0, "milestones": 0}
        if kept:
            loop._last_location = kept[-1].extra.get("location")
        if recent:
            for r in kept[-loop.history.length - loop.history.episode_length:]:
                _restore_act(loop, r)

    return restore


def _restore_act(loop: Any, r: TurnRecord) -> None:
    """What ``loop._turn`` leaves behind after the act of ``r``, as far as the record holds it."""
    episode = r.extra.get("episode")
    if r.extra.get("walk_reminder"):
        loop.walk_reminder._last = r.turn
    loop.last_skipped = r.skipped
    if r.skipped:
        reason, switches = r.invalid_reason or "no reply", loop._reply_switches()
        loop.history.add(HistoryEntry.skipped_turn(r.turn, skip_reason(reason, r.reply_raw, switches, r.thinking),
                                                   episode=episode))
        loop.feedback = skipped_turn_text(reason, reply=r.reply_raw, switches=switches, thinking=r.thinking)
        loop.seen_text, loop.last_actions = (), None
        return
    notes = SimpleNamespace(visit_note=r.extra.get("visit_note"), visit_note_replaces=None)
    shown = loop._with_blocked_note(r.feedback, r.extra.get("blocked_note"), notes)
    cut = r.extra.get("presses_cut")
    if cut:
        shown = f"{shown} {presses_cut_text(cut['asked'], cut['used'], cut.get('dropped'))}".strip()
    cut = r.extra.get("recall_cut")
    if cut:
        shown = f"{shown} {recall_cut_text(cut['sent'], cut['kept'])}".strip()
    seen = tuple(r.extra.get("seen_text") or ())
    loop.history.add(HistoryEntry(r.turn, tuple(r.actions), tuple(r.executed), r.stop_event, shown,
                                  seen_text=tuple(t for t in seen if t), episode=episode, reasoning=_reasoning(r.reply_raw)))
    loop.feedback, loop.seen_text = shown, seen
    loop.last_actions, loop.last_result = actions_text(r.actions), r.feedback
    loop.walk_reminder.played(r.stop_event)


def _reasoning(raw: str | None) -> str | None:
    for obj in objects_in(raw or ""):
        if isinstance(obj, dict) and obj.get("reasoning"):
            return str(obj["reasoning"])
    return None
