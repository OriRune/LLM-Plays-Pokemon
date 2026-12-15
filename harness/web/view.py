"""The display's view model (WP8.32): bus messages in, plain JSON out.

``ViewState`` follows one live run through the messages its bus sends (``harness.live.bus``): it hands
the loop's events to a ``LiveState`` (the watch window's own reducer, ``harness.live.state``) and keeps,
beside it, what the display needs and the window does not: the place panel (``hud``), the hints with
their turns left, the cost so far, the speech bubble with its dwell, milestone toasts, a one-line
thinking ticker, and whether a person is playing by hand.

``view(now)`` gives the whole page as sections of plain data (``SECTIONS``); the server sends the
sections that changed since the last send as a patch. Nothing here decides how anything looks: the page
draws what the sections say. All logic that chooses what to show is here, in tested Python.

Rules for the speech bubble (the design's "pace of thoughts"): a comment stays at least
``BUBBLE_MIN_S`` seconds; a newer one waits, and one that arrives while another waits replaces it (the
older unseen one is skipped, never queued behind). Without comments (no ``character`` or ``commentary``
switch, so no comment in this trial yet and no character sheet) the bubble shows the first sentence of
the reasoning instead, under the same dwell. While the bus replays what a late subscriber missed, the
bubble takes the newest at once and no toast is raised for old milestones.

Milestone cards and the milestones strip (WP8.44): a milestone in ``turn_end`` / ``manual_turn`` (``milestones_new``),
or a badge the ``hud`` shows newly won, becomes a card (``toast``: title, turn, place, the badge's picture) and an
entry of the ``milestones`` section, which also lists the milestones the trial started with (their turn and place
are filled in by the server from earlier checkpoints, ``earlier_wanted`` / ``set_earlier``). Old milestones the bus
replays to a late subscriber are listed, never carded. All from the run's events, never from the model's reply.

Comments for the page's own dwell (WP8.44): every bubble the view offers (a comment, or the reasoning's first
sentence in a trial without comments) is also kept in the ``comments`` section with a sequence number that never
restarts, so the page can queue them and hold each as long as its settings say (``display.js``); ``replay`` marks
the ones the bus replayed, which the page does not queue. The server's own ``now.bubble`` keeps its rule above.

Looking around (WP8.36): the ``cards`` section is the newest ``cards`` event (the run's info cards, with the turn
they were read before and whether they come from a look-around's copy of the game); the ``inspect`` section follows
``inspect_start`` / ``inspect_press`` / ``inspect_end`` (the presses so far, the screen text after the last one, and
the result of putting the game back, with which checks matched). ``control.looking`` is set from the moment the page
asks (``look_asked``) until the run says the look-around ended.

The Now column (the user's request of Dec 15, 2026: thinking that can be read): ``turns`` is the newest ``TURNS_KEEP``
entries of the thought log, newest first (comment, reasoning, actions, result, and the thinking whole up to
``THINKING_CHARS`` for the newest ``THINKING_TURNS`` entries that have any, only its length for older ones); ``thinking``
is the thinking of the call running now as it streams (its last ``THINKING_LIVE_CHARS``), None when nothing streams.
Both are bounded, so a patch never carries unbounded text.
"""
from __future__ import annotations

import json
import math
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from harness.core.interfaces import TeamMember
from harness.live.state import LiveState

BUBBLE_MIN_S = 6.0
"""How long a comment stays in the bubble before a newer one may replace it."""
TOAST_KEEP = 5
"""Milestone toasts kept in the view (the page shows each new one once)."""
TICKER_CHARS = 110
"""The thinking ticker: at most this much of the last line of the streamed thinking."""
REASONING_CHARS = 2000
"""The reasoning sent to the page, shown whole in the Now panel (which scrolls); a few replies run past 600."""
GONE_TEXT = "The run went away: its process ended or closed the bus without a report."

SECTIONS = ("link", "top", "control", "place", "goals", "now", "party", "story", "toast", "end", "cards", "inspect",
            "milestones", "comments", "turns", "thinking")
