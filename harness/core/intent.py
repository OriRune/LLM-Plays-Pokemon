"""An intent that survives interruptions (WP8.37, the opt-in switch ``intent``, which needs ``knowledge_base``).

Goals are a list the model chooses from again on every turn. In the user's Qwen 4 35B game of Dec 6, 2026
(``runs/20261206-190256_*``) the operator hinted "you need to catch more pokemon!" at T8060; the model walked
north into Route 6 to catch on T8061 and T8062, and on T8063, the hint gone and nothing new on screen, reasoned
"I'm on Route 6 and need to get to Vermilion City west part to find the Gym" and walked 20 steps back. Over a
sample of free-field turns Qwen dropped a stated plan within three turns, with nothing new happening, on about
16% of them, and 12% of its go_to journeys turned back into the start map within three actions.

With the switch the reply may carry ``step``: one concrete thing the model is doing now for one of its goals,

    {"goal": 1, "do": "the concrete step", "until": "what will show it is done", "status": "new"}

``goal`` is the number of a goal under "Your goals", or a goal's text (a pinned goal or a side goal is named by
its text); ``status`` is ``new``, ``continue``, ``done``, ``blocked`` or ``drop``. A plain string is a new step
for goal 1. Nothing in it ever makes a reply invalid (``parse_step``): what cannot be used is left out and the
model is told why. A reflection may send it too.

The harness keeps one active step (``Step``) and shows it after the goals on every turn ("Your current step"),
with the turn it was set, its age, the goal it serves and its "done when". A battle, a menu, a dialog, a hint
ending or a change of place does not end it. After an interruption (``StepKeeper.observe``: the adapter's
episode, such as a battle, has ended; the text on screen has closed; an operator's hint is no longer shown)
the next prompt's line starts "Back to your step". It ends only when:

- the model sends it with status ``done``, ``blocked`` or ``drop`` (or sends a new step in its place);
- the goal it serves leaves the goals (taken off, set aside, made to wait; a rewording is followed), and the
  model is told so; a pinned goal's step ends when the operator takes the pin off and the model holds no copy;
- it has been shown on ``prompt.step_turns`` free turns (turns with no episode and no text on screen) with no
  change, and the next prompt says so once ("Your step from turn N has run 30 turns without being done ...").

The harness never decides that a step is done: there is no game knowledge here. It never touches a goal: a
pinned goal is never replaced or reordered by a step, nor any goal of the model's.

State lives in the knowledge base (``KnowledgeBase.step_state``, ``"step"`` in ``knowledge.json``), so it is
carried by every checkpoint and by a resume with memory, and dropped with ``--fresh-memory``. The core knows
no game: an episode and a dialog are the adapter's opaque ``Observation`` fields.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Mapping, Sequence

from harness.core.memory import KnowledgeBase, _cut, clean_goal, clean_line, match_goal, same_words

__all__ = [
    "ENDED",
    "STATUSES",
    "STEP_TITLE",
    "Step",
    "StepInput",
    "StepKeeper",
    "parse_step",
    "step_line",
]

STATUSES = ("new", "continue", "done", "blocked", "drop")
"""What a reply's ``step`` may say of the step."""
ENDED = ("done", "blocked", "drop")
"""Statuses that end the step."""

STEP_TITLE = "Your current step"
STEP_TOKENS = 40
"""``do`` and ``until`` are each cut past this many tokens (estimated), and the model is told."""
STEP_VERSION = 1

KEEP_LINE = 'Keep doing it, or send "step" with status done, blocked or drop.'
EXPIRED_LINE = ('Your step from turn {turn}, "{do}", has run {n} turns without being done; set a new one or say '
                'it is blocked.')

# Why the model is back to its step: the reasons, in plain words (the adapter's episode label is opaque).
BACK_EPISODE = "{episode} is over"
BACK_DIALOG = "the text on screen has closed"
BACK_HINT = "the hint from the person running this game has ended"


@dataclass(frozen=True)
class StepInput:
    """A reply's ``step`` as sent, read leniently. ``goal`` is a number (from 1, the goals as the prompt lists
    them), a text, or None (goal 1). ``status`` is one of ``STATUSES`` or None (not given: a ``do`` that differs
    from the current step's is a new step, the same is a continue)."""

    do: str | None = None
    until: str | None = None
    goal: int | str | None = None
    status: str | None = None
    raw: Any = None


def _text(value: Any) -> str | None:
    return (clean_line(value) or None) if isinstance(value, str) else None


