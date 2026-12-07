"""A trip to a place by ``go_to`` that survives interruptions (switch ``journey``, WP8.47).

Bench M2 (Dec 7, 2026): a trip through Mt. Moon needs 4 to 8 ``go_to`` sends, since an encounter comes every
10 to 25 steps, and at each re-decision the local Qwen 4 broke its plan: other stairs, a mid-trip area notice
and reflection that rewrote goal 1, a trip dropped one send from the goal. Replay probes showed that
descriptive text does not move that model, but a concrete line at the decision does.

``JourneyKeeper`` remembers one journey, from what the adapter says of each act's ``go_to``
(``ActResult.journey``, plain data: ``to`` the full name of the place meant, ``crossed`` an exit toward it was
crossed in this act, ``arrived``, ``failed``, ``left`` exits still to go, ``next`` the words of the next
step as the result said them). A journey opens when an act's ``go_to`` crossed at least one exit and neither
arrived nor failed. While it is open the loop asks the adapter's optional ``journey_from_here(to)`` at each
model turn's start, so the exits left and the next step are those from where the player stands (a model that
walked off by other means is told the truth). It ends on arrival (the adapter says so, or
``Observation.location`` is the place itself), no known way from here, a failed ``go_to``, a ``go_to`` to another place, a checkpoint load, or ``max_turns`` model turns
(``prompt.journey_turns``) without crossing an exit toward it. Skipped turns count as model turns; the
operator's presses do not.

While one is open the prompt shows ``line()`` right before the goals on every turn the player is free to walk,
also right after a turn that crossed toward it (the coordinator's decision of Dec 7, 2026: a standing line
anchors this model, WP6.9, and in the M2 failure the plan broke at T4985, right after such a crossing). The
harness never sends the ``go_to`` itself.

``quiet()`` is true while an exit toward it was crossed within the last ``quiet_turns`` model turns
(``stuck.journey_quiet_turns``): the loop then passes ``quiet=True`` to the stuck detector, which holds back
the area notice and the escalation (``harness.core.stuck``, "Quiet turns").

Everything is computed in every run (``extra["journey"]``); the switch decides only what is shown and
whether the detector is told. Generic: the core never reads a place name, only compares labels.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

__all__ = ["JOURNEY_TITLE", "Journey", "JourneyKeeper", "journey_line"]

JOURNEY_TITLE = "Where you are going"
"""The prompt section of the journey line (``help.journey``), right before the goals."""


def journey_line(to: str, turn: int, left: int | None, nxt: str | None) -> str:
    """The line shown while a journey is open and was interrupted."""
    bits = [f"go_to sent on turn {turn}"]
    if left is not None and left > 0:
        bits.append(f"{left} exit{'' if left == 1 else 's'} left")
    inner = ", ".join(bits)
    if nxt:
        inner += f"; next through {nxt}"
    quoted = to.replace('"', "'")
    return (f'You are on the way to {to} ({inner}). Send {{"go_to": "{quoted}"}} to go on, '
            f"or send something else to change plan.")


@dataclass
class Journey:
    to: str
    """The full name of the place, as the adapter resolved the ``go_to``."""
    turn: int
    """The turn of the ``go_to`` that opened the journey (its first crossing)."""
    crossed: int = 1
    """Exits crossed toward it so far."""
    left: int | None = None
    """Exits still to go after the last crossing (None: not known)."""
    next: str | None = None
    """The next step's words, as the last result said them ("Mt. Moon - B1F (north part)")."""
    last_cross: int = 0
    """The turn of the last crossing toward it."""
    since: int = 0
    """Model turns played since the last crossing toward it."""

    def to_json(self) -> dict[str, Any]:
        return {"to": self.to, "turn": self.turn, "crossed": self.crossed, "left": self.left, "next": self.next,
                "last_cross": self.last_cross, "since": self.since}

    @classmethod
    def from_json(cls, data: Any) -> "Journey | None":
        if not isinstance(data, dict) or not isinstance(data.get("to"), str) or not data["to"]:
            return None
        def num(key: str, default: int | None) -> int | None:
            v = data.get(key)
            return v if isinstance(v, int) and not isinstance(v, bool) else default
        nxt = data.get("next")
        return cls(to=data["to"], turn=num("turn", 0) or 0, crossed=num("crossed", 1) or 1, left=num("left", None),
                   next=nxt if isinstance(nxt, str) and nxt else None, last_cross=num("last_cross", 0) or 0,
                   since=max(0, num("since", 0) or 0))


