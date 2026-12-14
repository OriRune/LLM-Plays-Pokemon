"""A coach that watches a live game and steers it through the operator queue (the user's idea of Dec 9, 2026).

A strong model (by default GPT-6.2 Sol through the user's Codex CLI, `harness.core.codex_client`) reads the
newest prompt the player saw and a digest of its recent turns, and answers with one decision: nothing, a hint
shown for N turns, and/or the operator's pinned goals. It writes them with `python -m harness operator`, so
every intervention is logged by the harness itself (`interventions.jsonl`, `extra["operator"]`) and marks
the trial assisted. The coach never presses buttons and never edits the model's memory.

When it checks: at the start, then every `--every` turns (200), and earlier (at least `--min-gap` turns
after the last check, 100) when the stuck detector escalated or nothing new was met for `--stall-turns`
turns (150). So it acts at most once per `--min-gap` turns, with one exception: a turn whose result says ground
opened (a switch pressed, a gate gone) has it look at once, at most every `OPENED_GAP` turns. A pin that asked for
just that stays up until the coach takes it off: on Dec 13, 2026 Luna pressed the 1F switch of Victory Road at
T51387, went back to the finished job under the old pin, walked out of 2F and lost the opening, 82 turns before the
next look.

Every hint and pinned goal is tagged by the coach as `game_knowledge` (it rests on knowing FireRed) or
`from_logs` (everything in it follows from what the player saw or was told), with its basis; the tag and
the coach's notes on the harness (texts that look false, misleading or missing) are kept in the coach's own
log, `runs/coach/<name>/coach.jsonl`, never shown to the player.

    .venv/bin/python tools/coach.py --name luna --runs-glob '*_gpt-6-luna_*_full'
    .venv/bin/python tools/coach.py --name qwen4 --runs-glob '*_Qwen4-35B-A3B-UD-Q4_K_M_resume_full' --once --dry-run

`--aim TEXT` adds a standing objective of the person running the game to the coach's system prompt (the team
diversity experiment of Dec 11, 2026: "raise a varied team"); it is pursued alongside progress, and is a reason
to act even while the player progresses. Without it the system prompt is `SYSTEM`, unchanged. `--runs-glob` is
matched under runs/, so `'teamdiv/20261211-120000_gpt-6-luna_resume_full'` follows one run in a subfolder.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
import subprocess
import sys
import time
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness.core.config import load_config  # noqa: E402
from harness.core.model_client import ModelClient, ModelError  # noqa: E402

PY = "/home/orion/Documents/LLM-plays-pokemon/.venv/bin/python"
RUNS = Path("/home/orion/Documents/LLM-plays-pokemon/runs")
DIGEST_TURNS = 250
PROMPT_CHARS = 45_000
PIN_MAX_CHARS = 240
"""The longest pinned goal the coach sends. Since WP8.57 the harness keeps a pinned goal whole up to
`memory.PINNED_GOAL_CHARS` (600) and cuts a longer one at a sentence end, marked "(cut)"; before that it cut at
240 characters mid-word. The coach keeps 240 so pins stay short goals, with the detail in the hint."""
MAX_PINS = 3
""" The most pinned goals the coach sets (the harness takes up to `memory.MAX_PINNED`, 5)."""
PIN_STALE_TURNS = 150
"""A pin this old is pointed out to the coach in the briefing, whatever else it checks."""

SYSTEM = """You are a coach for an AI model (the "player") that plays Pokémon FireRed through a text harness. \
Every turn the player gets a long prompt (facts read from the game's memory, a text map, its own memory and \
goals, the result of its last action) and replies with button presses or walking actions. You check in now \
and then. You cannot press anything. You may do at most these two things, through the person running the game:

1. A hint: one short paragraph shown in the player's prompt for N turns (5 to 30), labelled as from the person \
running the game. Make it concrete and actionable in the game's own words: places, coordinates as the player's \
prompt gives them (x across, y down, per map), items, people, which menu entry. One idea, not a walkthrough. \
Coordinates start again on every map and floor, and the hint stays up when the player walks on: name the map or \
floor with every coordinate ("the stairs at (3,2) on 1F"), and when the hint only makes sense in some places, \
list them in "places", named as the player's Location line names them; it is then shown only there.
The briefing says when a hint of yours is still on show. Judge it as you judge a pin: "old_hint": "end" takes it \
off at once, and do that as soon as what it describes is done, or the player has gone on past it, since a player \
goes back to do a finished hint again. A new hint replaces the old one unless you say "keep".
2. Pinned goals: 0 to 3 goals shown above the player's own goals. The player cannot change them, and they \
PERSIST until you replace or clear them: nothing ends a pin but you (send "pinned" with an empty list to clear \
them). So a pin must be a goal that stays right until it is done: a destination, an item to get, a person to \
beat, never a one-off step ("leave and re-enter", "reset once", "go back to X for a moment") and never a \
procedure whose early steps would undo what later steps achieve. Step-by-step advice goes in a hint, which \
expires by itself. Each pin needs a "done_when": one short sentence saying what the player will have seen or \
done when the pin is finished (a badge held, a place reached, an item in the bag, a person talked to). When \
you can, also give a "check" for it that the coach program can test against the game's own facts: \
{"badge": "Marsh"} (that badge is held) or {"place": "Fuchsia City"} (the player has been at a place whose \
name contains that text since the pin was set), else null. Keep each pin short: at most \
@PIN_MAX@ characters, one or two \
sentences, and put the detail in the hint. Whenever pins exist, the briefing shows them with their \
done_when and tells you whether a check already holds. At every check-in, judge each pin: keep it (choose an \
action that has no "pinned" part), replace it, or clear it. Clear a pin at once when its done_when has \
happened, when the badges or location show it done, or when the player has gone on past it: a stale pin cost \
hundreds of turns before. Report your verdict per pin in "pin_review".

Intervene only when it helps: when the player is stalled, looping, pursuing something impossible or false, or \
about to waste hundreds of turns. When it is making progress, choose "none". A hint the player already got \
and ignored can be given again in other words, or turned into a pinned goal.

Tag what you send honestly: kind "game_knowledge" when it rests on your knowledge of FireRed that the player \
has not seen in this game (where an item is, what unlocks a place, what to do next in the story), kind \
"from_logs" when everything in it follows from what the player saw, was told or did (name the turn or the \
text). Both kinds are allowed; prefer whichever will work.

Things to know when reading the briefing. Each turn's prompt, and the "Turn N" lines, show what the player \
saw BEFORE it acted; its "result" is what its action did. So the prompt is never one action behind the \
state it shows. The harness's milestones stop at the Boulder Badge by design, so "no milestone" does not \
mean "no progress": judge progress by the badges, the location and the party, which the briefing gives.

Also report harness problems: anything in the player's prompt or results that looks false, misleading, or \
missing (a true fact the player needed and was not told), with the turn number. These go to the people \
building the harness, not to the player. Report only what you can point to.

Reply with one JSON object and nothing else:
{"assessment": "2 to 4 sentences: what the player is doing, whether it is progressing, what is in the way",
 "action": "none" | "hint" | "pinned" | "both",
 "hint": {"text": "...", "turns": 15, "places": ["Victory Road - 1F"] (or leave it out), "kind": "game_knowledge" | "from_logs", "basis": "..."},
 "pinned": {"goals": ["..."], "done_when": ["..."], "checks": [{"badge": "Marsh"} | {"place": "Fuchsia City"} | null], \
"kind": "game_knowledge" | "from_logs", "basis": "..."},
 "old_hint": "keep" | "end",
 "pin_review": [{"pin": 1, "verdict": "keep" | "replace" | "clear", "why": "..."}],
 "expect": "what should happen within how many turns if this works",
 "harness_notes": [{"turn": 123, "note": "..."}]}
Leave out "hint" or "pinned" when the action does not use them. "pin_review" is needed only while pins exist, \
"old_hint" only while a hint of yours is still on show. "done_when" and "checks" have one item per goal.""".replace("@PIN_MAX@", str(PIN_MAX_CHARS))


AIM_HEADER = ("A standing objective from the person running this game. It holds at every check-in, beside "
              "progress: working toward it is a reason to send a hint or a pin even while the player is progressing, "
              "and the rules above (honest tags, pins that stay right until done, one idea per hint) still apply. "
              "Judge at each check-in how far the player is from it, from the party in the player's prompt:")


def system_prompt(aim: str | None = None) -> str:
    """The coach's system prompt: `SYSTEM`, with the person's standing objective (``--aim``) after it when one
    is given. Without an aim the text is `SYSTEM` byte for byte."""
    aim = " ".join(str(aim or "").split())
    return SYSTEM if not aim else f"{SYSTEM}\n\n{AIM_HEADER}\n{aim}"


def newest_trial(pattern: str) -> Path | None:
    runs = [p for p in RUNS.glob(pattern) if (p / "trial_1" / "turns.jsonl").exists()]
    if not runs:
        return None
    return max(runs, key=lambda p: (p / "trial_1" / "turns.jsonl").stat().st_mtime) / "trial_1"


def run_ended(trial: Path) -> bool:
    try:
        live = json.loads((trial.parent / "live.json").read_text())
    except (OSError, ValueError):
        return False
    return bool(live.get("ended"))


def reasoning_of(record: dict) -> str:
    raw = record.get("reply_raw") or ""
    try:
        return str(json.loads(raw).get("reasoning", ""))
    except (ValueError, AttributeError):
        match = re.search(r'"reasoning"\s*:\s*"((?:[^"\\]|\\.)*)"', raw)
        return match.group(1) if match else ""


_BADGES_LINE = re.compile(r"^Badges:\s*(\d+)(?:\s*\(([^)]*)\))?", re.M)
_LOCATION_LINE = re.compile(r"^Location:\s*(.+)$", re.M)


def _badge_key(name: str) -> str:
    return re.sub(r"\s*badge\s*$", "", str(name).strip(), flags=re.I).strip()


def badges_of(record: dict) -> list[str]:
    """The badges held at a record, as short names ("Marsh"): from the hud when the record has one, else
    from the prompt's "Badges: 8 (Boulder, ...)" line (a bare count gives "badge 1", "badge 2", ...)."""
    hud = (record.get("extra") or {}).get("hud") or {}
    names = [_badge_key(b.get("name", "")) for b in hud.get("badges") or []
             if isinstance(b, dict) and b.get("have")]
    if names or "badges" in hud:
        return [n for n in names if n]
    prompt = record.get("prompt")
    match = _BADGES_LINE.search(prompt) if isinstance(prompt, str) else None
    if match:
        listed = [_badge_key(n) for n in (match.group(2) or "").split(",") if n.strip()]
        return listed or [f"badge {i}" for i in range(1, int(match.group(1)) + 1)]
    count = (record.get("facts") or {}).get("badges")
    return [f"badge {i}" for i in range(1, count + 1)] if isinstance(count, int) else []


def place_of_record(record: dict) -> str:
    """The place at a record: the hud's (with its part), else the facts', else the prompt's Location line."""
    hud = (record.get("extra") or {}).get("hud") or {}
    place = hud.get("place") or (record.get("facts") or {}).get("location")
    if place:
        return str(place)
    prompt = record.get("prompt")
    match = _LOCATION_LINE.search(prompt) if isinstance(prompt, str) else None
    return match.group(1).strip() if match else ""


def shorten_goal(text: str, limit: int = PIN_MAX_CHARS) -> str:
    """A pinned goal of at most ``limit`` characters: whole when it fits, else cut at the last sentence end
    that fits (or the last clause break, then the last space) so that the harness shows it whole."""
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    head = text[:limit]
    for pattern in (r"[.!?](?=\s|$)", r"[;:](?=\s)", r",(?=\s)", r"\s"):
        ends = [m.end() for m in re.finditer(pattern, head)]
        if ends and ends[-1] >= limit // 3:
            return head[:ends[-1]].rstrip(" ,;:")
    return head.rstrip()


OPENED = re.compile(r"The ground changed here: .{0,400}?(?:is|are) open now")
OPENED_GAP = 10


def compact(record: dict) -> dict:
    facts = record.get("facts") or {}
    extra = record.get("extra") or {}
    stuck = extra.get("stuck") or {}
    actions = record.get("actions") or []
    return {
        "turn": record.get("turn"),
        "where": f"{facts.get('location')} ({facts.get('x')},{facts.get('y')})",
        "place": place_of_record(record),
        "mode": facts.get("mode_detail") or facts.get("mode"),
        "actions": json.dumps(actions, ensure_ascii=False)[:200],
        "thought": reasoning_of(record)[:220],
        # with what stood in the way ("A boulder is in the way at (19,17): ... (20,17) past it is not free."), which the
        # player reads right after the result: the coach had reported it as left out (T57806) and steered without it
        "result": " ".join(x for x in ((record.get("feedback") or "")[:300], (extra.get("blocked_note") or "")[:220]) if x),
        # the game's own text of the turn: the player is shown it beside the result, and without it the coach
        # reported six times that a message's words were withheld ("Can't use that here.", T54474 to T55258)
        "text": " / ".join(str(t) for t in extra.get("seen_text") or [] if t).replace("\n", " ")[:160],
        "skipped": bool(record.get("skipped")),
        "milestones": record.get("milestones_new") or [],
        "events": stuck.get("events") or [],
        "escalation": bool(stuck.get("escalation")),
        "since_new": stuck.get("turns_since_novelty"),
        "operator": bool(extra.get("operator")),
        "opened": OPENED.search(record.get("feedback") or "") is not None,
    }


def digest_line(c: dict) -> str:
    parts = [f"T{c['turn']} {c['where']} [{c['mode']}]"]
    if c["skipped"]:
        parts.append("SKIPPED")
    if c["thought"]:
        parts.append(f'thought: "{c["thought"]}"')
    parts.append(f"sent: {c['actions']}")
    parts.append(f"result: {c['result']}")
    if c.get("text"):
        parts.append(f'text on screen: "{c["text"]}"')
    if c["milestones"]:
        parts.append(f"MILESTONE {c['milestones']}")
    if c["events"]:
        parts.append(f"notice {c['events']}")
    if c["operator"]:
        parts.append("(operator acted before this turn)")
    return " | ".join(parts)


class Coach:
    def __init__(self, args):
        self.args = args
        self.dir = RUNS / "coach" / args.name
        self.dir.mkdir(parents=True, exist_ok=True)
        self.log = self.dir / "coach.jsonl"
        self.state_file = self.dir / "state.json"
        self.state = self._load_state()
        self.trial: Path | None = None
        self.offset = 0
        self.rows: deque = deque(maxlen=DIGEST_TURNS)
        self.last_record: dict | None = None
        self.last_milestone = None
        self.badge_first: dict[str, list] = {}     # badge -> [turn first seen, held when watching began]
        self.badges_now: list[str] = []
        self.place_now = ""
        model = load_config(ROOT / "configs" / "codex_sol.toml").model
        self.model_config = dataclasses.replace(model, name=args.model, reasoning_effort=args.effort,
                                                request_timeout_s=float(args.timeout))
        self.client = ModelClient(self.model_config)

    def _load_state(self) -> dict:
        try:
            return json.loads(self.state_file.read_text())
        except (OSError, ValueError):
            return {"last_check": None, "interventions": []}

    def _save_state(self) -> None:
        self.state_file.write_text(json.dumps(self.state, indent=1, ensure_ascii=False))

    def say(self, text: str) -> None:
        print(time.strftime("%H:%M:%S"), self.args.name, text, flush=True)

    def read_new(self) -> None:
        trial = newest_trial(self.args.runs_glob)
        if trial is None:
            return
        if trial != self.trial:
            self.trial, self.offset = trial, 0
            self.rows.clear()
            saved = self.state.get("badges") or {}
            self.badge_first = dict(saved.get("first") or {}) if saved.get("trial") == str(trial) else {}
            self.badges_now = []
            self.say(f"following {trial}")
        path = trial / "turns.jsonl"
        size = path.stat().st_size
        if self.offset == 0 and size > 60_000_000:     # start near the end of a long log
            with path.open("rb") as f:
                f.seek(size - 60_000_000)
                f.readline()
                self.offset = f.tell()
        with path.open("rb") as f:
            f.seek(self.offset)
            data = f.read()
        end = data.rfind(b"\n")
        if end < 0:
            return
        self.offset += end + 1
        for line in data[: end + 1].splitlines():
            try:
                record = json.loads(line)
            except ValueError:
                continue
            self.last_record = record
            c = compact(record)
            self._note_badges(record, c["turn"])
            self.place_now = c["place"] or self.place_now
            if c["milestones"]:
                self.last_milestone = c["turn"]
            self.rows.append(c)

    def _note_badges(self, record: dict, turn) -> None:
        """Remember the badges held and the turn each was first seen (those held at the first record read
        are marked: they may be older than that)."""
        names = badges_of(record)
        first_read = not self.badges_now and not self.badge_first and not self.rows
        changed = False
        for name in names:
            if name not in self.badge_first:
                self.badge_first[name] = [turn, first_read]
                changed = True
        self.badges_now = names
        if changed:
            self.state["badges"] = {"trial": str(self.trial), "first": self.badge_first}

    def due(self) -> str | None:
        if not self.rows or self.trial is None or run_ended(self.trial):
            return None
        turn = self.rows[-1]["turn"]
        last = self.state.get("last_check")
        if last is None or turn < last:
            return "start"
        gap = turn - last
        if gap >= self.args.every:
            return "interval"
        if gap >= OPENED_GAP and any(c["turn"] > last and c.get("opened") for c in self.rows):
            return "ground opened"
        if gap >= self.args.min_gap:
            recent = [c for c in self.rows if c["turn"] > last]
            if any(c["escalation"] or "escalation" in c["events"] for c in recent):
                return "escalation"
            since_new = self.rows[-1]["since_new"]
            if isinstance(since_new, int) and since_new >= self.args.stall_turns:
                return "stall"
        return None

    def progress_lines(self) -> list[str]:
        """Badges (with the turn each was first seen) and the location: the progress the milestones, which
        stop at the Boulder Badge, do not show."""
        if self.badges_now:
            held = f"{len(self.badges_now)} ({', '.join(self.badges_now)})"
        else:
            held = "0"
        seen = []
        for name in self.badges_now:
            turn, early = self.badge_first.get(name, [None, False])
            seen.append(f"{name} {'by' if early else 'at'} T{turn}" if turn is not None else name)
        lines = [f"Where the player is: {self.place_now or 'unknown'}. Badges held: {held}."]
        if seen:
            lines.append("Badges, the turn each was first seen (\"by\" = already held when you began watching, "
                         "so earlier): " + "; ".join(seen) + ".")
        lines.append("The harness's milestones stop at the Boulder Badge by design, so no milestone here is not "
                     "lack of progress: judge by the badges, location and party.")
        return lines

    def pin_check(self, pin: dict, check) -> str | None:
        """What the coach program can tell about one pin's machine-checkable `check` (a badge or a place the
        coach named), or None when there is no check or it is not understood."""
        if not isinstance(check, dict):
            return None
        if check.get("badge"):
            key = _badge_key(check["badge"]).casefold()
            held = [b for b in self.badges_now if key and key in b.casefold()]
            if held:
                turn = self.badge_first.get(held[0], [None])[0]
                return f"CHECK MET: the {held[0]} badge is held now (first seen T{turn})."
            return f"check not met yet: the {_badge_key(check['badge'])} badge is not held."
        if check.get("place"):
            want = str(check["place"]).casefold().strip()
            since = pin.get("turn", 0)
            seen = [c for c in self.rows if c["turn"] > since and want and want in c["place"].casefold()]
            partial = self.rows and self.rows[0]["turn"] > since
            note = f" (only the last {len(self.rows)} turns can be checked)" if partial else ""
            if seen:
                return f"CHECK MET: the player was in {seen[-1]['place']} at T{seen[-1]['turn']}{note}."
            return f"check not met yet: no turn since the pin was set was in a place named like \"{check['place']}\"{note}."
        return None

    def pin_lines(self, turn: int) -> list[str]:
        pin = self.state.get("pins") or {}
        goals = pin.get("goals") or []
        if not goals:
            return ["You have no pinned goals set (the player's prompt below shows what is pinned right now)."]
        age = turn - pin.get("turn", turn)
        lines = [f"Pinned goals you set at T{pin.get('turn')} ({age} turns ago). They persist until you replace "
                 "or clear them. Judge each one now, and answer in pin_review:"]
        done = pin.get("done_when") or []
        checks = pin.get("checks") or []
        for i, goal in enumerate(goals):
            lines.append(f"  {i + 1}. {goal}")
            lines.append(f"     done when: {done[i] if i < len(done) and done[i] else '(none recorded)'}")
            result = self.pin_check(pin, checks[i] if i < len(checks) else None)
            if result:
                lines.append(f"     {result}" + (" Unless the pin still has work left, clear it." if result.startswith("CHECK MET") else ""))
        if age >= PIN_STALE_TURNS:
            lines.append(f"  These pins are {age} turns old: check that each is still the right goal.")
        return lines

    def hints_on_show(self) -> list[dict]:
        """The hints in the player's latest prompt."""
        shown = ((self.last_record or {}).get("extra") or {}).get("hints_shown")
        return [h for h in shown or [] if isinstance(h, dict) and h.get("text")]

    def hint_lines(self) -> list[str]:
        return [f"Still on show, your hint of T{h.get('turn')} (shown {h.get('nth')} times so far): \"{h['text']}\" "
                "Is it still right? Answer in old_hint." for h in self.hints_on_show()]

    def ends_old_hint(self, decision: dict, why: str) -> bool:
        """Whether the hint on show is taken off: as the coach says; when it does not say, a new hint replaces it, and
        one given before ground opened is over (T53912 of Dec 14, 2026: the gate was open and the player 24 steps from
        the stairs when it went back to do the finished hint again)."""
        if not self.hints_on_show():
            return False
        said = str(decision.get("old_hint") or "").strip().lower()
        if said in ("keep", "end"):
            return said == "end"
        return why == "ground opened" or decision.get("action") in ("hint", "both")

    def briefing(self, why: str) -> str:
        record = self.last_record or {}
        prompt = record.get("prompt") or ""
        if not isinstance(prompt, str):
            prompt = json.dumps(prompt, ensure_ascii=False)
        start = prompt.find("## ")
        prompt = prompt[start:] if start >= 0 else prompt
        if len(prompt) > PROMPT_CHARS:
            prompt = prompt[:PROMPT_CHARS] + "\n[... cut]"
        turn = self.rows[-1]["turn"]
        past = []
        for item in self.state.get("interventions", [])[-6:]:
            past.append(f"- at T{item['turn']} ({turn - item['turn']} turns ago), {item['action']}: "
                        f"{json.dumps({k: item.get(k) for k in ('hint', 'pinned')}, ensure_ascii=False)}; "
                        f"you expected: {item.get('expect')}")
        escalations = sum(1 for c in self.rows if c["escalation"] or "escalation" in c["events"])
        lines = [
            f"Why you are checking in now: {why}.",
            f"The player's latest turn is T{turn}. Over the last {len(self.rows)} turns: "
            f"{escalations} escalations, {sum(1 for c in self.rows if c['events'])} turns with a stuck notice, "
            f"{sum(1 for c in self.rows if c['skipped'])} skipped turns; turns since anything new was met: "
            f"{self.rows[-1]['since_new']}; last milestone seen in this window: "
            f"{'T' + str(self.last_milestone) if self.last_milestone else 'none'}.",
            *self.progress_lines(),
            "",
            *self.pin_lines(turn),
            *self.hint_lines(),
            "",
            "Your earlier interventions in this game (newest last):" if past else
            "You have not intervened in this game yet.",
            *past,
            "",
            f"# The player's latest prompt (T{turn}), as it saw it (rules text left out)",
            prompt,
            "",
            f"# The player's last {len(self.rows)} turns, oldest first (its thought, what it sent, the result)",
            *[digest_line(c) for c in self.rows],
            "",
            "Decide now. Reply with the JSON object only.",
        ]
        return "\n".join(lines)

    def ask(self, brief: str, retry: tuple[str, str] | None = None) -> tuple[dict | None, str, dict]:
        """One call. `retry` is (your earlier reply, what was wrong with it): asked once more with both."""
        messages = [{"role": "system", "content": system_prompt(getattr(self.args, "aim", None))},
                    {"role": "user", "content": brief}]
        if retry:
            messages += [{"role": "assistant", "content": retry[0]}, {"role": "user", "content": retry[1]}]
        response = self.client.complete(messages, seed=0)
        text = response.text or ""
        meta = {"prompt_tokens": response.prompt_tokens, "completion_tokens": response.completion_tokens,
                "latency_s": getattr(response, "latency_s", None)}
        match = re.search(r"\{.*\}", text, re.S)
        if not match:
            return None, text, meta
        try:
            return json.loads(match.group(0)), text, meta
        except ValueError:
            return None, text, meta

    def operator(self, *argv: str) -> str:
        cmd = [PY, "-m", "harness", "operator", str(self.trial), *argv]
        if self.args.dry_run:
            return "dry-run: " + " ".join(cmd)
        done = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=60)
        return (done.stdout + done.stderr).strip()

    def pin_problems(self, pinned: dict) -> list[str]:
        """What is wrong with the pinned goals a decision sends: a goal over `PIN_MAX_CHARS`, a goal with no
        done_when, more than `MAX_PINS` goals."""
        goals = [" ".join(str(g).split()) for g in pinned.get("goals") or [] if str(g).strip()]
        done = pinned.get("done_when") if isinstance(pinned.get("done_when"), list) else []
        problems = []
        if len(goals) > MAX_PINS:
            problems.append(f"you sent {len(goals)} pinned goals; at most {MAX_PINS}")
        for i, goal in enumerate(goals[:MAX_PINS]):
            if len(goal) > PIN_MAX_CHARS:
                problems.append(f"pinned goal {i + 1} is {len(goal)} characters, over the limit of {PIN_MAX_CHARS}")
            if i >= len(done) or not str(done[i] or "").strip():
                problems.append(f"pinned goal {i + 1} has no done_when")
        return problems

    def clean_pins(self, pinned: dict) -> tuple[dict, list[dict]]:
        """The pinned part of a decision made safe to send: at most `MAX_PINS` one-line goals, none over
        `PIN_MAX_CHARS` (cut at a sentence end, each cut returned for the log), done_when and checks aligned
        with the goals. An empty goal list stays empty (it clears the pins)."""
        raw = pinned.get("goals") or []
        done = pinned.get("done_when") if isinstance(pinned.get("done_when"), list) else []
        checks = pinned.get("checks") if isinstance(pinned.get("checks"), list) else []
        goals, dws, chs, cuts = [], [], [], []
        for i, goal in enumerate(raw):
            flat = " ".join(str(goal).split())
            if not flat or len(goals) >= MAX_PINS:
                continue
            short = shorten_goal(flat)
            if short != flat:
                cuts.append({"before": flat, "after": short})
            goals.append(short)
            dws.append(" ".join(str(done[i]).split()) if i < len(done) and done[i] else "")
            chs.append(checks[i] if i < len(checks) and isinstance(checks[i], dict) else None)
        out = {**pinned, "goals": goals, "done_when": dws, "checks": chs}
        return out, cuts

    def act(self, decision: dict, why: str = "") -> list[str]:
        out = []
        if self.ends_old_hint(decision, why):      # before the new hint, which would go with it
            out.append(self.operator("hint_end"))
        action = decision.get("action")
        hint = decision.get("hint") or {}
        pinned = decision.get("pinned") or {}
        if action in ("hint", "both") and str(hint.get("text", "")).strip():
            turns = max(5, min(30, int(hint.get("turns") or 15)))
            places = hint.get("places") if isinstance(hint.get("places"), list) else []
            places = [p for p in (" ".join(str(p).replace(",", " ").split()) for p in places) if p]
            out.append(self.operator("hint", str(hint["text"]).strip(), "--turns", str(turns),
                                     *(("--places", ",".join(places)) if places else ())))
        if action in ("pinned", "both") and isinstance(pinned.get("goals"), list):
            goals = [g for g in pinned["goals"] if g][:MAX_PINS]    # one-line and within the limit (clean_pins)
            out.append(self.operator("pinned", *goals) if goals else self.operator("pinned", ""))
        return out

    def check(self, why: str) -> None:
        turn = self.rows[-1]["turn"]
        brief = self.briefing(why)
        self.say(f"checking at T{turn} ({why}), briefing {len(brief)} chars")
        started = time.time()
        entry = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "turn": turn, "why": why,
                 "trial": str(self.trial), "model": self.args.model, "effort": self.args.effort,
                 "brief": brief}
        if getattr(self.args, "aim", None):
            entry["aim"] = self.args.aim
        try:
            decision, text, meta = self.ask(brief)
        except ModelError as error:
            entry.update(error=str(error))
            self.say(f"model error: {error}")
            self._append(entry)
            self.state["last_check"] = turn - self.args.min_gap + 20   # try again ~20 turns later
            self._save_state()
            return
        decision, text, meta = self._fix_pins(brief, decision, text, meta, entry)
        entry.update(reply=text, decision=decision, seconds=round(time.time() - started, 1), **meta)
        self.state["last_check"] = turn
        if decision is None:
            self.say("reply was not JSON; nothing sent")
        else:
            entry["operator_out"] = self.act(decision, why)
            self._record_pins(decision, turn, entry)
            action = decision.get("action")
            self.say(f"decision: {action} ({entry['seconds']} s) {decision.get('assessment', '')[:200]}")
            if action in ("hint", "pinned", "both"):
                self.state.setdefault("interventions", []).append(
                    {"turn": turn, "action": action, "hint": decision.get("hint"),
                     "pinned": decision.get("pinned"), "expect": decision.get("expect")})
            for note in decision.get("harness_notes") or []:
                self.say(f"harness note: {json.dumps(note, ensure_ascii=False)[:300]}")
        self._append(entry)
        self._save_state()

    def _fix_pins(self, brief: str, decision: dict | None, text: str, meta: dict, entry: dict):
        """Make the decision's pinned goals sendable: if one is over the limit, or has no done_when, ask once
        more (the earlier reply and what was wrong); then cut what is still too long and log every cut."""
        if not decision or decision.get("action") not in ("pinned", "both") or not isinstance(decision.get("pinned"), dict):
            return decision, text, meta
        problems = self.pin_problems(decision["pinned"])
        if problems:
            entry["pin_problems"] = problems
            complaint = ("Your reply cannot be used as it is: " + "; ".join(problems) + f". A pinned goal is cut by "
                         f"the harness at {PIN_MAX_CHARS} characters, so it must be shorter than that: one or two "
                         "sentences, with the detail in the hint. Every pinned goal needs a done_when. Send the whole "
                         "JSON object again, corrected.")
            try:
                again, again_text, again_meta = self.ask(brief, retry=(text, complaint))
            except ModelError as error:
                entry["pin_retry_error"] = str(error)
                again = None
            if again is not None:
                entry["first_reply"] = text
                decision, text, meta = again, again_text, again_meta
        pinned = decision.get("pinned")
        if decision.get("action") in ("pinned", "both") and isinstance(pinned, dict):
            decision["pinned"], cuts = self.clean_pins(pinned)
            if cuts:
                entry["pin_cuts"] = cuts
                self.say(f"cut {len(cuts)} pinned goal(s) to {PIN_MAX_CHARS} characters")
            if any(not d for d in decision["pinned"]["done_when"]):
                entry["pin_warning"] = "a pinned goal has no done_when"
        return decision, text, meta

    def _record_pins(self, decision: dict, turn: int, entry: dict) -> None:
        """Remember the pins this decision set (or cleared), for the next briefing."""
        pinned = decision.get("pinned")
        sets = decision.get("action") in ("pinned", "both") and isinstance(pinned, dict) and isinstance(pinned.get("goals"), list)
        if sets and not self.args.dry_run:
            self.state["pins"] = {"turn": turn, "goals": pinned["goals"], "done_when": pinned.get("done_when") or [],
                                  "checks": pinned.get("checks") or [], "kind": pinned.get("kind")}
        review = decision.get("pin_review")
        have = (self.state.get("pins") or {}).get("goals")
        if have and not sets and isinstance(review, list) and review:
            clears = [r for r in review if isinstance(r, dict) and r.get("verdict") == "clear"]
            if len(clears) >= len(have):
                entry["pin_warning"] = "pin_review says clear every pin but the action does not clear them; nothing sent"
                self.say(entry["pin_warning"])

    def _append(self, entry: dict) -> None:
        with self.log.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def loop(self) -> None:
        while True:
            self.read_new()
            why = self.due()
            if why or (self.args.once and self.rows):
                self.check(why or "asked by hand")
                if self.args.once:
                    return
            time.sleep(self.args.poll)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--name", required=True)
    parser.add_argument("--runs-glob", required=True, help="run folders under runs/ to follow (the newest)")
    parser.add_argument("--model", default="gpt-6.2-sol")
    parser.add_argument("--effort", default="medium")
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--every", type=int, default=200)
    parser.add_argument("--min-gap", type=int, default=100)
    parser.add_argument("--stall-turns", type=int, default=150)
    parser.add_argument("--poll", type=int, default=60)
    parser.add_argument("--once", action="store_true", help="check once now and exit")
    parser.add_argument("--dry-run", action="store_true", help="ask the coach, send nothing")
    parser.add_argument("--aim", metavar="TEXT",
                        help="a standing objective of the person running the game, added to the coach's system prompt "
                             "(pursued beside progress); without it the prompt is unchanged")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    os.chdir(ROOT)
    Coach(args).loop()


if __name__ == "__main__":
    main()