def parse_step(raw: Any) -> tuple[StepInput | None, str | None]:
    """``(step, problem)`` for a reply's ``step``. Never an invalid reply: a string is a new step for goal 1;
    an object is read field by field (``goal`` a number, a number in text such as ``"goal 2"``, or a goal's
    text; ``status`` in any case); anything else is left out and ``problem`` says why."""
    if raw is None:
        return None, None
    if isinstance(raw, str):
        text = clean_line(raw)
        return (StepInput(do=text, raw=raw), None) if text else (None, None)
    if not isinstance(raw, dict):
        return None, f'"step" must be an object such as {{"goal": 1, "do": "...", "until": "...", "status": "new"}}, ' \
                     f"not {type(raw).__name__}, so it was left out"
    status = raw.get("status")
    word = status.strip().lower() if isinstance(status, str) else None
    problem = None
    if status is not None and word not in STATUSES:
        problem = (f'the status of your step must be one of {", ".join(STATUSES)}, not {status!r}, so it was read as '
                   'if none was given')
        word = None
    goal = raw.get("goal")
    if isinstance(goal, bool):
        goal = None
    elif isinstance(goal, int):
        goal = goal if goal >= 1 else None
    elif isinstance(goal, str):
        flat = clean_line(goal)
        digits = flat.casefold().removeprefix("goal").strip(" #.:")
        goal = int(digits) if digits.isdecimal() and int(digits) >= 1 else (flat or None)
    else:
        goal = None
    step = StepInput(do=_text(raw.get("do")), until=_text(raw.get("until")), goal=goal, status=word, raw=raw)
    if step.do is None and step.status is None and step.until is None and step.goal is None:
        return None, problem or 'your "step" had no "do", so it was left out'
    return step, problem


@dataclass(frozen=True)
class Step:
    """The active step. ``goal`` is the text of the goal it serves when it named one the model holds, ``kind``
    where that goal is (``goal``, ``side``, ``pinned``), or None and ``goal`` the model's own words when it
    named none it holds (such a step never ends for its goal). ``turn`` is the turn it was set on; ``shown``
    counts the free turns it has been shown on since (the expiry clock); ``by`` is ``reply`` or ``reflection``."""

    do: str
    turn: int
    until: str | None = None
    goal: str | None = None
    kind: str | None = None
    place: str | None = None
    shown: int = 0
    by: str = "reply"

    def to_json(self) -> dict[str, Any]:
        data: dict[str, Any] = {"do": self.do, "turn": self.turn, "shown": self.shown, "by": self.by}
        for key in ("until", "goal", "kind", "place"):
            if getattr(self, key) is not None:
                data[key] = getattr(self, key)
        return data

    @classmethod
    def from_json(cls, data: Any) -> "Step | None":
        if not isinstance(data, dict):
            return None
        do, turn, shown = data.get("do"), data.get("turn"), data.get("shown", 0)
        if not (isinstance(do, str) and clean_line(do) and isinstance(turn, int) and not isinstance(turn, bool)
                and isinstance(shown, int) and not isinstance(shown, bool)):
            return None
        kind = data.get("kind") if data.get("kind") in ("goal", "side", "pinned") else None
        return cls(clean_line(do), turn, _text(data.get("until")), _text(data.get("goal")), kind,
                   _text(data.get("place")), max(shown, 0), data.get("by") if data.get("by") == "reflection" else "reply")


def _age(turns: int) -> str:
    return "this turn" if turns <= 0 else ("1 turn ago" if turns == 1 else f"{turns} turns ago")


def _quoted(text: str) -> str:
    return clean_line(text).rstrip(" .")


def _goal_words(step: Step, kb: KnowledgeBase | None) -> str:
    """How the line names the goal the step serves: its number under "Your goals" when it is there."""
    if step.goal is None:
        return ""
    goals = list(kb.goals) if kb is not None else []
    if step.kind == "goal" and step.goal in goals:
        return f', for goal {goals.index(step.goal) + 1} "{_quoted(step.goal)}"'
    if step.kind == "side":
        return f', for your side goal "{_quoted(step.goal)}"'
    if step.kind == "pinned":
        return f', for the goal "{_quoted(step.goal)}" set by the person running this game'
    return f', for "{_quoted(step.goal)}"'


def step_line(step: Step, now: int, kb: KnowledgeBase | None = None, back: str | None = None,
              keep: bool = True) -> str:
    """The step as the prompt shows it. ``back`` (the reason) starts it with "Back to your step"; ``keep`` adds
    the sentence on how to end it (the turn prompt; a reflection shows the step without it)."""
    head = f"Back to your step, now that {back}" if back else "Your current step"
    text = f'{head} (set turn {step.turn}, {_age(now - step.turn)}{_goal_words(step, kb)}): "{_quoted(step.do)}".'
    if step.until:
        text += f' Done when: "{_quoted(step.until)}".'
    return f"{text} {KEEP_LINE}" if keep else text