COMMENTS_KEEP = 20
"""Bubbles kept in the ``comments`` section for the page's queue."""
INSPECT_KEEP = 40
"""Presses of the current look-around kept in the view (WP8.36); the log has all of them."""
TURNS_KEEP = 12
"""Entries of the thought log (turns, looks back, turns played by hand) in the ``turns`` section, newest first."""
THINKING_TURNS = 3
"""Of those, the newest this many with thinking carry its text (``THINKING_CHARS`` at most); older ones only its length."""
THINKING_CHARS = 12000
"""A finished entry's thinking sent to the page: its first this many characters (the console has it all)."""
THINKING_LIVE_CHARS = 24000
"""The thinking being streamed now: its last this many characters (``cut`` says when more came before)."""
RESULT_CHARS = 1500
"""An entry's result line sent to the page."""

_SENTENCE = re.compile(r"(.+?[.!?])(\s|$)", re.S)


def clean(value: Any) -> Any:
    """``value`` with every float that JSON cannot carry (NaN, Infinity) replaced by None, bytes
    dropped, tuples as lists and keys as text."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k): clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    if isinstance(value, (bytes, bytearray, memoryview)):
        return None
    if value is None or isinstance(value, (str, int, bool)):
        return value
    return str(value)


def first_sentence(text: str, limit: int = 200) -> str:
    """The first sentence of ``text`` (up to ``limit`` characters, cut at a word with "…")."""
    text = " ".join(str(text or "").split())
    if not text:
        return ""
    m = _SENTENCE.match(text)
    out = m.group(1) if m else text
    if len(out) > limit:
        out = out[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return out


def milestone_title(name: str) -> str:
    """``boulder_badge`` as ``Boulder Badge``; a condition such as ``entered:MAP_X`` as it is."""
    if ":" in name:
        return name
    return " ".join(w.capitalize() for w in name.replace("_", " ").split())


def _iso_epoch(text: Any) -> float | None:
    if not isinstance(text, str) or not text:
        return None
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        return None


def _member(m: TeamMember, icons: dict[str, bytes]) -> dict[str, Any]:
    return {"name": m.name, "level": m.level, "hp": m.hp, "hp_max": m.hp_max, "status": list(m.status),
            "fainted": m.fainted, "icon": m.icon_key if m.icon_key and m.icon_key in icons else None}


class ViewState:
    """One live run as the display shows it. Not thread-safe: the server holds a lock around it.

    ``clock`` is a monotonic clock (dwell and status timers); ``wall`` the wall clock the page's
    timers count from (epoch seconds)."""

    def __init__(self, clock=time.monotonic, wall=time.time):
        self.clock, self.wall = clock, wall
        self.live = LiveState()
        self.link: dict[str, Any] = {"state": "waiting", "message": "Looking for a live run…", "run": None}
        self.run_dir: Path | None = None
        self.cwd: Path | None = None
        self.started_at: float | None = None  # the run's start (live.json), epoch seconds
        self.replaying = False
        self.where = ""
        self.frame: tuple[int, int, bytes] | None = None
        self.frame_seq = 0
        self.toast_seq = 0  # never restarts: a page open across runs shows each toast once
        self.comment_seq = 0  # likewise for the comments the page queues
        self._reset_trial()

    def _reset_trial(self) -> None:
        self.hud: dict[str, Any] | None = None
        self.hints: list[dict[str, Any]] = []
        self.hint_queued: str | None = None
        self.cost_usd: float | None = None
        self.calls = 0
        self.bubble: dict[str, Any] | None = None
        self.bubble_since: float | None = None
        self._pending: dict[str, Any] | None = None
        self.comments_seen = False
        self.toasts: list[dict[str, Any]] = []
        self.comments: list[dict[str, Any]] = []
        self.miles: list[dict[str, Any]] = []  # the milestones strip, oldest first
        self._badges_have: set[str] | None = None  # badge names the last hud showed as won (None: no hud yet)
        self.earlier_asked = False  # the server looked up the turns of the milestones the trial started with
        self.ticker = ""
        self.control = False  # a person is playing by hand (the display's "Take control: play")
        self.trial_started_at: float | None = None
        # looking around (WP8.36): the newest info cards, and the look-around in progress or just ended
        self.cards: dict[str, Any] | None = None
        self.look_wanted = False  # asked for (the run starts it at the next turn boundary)
        self.look: dict[str, Any] = {"active": False, "turn": None, "presses": [], "screen": None, "feedback": None,
                                     "result": None}

    # ------------------------------------------------------------------ attachment

    def _spending(self) -> dict[str, float] | None:
        """The run's spending limit and what the whole game has spent against it (its ``spending.json``, written by the
        meter, which counts every call: reflections and the rest too), or None for a run without a limit."""
        path = self.run_dir / "spending.json" if self.run_dir is not None else None
        try:
            stamp = path.stat().st_mtime_ns if path is not None else None
        except OSError:
            stamp = None
        if stamp is None:
            return None
        kept = getattr(self, "_spend_kept", None)
        if kept is None or kept[0] != (path, stamp):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                spent = float(data.get("spent_usd") or 0.0) + float(data.get("earlier_usd") or 0.0)
                limit = float(data.get("limit_usd") or 0.0)
                value = {"spent": spent, "limit": limit} if limit > 0 and math.isfinite(spent) else None
            except (OSError, ValueError, TypeError, AttributeError):
                value = None
            kept = self._spend_kept = ((path, stamp), value)
        return kept[1]

    def attached(self, run_dir: Path, started: Any = None, cwd: Path | None = None) -> None:
        """A bus subscription has begun (before its first message)."""
        self.live = LiveState()
        self._reset_trial()
        self.run_dir, self.cwd = Path(run_dir), cwd
        self.started_at = _iso_epoch(started)
        self.frame = None
        self.replaying = True
        self.link = {"state": "attached", "message": "", "run": Path(run_dir).name}

    def detached(self, message: str) -> None:
        """The subscription ended: the run's ``end`` arrived, or the stream stopped without one."""
        gone = self.live.report is None
        if gone:
            self.live.report = message
        self.link = {"state": "gone" if gone else "ended", "message": message, "run": self.link.get("run")}
        self.control = False
        self.look_wanted = False
        self.look = {**self.look, "active": False}
        self.replaying = False

    def waiting(self, message: str) -> None:
        """No live run to attach to (yet): ``message`` says why."""
        if self.link.get("state") == "attached":
            return
        if self.link.get("state") in ("ended", "gone"):
            self.link = {**self.link, "next": message}  # the end stays on show while the next run is looked for
            return
        self.link = {"state": "waiting", "message": message, "run": None}

    # -------------------------------------------------------------------- messages

    def handle(self, header: dict[str, Any], blob: bytes = b"", now: float | None = None) -> None:
        """One bus message (``harness.live.bus`` framing: the JSON header and its attachment)."""
        now = self.clock() if now is None else now
        kind = header.get("kind")
        if kind == "event":
            data = header.get("data")
            self.event(str(header.get("name")), data if isinstance(data, dict) else {}, now)
        elif kind == "frame":
            w, h = int(header.get("width") or 0), int(header.get("height") or 0)
            if w > 0 and h > 0 and len(blob) >= w * h * 3:
                self.frame = (w, h, bytes(blob[: w * h * 3]))
                self.frame_seq += 1
        elif kind == "delta":
            text = str(header.get("text") or "")
            part = str(header.get("part") or "text")
            self.live.apply_delta(part, text, now)
            if part == "thinking" and text:
                tail = (self.ticker + text)[-600:]
                last = [line for line in tail.splitlines() if line.strip()]
                self.ticker = " ".join(last[-1].split())[-TICKER_CHARS:] if last else ""
        elif kind == "hello":
            data = header.get("data") if isinstance(header.get("data"), dict) else {}
            self.live.apply_hello(data)
            self.where = str(data.get("where") or "")
        elif kind == "pacing":
            speed = header.get("speed")
            if isinstance(speed, (int, float)) and not isinstance(speed, bool) and math.isfinite(speed):
                self.live.speed = float(speed)
        elif kind == "end":
            self.live.report = str(header.get("report") or "")
            if self.live.ended is None:
                self.live.ended = "the run ended"
            self.control = False
        elif kind == "replay_done":
            self.replaying = False
            if self._pending is not None:
                self._show(self._pending, now)
        elif kind == "welcome":
            pass

    def event(self, name: str, d: dict[str, Any], now: float) -> None:
        if name == "trial_start":
            d = self._absolute(d)
            self._reset_trial()
            self.trial_started_at = self.wall() - (self.clock() - now)
        self.live.apply(name, d, now)
        handler = getattr(self, f"_on_{name}", None)
        if handler is not None:
            handler(d, now)

    def _absolute(self, d: dict[str, Any]) -> dict[str, Any]:
        """The run may name its operator folder relative to its own working folder."""
        folder = d.get("operator_dir")
        if isinstance(folder, str) and not os.path.isabs(folder) and self.cwd is not None:
            return {**d, "operator_dir": str(self.cwd / folder)}
        return d

    def _on_trial_start(self, d: dict[str, Any], now: float) -> None:
        for name in d.get("milestones") or []:
            self.miles.append({"name": str(name), "title": milestone_title(str(name)), "turn": None, "place": None,
                               "kind": "milestone", "icon": None, "earlier": True})

    def _on_turn_start(self, d: dict[str, Any], now: float) -> None:
        if "hud" in d:
            self._take_hud(d["hud"] if isinstance(d.get("hud"), dict) else None, d, now)
        hints = d.get("hints")
        self.hints = [h for h in hints if isinstance(h, dict)] if isinstance(hints, list) else []
        if not self.hints and d.get("hint"):
            self.hints = [{"text": str(d["hint"]), "nth": None, "of": None}]
        self.hint_queued = None
        self.ticker = ""
        if (self.live.knowledge or {}).get("character"):
            self.comments_seen = True

    def _on_turn_end(self, d: dict[str, Any], now: float) -> None:
        self._milestones(d, now)
        if isinstance(d.get("hud"), dict):
            self._take_hud(d["hud"], d, now)

    def _on_manual_turn(self, d: dict[str, Any], now: float) -> None:
        self._on_turn_end(d, now)

    def _on_model_call(self, d: dict[str, Any], now: float) -> None:
        self.ticker = ""

    def _on_reply(self, d: dict[str, Any], now: float) -> None:
        self.calls += 1
        cost = d.get("cost_usd")
        if isinstance(cost, (int, float)) and not isinstance(cost, bool) and math.isfinite(cost):
            self.cost_usd = (self.cost_usd or 0.0) + float(cost)
        if d.get("invalid_reason"):
            return
        comment = str(d.get("comment") or "").strip()
        turn = d.get("turn")
        if comment:
            self.comments_seen = True
            self._offer({"text": comment, "kind": "comment", "turn": turn}, now)
        elif not self.comments_seen:
            sentence = first_sentence(str(d.get("reasoning") or ""))
            if sentence:
                self._offer({"text": sentence, "kind": "reasoning", "turn": turn}, now)

    def _on_character(self, d: dict[str, Any], now: float) -> None:
        self.comments_seen = True

    def _on_operator(self, d: dict[str, Any], now: float) -> None:
        if d.get("kind") == "hint" and not d.get("refused"):
            self.hint_queued = str(d.get("text") or "") or None

    def _on_trial_end(self, d: dict[str, Any], now: float) -> None:
        self.control = False
        self.look_wanted = False
        self.look = {**self.look, "active": False}

    def _on_paused(self, d: dict[str, Any], now: float) -> None:
        if not d.get("paused") and d.get("why") == "resume":
            self.control = False

    # --------------------------------------------------------------- looking around

    def _on_cards(self, d: dict[str, Any], now: float) -> None:
        cards = d.get("cards")
        self.cards = {"turn": d.get("turn"), "time": d.get("time"), "sandbox": bool(d.get("sandbox")),
                      "error": d.get("error"), "cards": [c for c in cards if isinstance(c, dict)] if isinstance(cards, list) else []}

    def _on_inspect_start(self, d: dict[str, Any], now: float) -> None:
        self.look_wanted = False
        self.control = False
        self.look = {"active": True, "turn": d.get("turn"), "presses": [], "screen": None, "feedback": None, "result": None}

    def _on_inspect_press(self, d: dict[str, Any], now: float) -> None:
        if not self.look.get("active"):
            self._on_inspect_start(d, now)  # joined mid-way (a late subscriber whose buffer starts after the start)
        presses = self.look["presses"] + [{"n": d.get("n"), "button": d.get("button"), "feedback": d.get("feedback")}]
        self.look = {**self.look, "presses": presses[-INSPECT_KEEP:], "count": d.get("n"),
                     "screen": d.get("screen"), "feedback": d.get("feedback"), "mode": d.get("mode"),
                     "location": d.get("location")}

    def _on_inspect_end(self, d: dict[str, Any], now: float) -> None:
        self.look_wanted = False
        check = d.get("check") if isinstance(d.get("check"), dict) else {}
        checks = check.get("checks") if isinstance(check.get("checks"), dict) else {}
        self.look = {**self.look, "active": False,
                     "result": {"restored": bool(d.get("restored")), "why": d.get("why"),
                                "presses": list(d.get("presses") or []), "turn": d.get("turn"),
                                "checks": {k: bool(v.get("same")) for k, v in checks.items() if isinstance(v, dict)},
                                "error": check.get("error")}}

    def look_asked(self) -> None:
        """The page asked to look around (the run starts it at the next turn boundary)."""
        self.look_wanted = True
        self.control = False

    def look_done_asked(self) -> None:
        self.look_wanted = False

    def _place_of(self, d: dict[str, Any]) -> str | None:
        hud = d.get("hud") if isinstance(d.get("hud"), dict) else self.hud
        place = (hud or {}).get("place") or self.live.location
        return str(place) if place else None

    def _badge_icon(self, hud: dict[str, Any] | None, title: str) -> str | None:
        for b in (hud or {}).get("badges") or []:
            if isinstance(b, dict) and str(b.get("name") or "").lower() == title.lower():
                key = b.get("icon_key")
                return key if isinstance(key, str) and key in self.live.icons else None
        return None

    def _latch(self, name: str, title: str, kind: str, turn: Any, place: str | None, icon: str | None) -> None:
        """One milestone or badge reached in this trial: into the strip, and a card unless it is replayed history."""
        turn = turn if isinstance(turn, int) and not isinstance(turn, bool) else None
        self.miles.append({"name": name, "title": title, "turn": turn, "place": place, "kind": kind, "icon": icon,
                           "earlier": False})
        if self.replaying:
            return
        self.toast_seq += 1
        text = " · ".join(x for x in (f"turn {turn:,}" if turn is not None else "", place or "") if x)
        self.toasts.append({"seq": self.toast_seq, "title": title, "text": text, "kind": kind, "turn": turn,
                            "place": place, "icon": icon})
        del self.toasts[:-TOAST_KEEP]

    def _milestones(self, d: dict[str, Any], now: float) -> None:
        """The milestones of a ``turn_end``: each new one latched (a card and an entry); any other the event lists as
        reached that the strip lacks (reached before the bus's replay buffer) listed, its turn looked up later. A name
        is listed once, and a milestone whose title is a badge already seen won on the hud is not listed again."""
        hud = d.get("hud") if isinstance(d.get("hud"), dict) else self.hud
        known = {m["name"] for m in self.miles}
        titles = {m["title"].lower() for m in self.miles}
        for name in d.get("milestones_new") or []:
            name = str(name)
            title = milestone_title(name)
            if name in known or title.lower() in titles:
                continue
            known.add(name)
            titles.add(title.lower())
            icon = self._badge_icon(hud, title)
            self._latch(name, title, "badge" if icon or name.endswith("_badge") else "milestone", d.get("turn"),
                        self._place_of(d), icon)
        for name in d.get("milestones") or []:
            name = str(name)
            title = milestone_title(name)
            if name in known or title.lower() in titles:
                continue
            known.add(name)
            titles.add(title.lower())
            self.miles.append({"name": name, "title": title, "turn": None, "place": None,
                               "kind": "milestone", "icon": None, "earlier": True})
            self.earlier_asked = False

    def _take_hud(self, hud: dict[str, Any] | None, d: dict[str, Any], now: float) -> None:
        """A new hud: a badge it shows won that the last one did not is a badge card (unless a milestone of the same
        name made one)."""
        self.hud = hud
        if hud is None:
            return
        have = {str(b.get("name") or "") for b in hud.get("badges") or [] if isinstance(b, dict) and b.get("have")}
        before, self._badges_have = self._badges_have, have
        if before is None:
            return
        titles = {m["title"].lower() for m in self.miles}
        for name in sorted(have - before):
            if name and name.lower() not in titles:
                self._latch(f"badge:{name}", name, "badge", d.get("turn"), self._place_of(d), self._badge_icon(hud, name))

    def earlier_wanted(self) -> tuple[Path, list[str]] | None:
        """The trial folder and the names of the milestones it started with, once, for the server to look up."""
        folder = self.live.operator_dir
        names = [m["name"] for m in self.miles if m["earlier"] and m["turn"] is None]
        if self.earlier_asked or not folder or not names:
            return None
        self.earlier_asked = True
        return Path(folder).parent, names

    def set_earlier(self, found: dict[str, dict[str, Any]]) -> None:
        """The turns and places ``storybook.earlier_milestones`` found for the milestones the trial started with."""
        for m in self.miles:
            info = found.get(m["name"])
            if m["earlier"] and info:
                m["turn"], m["place"] = info.get("turn"), info.get("place")

    # ------------------------------------------------------------------- the bubble

    def _offer(self, item: dict[str, Any], now: float) -> None:
        self._queue_comment(item)
        if self.replaying or self.bubble is None or self.bubble_since is None or now - self.bubble_since >= BUBBLE_MIN_S:
            self._show(item, now)
        else:
            self._pending = item  # the newest waits; an older one waiting is skipped

    def _queue_comment(self, item: dict[str, Any]) -> None:
        self.comment_seq += 1
        self.comments.append({**item, "seq": self.comment_seq, "replay": self.replaying})
        del self.comments[:-COMMENTS_KEEP]

    def _show(self, item: dict[str, Any], now: float) -> None:
        self.bubble, self.bubble_since, self._pending = item, now, None

    def tick(self, now: float | None = None) -> None:
        """Let a waiting comment in once the shown one has had its time; refresh the clock."""
        now = self.clock() if now is None else now
        self.live.tick(now)
        if self._pending is not None and (self.bubble_since is None or now - self.bubble_since >= BUBBLE_MIN_S):
            self._show(self._pending, now)

    # ------------------------------------------------------------------------ view

    def _wall_of(self, mono: float | None, now: float) -> float | None:
        return None if mono is None else self.wall() - (now - mono)

    def view(self, now: float | None = None) -> dict[str, Any]:
        """The whole page as plain data, one entry per ``SECTIONS`` name."""
        now = self.clock() if now is None else now
        live = self.live
        knowledge = live.knowledge or {}
        thinking = live.status_kind == "thinking" and live.ended is None
        tips_now = [str(t.get("text") or "") for t in live.tips if t.get("shown_now") and t.get("on", True)]
        hint = None
        if self.hints:
            first = self.hints[-1]
            nth, of = first.get("nth"), first.get("of")
            left = of - nth if isinstance(nth, int) and isinstance(of, int) else None
            hint = {"text": " ".join(str(h.get("text") or "") for h in self.hints), "left": left, "queued": False}
        elif self.hint_queued:
            hint = {"text": self.hint_queued, "left": None, "queued": True}
        story = live.story
        latest = story[-1] if story else None
        banner = live.end_banner
        end = None
        if banner is not None or live.report is not None or self.link.get("state") in ("ended", "gone"):
            head, text, ok = banner if banner is not None else ("RUN ENDED", "", False)
            text = text.replace(" This window can be closed.", "").strip()
            end = {"head": head, "text": text or (self.link.get("message") or ""), "ok": bool(ok),
                   "gone": self.link.get("state") == "gone"}
        hud = self.hud or {}
        badges = []
        for b in hud.get("badges") or []:
            if isinstance(b, dict):
                key = b.get("icon_key")
                badges.append({"name": str(b.get("name") or ""), "have": bool(b.get("have")),
                               "icon": key if isinstance(key, str) and key in live.icons else None})
        out = {
            "link": dict(self.link),
            "top": {
                "model": live.model, "where": self.where, "scenario": live.scenario, "preset": live.preset,
                "trial": live.trial, "turn": live.turn, "budget": live.budget, "speed": live.speed,
                "started_at": self.started_at or self.trial_started_at, "cost_usd": self.cost_usd, "calls": self.calls,
                "spend": self._spending(),
            },
            "control": {
                "paused": bool(live.paused or live.blocked), "held": bool(live.blocked), "stepping": bool(live.stepping),
                "playing": bool(self.control), "can_send": bool(live.operator_dir) and live.ended is None,
                "notice": live.current_save_notice(now) or "",
                "looking": bool(self.look.get("active") or self.look_wanted), "look_live": bool(self.look.get("active")),
            },
            "place": {
                "place": str(hud.get("place") or live.location or ""),
                "badges": badges,
                "counters": [{"label": str(c.get("label") or ""), "text": str(c.get("text") or "")}
                             for c in hud.get("counters") or [] if isinstance(c, dict)],
                "mode": live.mode,
            },
            "goals": {
                "pinned": [str(g) for g in knowledge.get("pinned") or []],
                "goals": list(live.goals),
                "side_goals": list(live.side_goals),
                "hint": hint,
                "tips": tips_now,
                "knowledge": live.knowledge is not None,
            },
            "now": {
                "turn": live.turn,
                "bubble": dict(self.bubble) if self.bubble else None,
                "reasoning": live.reasoning[:REASONING_CHARS],
                "actions": live.actions,
                "result": live.feedback or "",
                "thinking": thinking,
                "status": live.status,
                "status_kind": live.status_kind,
                "status_since": self._wall_of(live.status_since, now) if thinking else None,
                "ticker": self.ticker if thinking else "",
                "invalid": live.invalid_reason,
            },
            "party": {
                "team": [_member(m, live.icons) for m in live.team or ()],
                "foe": [_member(m, live.icons) for m in live.opposing or ()],
            },
            "story": {
                "count": len(story),
                "latest": None if latest is None else {"first_turn": latest.first_turn, "last_turn": latest.last_turn,
                                                       "places": list(latest.places), "text": latest.text},
            },
            "toast": list(self.toasts),
            "end": end,
            "cards": dict(self.cards) if self.cards is not None else None,
            "inspect": {**self.look, "wanted": self.look_wanted},
            "milestones": [dict(m) for m in self.miles],
            "comments": [dict(c) for c in self.comments],
            "turns": self._turns(),
            "thinking": self._thinking_now(thinking),
        }
        return clean(out)

    # ---------------------------------------------------------- the turns and the thinking (the Now column)

    def _turns(self) -> list[dict[str, Any]]:
        """The newest ``TURNS_KEEP`` entries of the thought log, newest first, each as the page draws it. A finished
        entry's thinking is sent whole (up to ``THINKING_CHARS``) for the newest ``THINKING_TURNS`` entries that have
        any; older ones say only how long it was. The thinking still streaming is in ``thinking``, not here."""
        out: list[dict[str, Any]] = []
        with_thinking = 0
        log = list(self.live.log)
        for index in range(len(log) - 1, -1, -1):
            if len(out) >= TURNS_KEEP:
                break
            entry = log[index]
            item = self._entry(entry, index)
            if item["thinking_words"]:
                with_thinking += 1
                if with_thinking > THINKING_TURNS:
                    item = {**item, "thinking": "", "thinking_cut": False}
            out.append(item)
        return out

    def _entry(self, entry: Any, index: int) -> dict[str, Any]:
        """One thought-log entry as plain data, cached on the entry's revision (the thinking is split into words once)."""
        cache = self.__dict__.setdefault("_entry_cache", {})
        key = id(entry)
        kept = cache.get(key)
        if kept is not None and kept[0] is entry and kept[1] == entry.rev:
            return kept[2]
        thinking = str(entry.thinking or "") if entry.stream is None else ""
        words = len(thinking.split())
        item = {
            "key": f"{entry.kind}:{entry.turn}:{entry.trigger}",
            "turn": entry.turn, "kind": entry.kind, "trigger": entry.trigger,
            "pending": bool(entry.pending), "skipped": bool(entry.skipped),
            "comment": entry.comment, "reasoning": entry.reasoning[:REASONING_CHARS],
            "actions": entry.actions, "result": entry.result[:RESULT_CHARS],
            "problems": list(entry.problems), "sheet": entry.sheet[:REASONING_CHARS] if entry.sheet else "",
            "changes": list(entry.changes[:8]),
            "latency_s": entry.latency_s,
            "thinking": thinking[:THINKING_CHARS], "thinking_cut": len(thinking) > THINKING_CHARS,
            "thinking_words": words,
        }
        if len(cache) > 4 * TURNS_KEEP + 8:   # entries that left the log
            live = {id(e) for e in self.live.log}
            for k in [k for k in cache if k not in live]:
                del cache[k]
        cache[key] = (entry, entry.rev, item)
        return item

    def _thinking_now(self, thinking: bool) -> dict[str, Any] | None:
        """The thinking of the call running now, as it streams in (its tail when long), or None."""
        entry = getattr(self.live, "_current", None)
        if not thinking or entry is None or entry.stream is None:
            return None
        text = entry.stream.view().thinking or ""
        if not text.strip():
            return None
        return {"key": f"{entry.kind}:{entry.turn}:{entry.trigger}", "turn": entry.turn, "kind": entry.kind,
                "text": text[-THINKING_LIVE_CHARS:], "cut": len(text) > THINKING_LIVE_CHARS,
                "words": len(text.split())}

    def icon(self, key: str) -> bytes | None:
        return self.live.icons.get(key)

    @property
    def operator_dir(self) -> str | None:
        return self.live.operator_dir if self.live.ended is None else None