class JourneyKeeper:
    """See the module docstring. One per trial."""

    def __init__(self, max_turns: int = 30, quiet_turns: int = 5) -> None:
        self.max_turns = max_turns
        self.quiet_turns = quiet_turns
        self.journey: Journey | None = None
        self.crossed_last = False
        """The last model turn crossed an exit toward the open journey (its result already says so)."""
        self.ended: str | None = None
        """How the journey ended at the start of this turn (``begin``), for the log; else None."""

    # --- the turn ---------------------------------------------------------

    def begin(self, location: str | None, here: Any = None) -> None:
        """At a model turn's start: the player standing in the place itself ends the journey. ``here`` is the
        adapter's ``journey_from_here(to)`` (None: not asked or not known): ``arrived`` ends it, a way no longer
        ``known`` ends it (a go_to would fail), else its ``left`` and ``next`` replace the last result's, so the
        line stays true after the player moved by other means."""
        self.ended = None
        j = self.journey
        if j is None:
            return
        if location is not None and location == j.to:
            self._end("arrived")
            return
        if isinstance(here, dict):
            if here.get("arrived"):
                self._end("arrived")
            elif here.get("known") is False:
                self._end("no_way")
            else:
                j.left, j.next = _left(here), _next(here)

    def quiet(self) -> bool:
        """An exit toward the open journey was crossed within the last ``quiet_turns`` model turns."""
        return self.journey is not None and self.journey.since < self.quiet_turns

    def shown_now(self, free: bool | None) -> bool:
        """Whether the line belongs in this turn's prompt: a journey is open and the player is free to walk
        (``Observation.free``; None, not known, counts as free). A turn right after a crossing shows it too."""
        return self.journey is not None and free is not False

    def line(self) -> str | None:
        j = self.journey
        return None if j is None else journey_line(j.to, j.turn, j.left, j.next)

    def after_turn(self, turn: int, info: Any = None) -> list[dict[str, Any]]:
        """After a model turn: ``info`` is the act's ``ActResult.journey`` (None when no ``go_to`` ran or the
        turn was skipped). Returns what changed, for the log."""
        changes: list[dict[str, Any]] = []
        crossed = False
        if isinstance(info, dict):
            to = info.get("to") if isinstance(info.get("to"), str) and info.get("to") else None
            failed, arrived = bool(info.get("failed")), bool(info.get("arrived"))
            j = self.journey
            if j is not None:
                if failed:
                    changes.append(self._end("failed"))
                elif to is not None and to != j.to:
                    changes.append(self._end("other_place"))
                elif to is not None and arrived:
                    changes.append(self._end("arrived"))
                elif to is not None and info.get("crossed"):
                    j.crossed += 1
                    j.left, j.next = _left(info), _next(info)
                    j.last_cross, j.since = turn, 0
                    crossed = True
                    changes.append({"change": "crossed", "to": j.to, "left": j.left})
            if self.journey is None and to is not None and info.get("crossed") and not arrived and not failed:
                self.journey = Journey(to=to, turn=turn, left=_left(info), next=_next(info), last_cross=turn)
                crossed = True
                changes.append({"change": "opened", "to": to, "left": self.journey.left})
        j = self.journey
        if j is not None and not crossed:
            j.since += 1
            if j.since >= self.max_turns:
                changes.append(self._end("timeout"))
        self.crossed_last = crossed
        return changes

    def clear(self, why: str) -> dict[str, Any] | None:
        """End the journey from outside (a checkpoint load). None when none was open."""
        self.crossed_last = False
        return self._end(why) if self.journey is not None else None

    def _end(self, why: str) -> dict[str, Any]:
        j = self.journey
        self.journey = None
        self.ended = why
        return {"change": "ended", "why": why, "to": None if j is None else j.to}

    # --- the log and the checkpoints ----------------------------------------

    def log(self) -> dict[str, Any]:
        """The journey as ``extra["journey"]`` begins (the loop adds ``shown``, ``quiet``, ``held_notice``)."""
        j = self.journey
        out: dict[str, Any] = {"open": j is not None}
        if j is not None:
            out.update(to=j.to, left=j.left, next=j.next, turn=j.turn, since=j.since, crossed=j.crossed)
        if self.ended:
            out["ended"] = self.ended
        return out

    def state(self) -> dict[str, Any] | None:
        """For ``.loop.json``: None when no journey is open (nothing is written then)."""
        if self.journey is None:
            return None
        return {"journey": self.journey.to_json(), "crossed_last": self.crossed_last}

    def load(self, data: Any) -> None:
        """Take a saved ``state()``; anything else leaves no journey open."""
        self.journey, self.crossed_last = None, False
        if isinstance(data, dict):
            self.journey = Journey.from_json(data.get("journey"))
            self.crossed_last = bool(data.get("crossed_last")) and self.journey is not None


def _left(info: dict[str, Any]) -> int | None:
    v = info.get("left")
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else None


def _next(info: dict[str, Any]) -> str | None:
    v = info.get("next")
    return v if isinstance(v, str) and v.strip() else None