@dataclass
class StepKeeper:
    """The loop's view of the step, stored in the knowledge base (``KnowledgeBase.step_state``) after every
    change. ``observe`` is called once per turn before the prompt, ``apply`` with each reply's or reflection's
    ``step``, ``reconcile`` after anything that may have changed the goals. Every method returns plain dicts
    for ``extra["step"]["changes"]`` and never raises on odd input."""

    kb: KnowledgeBase
    step_turns: int = 30
    step: Step | None = None
    back: str | None = None
    """The reason the next prompt says "Back to your step" (set by ``observe``, shown once)."""
    expired: dict[str, Any] | None = None
    """The step that ran out, for the one line the next prompt shows (``{"turn", "do", "n"}``)."""
    last: dict[str, Any] | None = None
    """The step that ended last, with how (``status``, ``reason``, ``ended``): for the log, and for a status
    sent after it ended."""
    away: dict[str, Any] = field(default_factory=lambda: {"episode": None, "dialog": False, "hints": []})
    """What took the screen at the last ``observe``: the episode label, whether text was on screen, the hints shown."""

    @classmethod
    def from_kb(cls, kb: KnowledgeBase, step_turns: int = 30) -> "StepKeeper":
        keeper = cls(kb, step_turns)
        data = kb.step_state
        if isinstance(data, dict):
            keeper.step = Step.from_json(data.get("active"))
            keeper.back = _text(data.get("back"))
            keeper.expired = data.get("expired") if isinstance(data.get("expired"), dict) else None
            keeper.last = data.get("last") if isinstance(data.get("last"), dict) else None
            away = data.get("away")
            if isinstance(away, dict):
                keeper.away = {"episode": _text(away.get("episode")), "dialog": bool(away.get("dialog")),
                               "hints": [str(h) for h in away.get("hints") or [] if isinstance(h, str)]}
        return keeper

    # ---- state ------------------------------------------------------------------------------

    def to_json(self) -> dict[str, Any] | None:
        if self.step is None and self.back is None and self.expired is None and self.last is None \
                and not any(self.away.values()):
            return None
        data: dict[str, Any] = {"v": STEP_VERSION, "away": dict(self.away)}
        if self.step is not None:
            data["active"] = self.step.to_json()
        for key in ("back", "expired", "last"):
            if getattr(self, key) is not None:
                data[key] = getattr(self, key)
        return data

    def _store(self) -> None:
        """Write the state into the knowledge base, and save it when it changed."""
        data = self.to_json()
        if data != self.kb.step_state:
            self.kb.step_state = data
            self.kb.save()

    def snapshot(self) -> tuple[Any, ...]:
        """What ``observe`` and ``prompt_text`` change, for ``restore`` (WP8.58)."""
        return (self.step, self.back, self.expired, self.last, dict(self.away))

    def restore(self, saved: tuple[Any, ...]) -> None:
        """Put back what ``snapshot`` took: a prompt the server never answered was not seen, so its free turn,
        its "Back to your step" line and its expiry line are not used up (as hints are not, WP8.58)."""
        self.step, self.back, self.expired, self.last, away = saved
        self.away = dict(away)
        self._store()

    def _end(self, turn: int, status: str, reason: str | None = None) -> dict[str, Any]:
        assert self.step is not None
        ended = {**self.step.to_json(), "status": status, "ended": turn, **({"reason": reason} if reason else {})}
        self.last = ended
        self.step = None
        self.back = None
        return {"kind": "ended", "turn": turn, "status": status, "step": ended, **({"reason": reason} if reason else {})}

    # ---- once per turn, before the prompt ---------------------------------------------------

    def observe(self, turn: int, *, episode: str | None, dialog: str | None, hints: Sequence[str] = (),
                free: bool | None = None) -> list[dict[str, Any]]:
        """Note what took the screen this turn (the adapter's ``episode``, the ``dialog`` on screen, the operator
        ``hints`` shown in this prompt) against the last turn, set "Back to your step" when something that had
        taken it is over, and count a free turn on the expiry clock: one the adapter says the player is ``free``
        on (``Observation.free``; a menu with no text, such as a trainer card, is not), or, when it does not say,
        one with no episode and no text on screen. A step that has been shown on ``step_turns`` free turns ends
        (``expired``), and this prompt says so once."""
        changes: list[dict[str, Any]] = []
        episode = _text(episode)
        on_screen = bool(dialog and dialog.strip())
        hints = [str(h) for h in hints]
        before = self.away
        reasons = []
        if before.get("episode") and before["episode"] != episode:
            reasons.append(BACK_EPISODE.format(episode=before["episode"]))
        elif before.get("dialog") and not on_screen and not episode:
            reasons.append(BACK_DIALOG)
        if any(h not in hints for h in before.get("hints") or []):
            reasons.append(BACK_HINT)
        self.away = {"episode": episode, "dialog": on_screen, "hints": hints}
        self.expired = None   # shown on one prompt only
        if self.step is not None and self.step.turn < turn:
            if episode or on_screen:
                self.back = None   # still away: the line comes once it is over
            elif reasons:
                self.back = reasons[0]
                changes.append({"kind": "back", "turn": turn, "reason": reasons[0]})
            if (free if free is not None else not episode and not on_screen):
                self.step = replace(self.step, shown=self.step.shown + 1)
                if self.step_turns and self.step.shown > self.step_turns:
                    self.expired = {"turn": self.step.turn, "do": self.step.do, "n": self.step_turns}
                    changes.append(self._end(turn, "expired", f"shown on {self.step_turns} free turns"))
        self._store()
        return changes

    def prompt_text(self, turn: int) -> str | None:
        """The step section's body for this turn's prompt (the step, "Back to your step", or the expiry line), or
        None when there is nothing to show. The "back" reason is used up here."""
        if self.expired is not None:
            return EXPIRED_LINE.format(turn=self.expired["turn"], do=_quoted(self.expired["do"]), n=self.expired["n"])
        if self.step is None:
            return None
        text = step_line(self.step, turn, self.kb, back=self.back)
        if self.back is not None:
            self.back = None
            self._store()
        return text

    def reflection_text(self, turn: int) -> str | None:
        """The step as a reflection shows it: no "back", no instructions, nothing used up."""
        return None if self.step is None else step_line(self.step, turn, self.kb, keep=False)

    # ---- goals --------------------------------------------------------------------------------

    def _resolve(self, goal: int | str | None) -> tuple[str | None, str | None]:
        """``(text, kind)`` of the goal a step names: a number is a goal under "Your goals"; None is goal 1 (or
        the first pinned goal while the model has none); a text is a goal, a side goal or a pinned goal it names
        (``match_goal``), else the model's words with no kind."""
        goals, side, pinned = list(self.kb.goals), list(self.kb.side_goals), list(self.kb.pinned)
        if goal is None:
            if goals:
                return goals[0], "goal"
            return (pinned[0], "pinned") if pinned else (None, None)
        if isinstance(goal, int):
            return (goals[goal - 1], "goal") if goal <= len(goals) else (None, None)
        text = clean_goal(goal)
        for kind, items in (("goal", goals), ("side", side), ("pinned", pinned)):
            i = match_goal(text, items)
            if i is not None:
                return items[i], kind
        return (text or None), None

    def reconcile(self, turn: int) -> tuple[list[dict[str, Any]], list[str]]:
        """Follow the goal of the active step through rewordings and moves between the lists; end the step when
        that goal is gone (taken off, set aside, waiting, unpinned). Returns ``(changes, notices)``."""
        if self.step is None or self.step.kind is None or self.step.goal is None:
            return [], []
        lists = (("goal", list(self.kb.goals)), ("side", list(self.kb.side_goals)), ("pinned", list(self.kb.pinned)))
        for kind, items in lists:
            if self.step.goal in items:
                if kind != self.step.kind:
                    self.step = replace(self.step, kind=kind)
                    self._store()
                return [], []
        for kind, items in lists:
            i = match_goal(self.step.goal, items)
            if i is not None:
                old = self.step.goal
                self.step = replace(self.step, goal=items[i], kind=kind)
                self._store()
                return [{"kind": "goal_followed", "turn": turn, "old": old, "new": items[i]}], []
        goal = self.step.goal
        change = self._end(turn, "ended", "goal_gone")
        self._store()
        return [change], [f'Your step "{_quoted(change["step"]["do"])}" ended: the goal it served, "{_quoted(goal)}", '
                          'is no longer one of your goals.']

    # ---- a reply's or a reflection's step -------------------------------------------------------

    def _continued_goal(self, goal: int | str, shown: Sequence[str] | None) -> tuple[str | None, str | None]:
        """``(text, kind)`` of the goal a ``continue`` names, or ``(None, None)`` to keep the step's own (WP8.58).
        A number is the goal as the prompt numbered it (``shown``: the goals before this reply's writes, which
        may have renumbered them), then that goal as held now; a goal no longer held keeps the step's own."""
        if isinstance(goal, int) and shown is not None:
            if goal > len(shown):
                return None, None
            text, kind = self._resolve(shown[goal - 1])
            return (text, kind) if kind is not None else (None, None)
        return self._resolve(goal)

    def apply(self, sent: StepInput | None, turn: int, place: str | None = None,
              by: str = "reply", shown_goals: Sequence[str] | None = None) -> tuple[list[dict[str, Any]], list[str]]:
        """Apply what a reply (``by`` ``reply``) or a reflection sent in ``step``. Returns ``(changes, notices)``;
        the step is stored. Then ``reconcile`` (a step for a goal the same reply took off ends at once), also when
        nothing was sent. ``shown_goals``: the goals as the prompt numbered them, before the reply's own writes;
        a ``continue`` reads its goal number against them, so a step stays with the goal it served when the same
        reply renumbered the goals (WP8.58)."""
        if sent is None:
            return self.reconcile(turn)
        changes: list[dict[str, Any]] = []
        notices: list[str] = []
        current = self.step
        status = sent.status
        do, do_cut = _cut(sent.do, STEP_TOKENS) if sent.do else (None, False)
        until, until_cut = _cut(sent.until, STEP_TOKENS) if sent.until else (None, False)
        if do_cut or until_cut:
            notices.append('What you wrote in "step" was too long and was cut short. Keep "do" and "until" short.')
        same = current is not None and do is not None and (same_words(do, current.do) or do.casefold() == current.do.casefold())
        if status is None or status == "continue":
            status = "continue" if (current is not None and (do is None or same)) else "new"
        if status == "new" and same:
            status = "continue"   # the same step sent again as new: kept, its clock not restarted
        if status in ENDED:
            if current is None:
                if self.last is not None and self.last.get("status") in ("expired", "ended"):
                    self.last = {**self.last, "status": status, "said": turn}
                    changes.append({"kind": "said", "turn": turn, "status": status, "step": self.last})
                else:
                    notices.append(f'You sent "step" with status {status}, but you had no current step.')
                    changes.append({"kind": "refused", "turn": turn, "status": status, "reason": "no_step"})
            else:   # the text sent with an end is the step it ends: a new step needs its own "new"
                changes.append(self._end(turn, status))
        elif status == "continue":
            if current is None:
                notices.append('You sent "step" to continue, but you had no current step: send it with status new.')
                changes.append({"kind": "refused", "turn": turn, "status": status, "reason": "no_step"})
            else:
                updates: dict[str, Any] = {}
                if until is not None and until != current.until:
                    updates["until"] = until
                if sent.goal is not None:
                    goal, kind = self._continued_goal(sent.goal, shown_goals)
                    if goal is not None and goal != current.goal:
                        updates.update(goal=goal, kind=kind)
                if updates:
                    self.step = replace(current, **updates)
                    changes.append({"kind": "updated", "turn": turn, "step": self.step.to_json(), "fields": sorted(updates)})
                else:
                    changes.append({"kind": "continued", "turn": turn})
        else:   # new
            if do is None:
                notices.append('A new "step" needs "do": what you are doing now. It was left out.')
                changes.append({"kind": "refused", "turn": turn, "status": status, "reason": "no_do"})
            else:
                if current is not None:
                    changes.append(self._end(turn, "replaced"))
                goal, kind = self._resolve(sent.goal)
                if isinstance(sent.goal, int) and goal is None:
                    notices.append(f'Your step names goal {sent.goal}, but you have no goal {sent.goal}; it was kept '
                                   'without a goal.')
                self.step = Step(do, turn, until, goal, kind, place, 0, by)
                self.back = None
                self.expired = None
                changes.append({"kind": "set", "turn": turn, "step": self.step.to_json()})
        self._store()
        more, said = self.reconcile(turn)
        return changes + more, notices + said

    # ---- the log ------------------------------------------------------------------------------

    def log(self, turn: int, shown: str | None = None) -> dict[str, Any]:
        """``extra["step"]`` before the reply: the active step, its age, its free-turn count and what this prompt
        showed (``shown``: the section's text, or None)."""
        info: dict[str, Any] = {"active": None if self.step is None else self.step.to_json(),
                                "age": None if self.step is None else turn - self.step.turn,
                                "shown": shown, "changes": []}
        if self.last is not None and self.last.get("ended") == turn:
            info["ended"] = self.last
        return info


def step_payload(keeper: StepKeeper | None) -> Mapping[str, Any] | None:
    """The active step for a watcher (a plain dict), or None."""
    if keeper is None or keeper.step is None:
        return None
    return keeper.step.to_json()
