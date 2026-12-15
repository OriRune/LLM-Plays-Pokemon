"""A story book from a recorded game: chapter digests for a writer, the writer's brief, the book.

A whole game (a run and the runs it was resumed from) is thousands of turn records. A strong writer
model (run by hand, outside the harness) can turn a digest of a few hundred turns into a short
journal chapter; this tool makes those digests and puts the written chapters together.

    .venv/bin/python tools/story_book.py chapters RUN_DIR --out DIR [--target-words 400]
            [--min-turns 80] [--max-turns 400] [--turns-per-chapter 275] [--first T] [--last T]
            [--all-models] [--max-tokens 4000]
    .venv/bin/python tools/story_book.py brief --style journal --words 400 --out FILE [--book DIR --chapter N]
    .venv/bin/python tools/story_book.py assemble DIR --out FILE.html|FILE.md [--title TEXT]

``chapters`` follows the chain back to its first turn (``harness.core.story.follow_chain``); when the
runs of the chain were played by different models, the book starts where the newest run's model took
over (``--all-models`` keeps every turn). It finds the events of the game (milestones, first visits,
battles, white-outs, the team, items, conversations, goals, reflections, notices) and the stalls,
stretches with no milestone and little new (``find_stalls``), splits the game into chapters at
milestones and at the edges of stalls (``split_chapters``), and writes ``chapters.json`` and one
``chapter_NN.md`` digest per chapter, each held to about ``--max-tokens`` estimated tokens.

``brief`` writes the writer's instructions; with ``--book`` and ``--chapter`` it also carries the
story so far (the summary paragraph of each earlier ``chapter_NN.written.md``) and the chapter's
digest, so the file is the whole prompt for that chapter. ``assemble`` joins the written chapters
into one book.

Nothing here calls a model or touches a run folder. Gen 3 wording (battle texts, place names with
" - ") is read here, in tools/, and never in harness/core.
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
import tomllib
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness.core.memory import estimate_tokens, is_rewording  # noqa: E402
from harness.core.story import follow_chain  # noqa: E402

# ---------------------------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------------------------

STALL_WINDOW = 40
"""Turns in the sliding window that judges whether play is stalled."""
STALL_QUIET = 3
"""A window whose news adds up to at most this is quiet (see ``news_points``)."""
STALL_MIN = 60
"""A stall is at least this many turns."""
STALL_MERGE_GAP = 12
"""Two quiet stretches this close are one stall."""
STALL_PLACE_MIN = 40
"""Inside a stall, a stay in another place this long (after smoothing) starts a new stall."""
LOOP_GAP = 15
"""Harness notices this close together belong to one loop."""
LOOP_NOTICES = 3
"""A loop needs this many notices, or one escalation."""
LOOP_LEAD = 12
"""A loop starts this many turns before its first notice (an area notice looks back 12 turns)."""

AFTER_TURNS = 4
"""How far past a chapter's last turn to look for its end state (a turn without usable facts is skipped)."""
LEVEL_TURNS = (150, 300)
"""A chapter of at most 150 turns is quoted at full length (level 0), at most 300 shorter (1), longer shorter still (2)."""
CHAPTER_COST = 2.0
"""What each extra chapter costs in ``split_chapters``: fewer, rounder chapters unless a boundary is worth it."""
LENGTH_WEIGHT = 8.0
"""How much a chapter far from the ideal length costs."""
BOUNDARY_STRENGTH = {
    "milestone": 10.0,
    "stall_start": 6.0,
    "stall_end": 6.0,
    "new_area": 4.0,
    "whiteout": 3.0,
    "new_place": 1.0,
    "place_change": 0.5,
    "grid": 0.0,
}

MILESTONE_WORDS = {
    "left_house": "left the house",
    "starter_obtained": "got the first Pokémon",
    "rival_battle_done": "the first battle with the rival was over",
    "reached_viridian_city": "reached Viridian City",
    "parcel_obtained": "got Oak's Parcel",
    "pokedex_obtained": "got the Pokédex",
    "reached_pewter_city": "reached Pewter City",
    "boulder_badge": "won the Boulder Badge",
}

OUTCOME_PATTERNS = [
    (re.compile(r"the battle ended: you won"), "won"),
    (re.compile(r"the battle ended: you lost"), "lost"),
    (re.compile(r"the battle ended: the Pokémon was caught"), "caught"),
    # WP7.93 names the species, and says when it fled before the move or after a ball
    (re.compile(r"the battle ended: the wild [^,;:!?]+? fled|the wild [^,;:!?]+? (?:broke free, then fled|fled before it "
                r"was used): the battle ended"), "the wild Pokémon fled"),
    (re.compile(r"the battle ended: you teleported away"), "teleported away"),
    (re.compile(r"the battle ended: the wild .+? teleported away"), "the wild Pokémon teleported away"),
    (re.compile(r"the battle ended: the wild .+? blew .+? out of the battle"), "blown out of the battle"),
    (re.compile(r"the battle ended: your .+? blew the wild .+? away"), "blew the wild Pokémon away"),
    (re.compile(r"the battle ended: you forfeited"), "forfeited"),
    (re.compile(r"the battle ended in a draw"), "draw"),
    (re.compile(r"you got away from the battle"), "ran"),
]
WHITEOUT = re.compile(r"You whited out and were taken to ([^.]+)\.")
WHITEOUT_TEXT = re.compile(r"\b(whited|blacked) out!")
SPEAKER = re.compile(r"^([A-Z][A-Z0-9 .'éÉ&♂♀-]{1,20}):\s*(.+)$")
WOULD_BATTLE = re.compile(r"^(.+?) would like to battle!$")
DEFEATED = re.compile(r"^Player defeated (.+?)!")
BATTLE_INTRO = re.compile(r"^(Wild .+ appeared!|.+ would like to battle!|Go! .+!)$")
TAG = re.compile(r"\s*\[[^\]]*\]\s*$")
CURE_ITEMS = {"antidote", "parlyz heal", "awakening", "burn heal", "ice heal", "full heal", "full restore",
              "lava cookie", "old gateau", "heal powder", "rage candy bar"}
"""Items that end a status condition (lower case)."""
WOKE_LOOKAHEAD = 6
"""A white-out's destination is the place of the first turn within this many turns that is not the place it happened in."""


def flat(text: Any) -> str:
    return " ".join(str(text or "").split())


def cut(text: Any, limit: int) -> str:
    s = flat(text)
    return s if len(s) <= limit else s[: max(1, limit - 1)].rstrip() + "…"


def norm(text: str) -> str:
    return re.sub(r"\d+", "#", flat(text).lower())


def area_of(place: str | None) -> str | None:
    return place.split(" - ")[0] if place else None


def plural(n: int, word: str, many: str | None = None) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {many or word + 's'}"


def span_text(a: int, b: int) -> str:
    return f"turn {a}" if a == b else f"turns {a} to {b}"


# ---------------------------------------------------------------------------------------------
# One turn, read from its record
# ---------------------------------------------------------------------------------------------


@dataclass
class Member:
    key: str
    species: str
    name: str
    level: int | None
    hp: int | None
    max_hp: int | None
    status: tuple[str, ...]


@dataclass
class Turn:
    turn: int
    run: str = ""
    place: str | None = None
    mode: str | None = None
    x: int | None = None
    y: int | None = None
    actions: str = ""
    feedback: str = ""
    seen: list[str] = field(default_factory=list)
    comment: str | None = None
    said: str | None = None
    milestones: list[str] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    nudge: str | None = None
    escalation: str | None = None
    reflection: dict[str, Any] | None = None
    changes: list[dict[str, Any]] = field(default_factory=list)
    opposing: list[tuple[str, Any]] = field(default_factory=list)
    trainer: bool = False
    party: list[Member] | None = None
    bag: dict[str, int] | None = None
    money: int | None = None
    target: str | None = None
    target_followed: bool = False
    explore: bool = False
    ladder: dict[str, Any] | None = None
    operator: list[str] = field(default_factory=list)
    skipped: str | None = None
    stop: str | None = None
    goals_prompt: list[str] | None = None
    player: str | None = None


def actions_text(actions: Any) -> str:
    out = []
    for a in actions or []:
        if not isinstance(a, dict):
            out.append(str(a))
        elif "walk_to" in a:
            out.append(f"walk_to ({a['walk_to'][0]},{a['walk_to'][1]})" if isinstance(a["walk_to"], list) and len(a["walk_to"]) == 2 else "walk_to")
        elif "go_to" in a:
            out.append(f'go_to "{a["go_to"]}"')
        elif "choose" in a:
            out.append(f'choose "{a["choose"]}"')
        elif "explore" in a:
            out.append("explore")
        elif "turn" in a:
            out.append(f"turn {a['turn']}")
        else:
            n = a.get("count", 1)
            out.append(f"{str(a.get('button', '?')).upper()}" + (f" x{n}" if n and n != 1 else ""))
    return ", ".join(out)


def _reply(raw: Any) -> dict[str, Any]:
    text = str(raw or "").strip()
    if not text.startswith("{"):
        m = re.search(r"\{.*\}", text, re.S)
        text = m.group(0) if m else ""
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _party(facts: dict[str, Any]) -> list[Member] | None:
    if facts.get("retry_advised"):
        return None
    members = []
    for p in facts.get("party") or []:
        if not isinstance(p, dict):
            continue
        if p.get("state") not in (None, "ok"):
            return None
        key = f"{p.get('personality')}:{p.get('ot_id')}"
        members.append(Member(key, str(p.get("species") or "?"), str(p.get("nickname") or p.get("species") or "?"),
                              p.get("level"), p.get("hp"), p.get("max_hp"), tuple(p.get("status_names") or ())))
    return members or None


def _bag(facts: dict[str, Any]) -> dict[str, int] | None:
    snap = facts.get("snapshot")
    if not isinstance(snap, dict) or not isinstance(snap.get("bag"), dict):
        return None
    out: dict[str, int] = {}
    for items in snap["bag"].values():
        for it in items or []:
            if isinstance(it, dict) and it.get("name"):
                out[str(it["name"])] = out.get(str(it["name"]), 0) + int(it.get("quantity") or 0)
    return out


def _goals_from_prompt(prompt: str) -> list[str] | None:
    m = re.search(r"^## Your goals\n(.*?)(?:\n## |\Z)", prompt or "", re.S | re.M)
    if not m:
        return None
    goals = []
    for line in m.group(1).splitlines():
        g = re.match(r"^\d+\.\s+(.*)$", line)
        if g:
            goals.append(TAG.sub("", g.group(1)).strip())
    return goals


def _target_followed(actions: Any, target: str | None) -> bool:
    if not target:
        return False
    for a in actions or []:
        if not isinstance(a, dict):
            continue
        if "explore" in a:
            return True
        if isinstance(a.get("walk_to"), list) and len(a["walk_to"]) == 2 and f"({a['walk_to'][0]},{a['walk_to'][1]})" in target:
            return True
        if isinstance(a.get("go_to"), str) and a["go_to"].strip() and a["go_to"].strip().lower() in target.lower():
            return True
    return False


def _operator(record: dict[str, Any]) -> list[str]:
    out = []
    for op in (record.get("extra") or {}).get("operator") or []:
        if isinstance(op, dict) and not op.get("refused") and op.get("kind") not in ("pause", "resume", "save", "step", "release"):
            out.append(f"a person used the operator console ({op.get('kind')}" + (f": {cut(op.get('text') or op.get('goals'), 100)}" if op.get("text") or op.get("goals") else "") + ")")
    iv = record.get("intervention")
    if isinstance(iv, dict) and iv.get("kind") not in (None, "save", "quit"):
        out.append(f"a person intervened ({iv.get('kind')}: {cut(iv.get('detail'), 80)})")
    return out


def turn_from_record(record: dict[str, Any], run: str = "", keep_prompt_goals: bool = False) -> Turn:
    facts = record.get("facts") if isinstance(record.get("facts"), dict) else {}
    extra = record.get("extra") if isinstance(record.get("extra"), dict) else {}
    reply = _reply(record.get("reply_raw"))
    stuck = extra.get("stuck") if isinstance(extra.get("stuck"), dict) else {}
    place = extra.get("location") or facts.get("location")
    comment = None
    c = extra.get("comment")
    if isinstance(c, dict) and isinstance(c.get("text"), str) and c["text"].strip() and not c.get("repeated"):
        comment = flat(c["text"])
    elif isinstance(reply.get("comment"), str) and reply["comment"].strip():
        comment = flat(reply["comment"])
    changes = []
    k = extra.get("knowledge")
    changes += [x for x in (k.get("changes") if isinstance(k, dict) else k) or [] if isinstance(x, dict)]
    refl = extra.get("reflection") if isinstance(extra.get("reflection"), dict) else None
    if refl:
        changes += [dict(x, via="reflection") for x in refl.get("changes") or [] if isinstance(x, dict)]
    ladder = extra.get("ladder") if isinstance(extra.get("ladder"), dict) else None
    if ladder and not ladder.get("skipped"):
        changes += [dict(x, via="ladder") for x in ladder.get("changes") or [] if isinstance(x, dict)]
    else:
        ladder = None
    battle = facts.get("battle") if isinstance(facts.get("battle"), dict) else {}
    esc = extra.get("escalation")
    party = _party(facts)
    player = None
    for p in facts.get("party") or []:
        if isinstance(p, dict) and p.get("ot_name"):
            player = str(p["ot_name"])
            break
    return Turn(
        turn=int(record["turn"]),
        run=run,
        place=place if isinstance(place, str) and place else None,
        mode=record.get("mode") if isinstance(record.get("mode"), str) else facts.get("mode"),
        x=facts.get("x"),
        y=facts.get("y"),
        actions=actions_text(record.get("actions")),
        feedback=flat(record.get("feedback")),
        seen=[flat(t) for t in extra.get("seen_text") or [] if isinstance(t, str) and t.strip()],
        comment=comment,
        said=flat(reply["reasoning"]) if isinstance(reply.get("reasoning"), str) and reply["reasoning"].strip() else None,
        milestones=[str(m) for m in record.get("milestones_new") or []],
        notices=[str(e) for e in stuck.get("events") or []],
        nudge=flat(record.get("nudge")) or None,
        escalation=flat(esc.get("text")) if isinstance(esc, dict) and esc.get("text") else None,
        reflection=refl,
        changes=changes,
        opposing=[(str(o.get("name") or "?"), o.get("level")) for o in extra.get("opposing") or [] if isinstance(o, dict)],
        trainer=bool(battle.get("is_trainer")),
        party=party,
        bag=_bag(facts),
        money=facts.get("money") if isinstance(facts.get("money"), int) else None,
        target=extra.get("target_text") if isinstance(extra.get("target_text"), str) else None,
        target_followed=_target_followed(record.get("actions"), extra.get("target_text")),
        explore=bool(isinstance(extra.get("explore"), dict) and extra["explore"].get("used")),
        ladder=ladder,
        operator=_operator(record),
        skipped=(record.get("invalid_reason") or "no usable reply") if record.get("skipped") else None,
        stop=record.get("stop_event"),
        goals_prompt=_goals_from_prompt(record.get("prompt") or "") if keep_prompt_goals else None,
        player=player,
    )


def _run_model(run_dir: Path) -> str | None:
    try:
        data = tomllib.loads((run_dir / "config.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    model = data.get("model") if isinstance(data.get("model"), dict) else {}
    return str(model.get("name")) if model.get("name") else None


def trial_dir(path: str | Path) -> Path:
    p = Path(path)
    if (p / "turns.jsonl").is_file():
        return p
    trials = sorted(q for q in p.glob("trial_*") if (q / "turns.jsonl").is_file())
    if not trials:
        raise SystemExit(f"no turns.jsonl under {p}")
    return trials[-1]


def load_game(path: str | Path, *, first: int | None = None, last: int | None = None,
              all_models: bool = False) -> tuple[list[Turn], dict[str, Any]]:
    """Every turn of the game the trial belongs to, oldest first, and what is known about it."""
    chain, notes = follow_chain(trial_dir(path))
    runs = []
    for folder, limit in chain:
        runs.append({"run": folder.parent.name, "trial": folder.name, "model": _run_model(folder.parent), "last_used": limit})
    models = [r["model"] for r in runs]
    start_run = 0
    if not all_models and models and models[-1]:
        start_run = len(runs) - 1
        while start_run > 0 and models[start_run - 1] == models[-1]:
            start_run -= 1
        if start_run:
            notes.append(f"the runs before {runs[start_run]['run']} were played by another model ({runs[0]['model']}); "
                          "the book starts where this model took over (--all-models keeps them)")
    turns: list[Turn] = []
    before: list[tuple[int, str]] = []
    """Milestones of the game reached before the book starts (earlier models, or before ``first``)."""
    first_record = True
    last_seen = 0
    for i, (folder, limit) in enumerate(chain):
        lo = last_seen
        runs[i]["first_turn"] = None
        with open(folder / "turns.jsonl", encoding="utf-8") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except ValueError:
                    notes.append(f"{folder.parent.name}: a torn line was left out")
                    continue
                t = r.get("turn")
                if not isinstance(t, int) or t <= lo or (limit is not None and t > limit):
                    continue
                last_seen = max(last_seen, t)
                if i < start_run or (first is not None and t < first):
                    before += [(t, str(m)) for m in r.get("milestones_new") or []]
                    if i < start_run and runs[i]["first_turn"] is None:
                        runs[i]["first_turn"] = t
                    continue
                if last is not None and t > last:
                    continue
                turns.append(turn_from_record(r, folder.parent.name, keep_prompt_goals=first_record))
                first_record = False
                if runs[i]["first_turn"] is None:
                    runs[i]["first_turn"] = t
    meta = {"runs": runs[start_run:], "skipped_runs": runs[:start_run], "notes": notes,
            "model": models[-1] if models else None,
            "first_turn": turns[0].turn if turns else None, "last_turn": turns[-1].turn if turns else None,
            "player": next((t.player for t in turns if t.player), None),
            "milestones_before": before}
    return turns, meta


# ---------------------------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------------------------


@dataclass
class Event:
    turn: int
    kind: str
    text: str
    score: float
    place: str | None = None
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class Battle:
    first: int
    last: int
    place: str | None
    foes: list[tuple[str, Any]]
    trainer: bool
    trainer_name: str | None = None
    outcome: str | None = None
    quote: str | None = None
    team_before: str = ""
    team_after: str = ""

    def span(self) -> str:
        """The turns the battle took: "turns 202–209" ("turn 202" for one turn)."""
        return f"turn {self.first}" if self.first == self.last else f"turns {self.first}–{self.last}"

    def foe_text(self) -> str:
        return ", ".join(f"{n} Lv {lv}" if lv is not None else n for n, lv in self.foes) or "an unknown foe"

    def label(self) -> str:
        who = self.trainer_name or ("a trainer" if self.trainer else None)
        return f"{who} ({self.foe_text()})" if who else f"wild {self.foe_text()}"


def _team_short(party: list[Member] | None) -> str:
    if not party:
        return ""
    return ", ".join(f"{m.name} Lv {m.level} {m.hp}/{m.max_hp} HP" + (f" ({'/'.join(m.status)})" if m.status else "") for m in party)


def find_battles(turns: Sequence[Turn]) -> list[Battle]:
    battles: list[Battle] = []
    cur: Battle | None = None
    last_party: list[Member] | None = None
    for i, t in enumerate(turns):
        if t.party:
            last_party = t.party
        if t.mode == "battle" and cur is None:
            start = t.turn
            prev = turns[i - 1] if i else None
            name = None
            if prev is not None and prev.mode != "battle":
                for s in prev.seen:
                    m = WOULD_BATTLE.match(s)
                    if m:
                        name = m.group(1)
                if prev.seen and any("appeared" in s or "would like to battle" in s for s in prev.seen) or "battle started" in prev.feedback:
                    start = prev.turn
            cur = Battle(start, t.turn, t.place, [], t.trainer, name, team_before=_team_short(last_party))
        if cur is None:
            continue
        cur.last = t.turn
        cur.trainer = cur.trainer or t.trainer
        for n, lv in t.opposing:
            known = dict(cur.foes)
            if n not in known:
                cur.foes.append((n, lv))
        for j, s in enumerate(t.seen):
            m = WOULD_BATTLE.match(s)
            if m and not cur.trainer_name:
                cur.trainer_name = m.group(1)
            m = DEFEATED.match(s)
            if m:
                cur.trainer_name = cur.trainer_name or m.group(1)
                rest = [x for x in t.seen[j + 1:] if "got ¥" not in x and "for winning" not in x]
                if rest:
                    cur.quote = rest[0]
        outcome = next((o for pat, o in OUTCOME_PATTERNS if pat.search(t.feedback)), None)
        if outcome is not None or (t.mode != "battle"):
            cur.outcome = outcome
            nxt = turns[i + 1] if i + 1 < len(turns) else None
            cur.team_after = _team_short(nxt.party if nxt and nxt.party else t.party or last_party)
            battles.append(cur)
            cur = None
    if cur is not None:
        cur.team_after = _team_short(last_party)
        battles.append(cur)
    return battles


def _whiteout_turns(turns: Sequence[Turn]) -> set[int]:
    """The turns whose act ended in a white-out."""
    return {t.turn for t in turns if WHITEOUT.search(t.feedback) or any(WHITEOUT_TEXT.search(s) for s in t.seen)}


def _woke_in(turns: Sequence[Turn], i: int) -> str | None:
    """Where the player woke after the white-out of turn index ``i``: the place of the first turn after it
    that is not the place it happened in (the place label of a turn is where the player stood when its prompt
    was made, so the turn of the white-out and the one that clicks through the text still name the old place).
    The game's own message ("taken to X", newer logs) is used when no later turn shows it."""
    here = turns[i].place
    for t in turns[i + 1 : i + 1 + WOKE_LOOKAHEAD]:
        if t.place and t.place != here:
            return t.place
    m = WHITEOUT.search(turns[i].feedback)
    return m.group(1) if m else None


def _status_end(old: Member, mem: Member, lost: dict[str, int], before: Turn | None, white: set[int],
                at: int) -> str:
    """How a status condition ended, from the record only: a faint (the game clears the condition), a
    white-out, a cure item that left the bag, a Pokémon Center heal; "ended" when none of those shows."""
    if (mem.hp or 0) == 0:
        if any(abs(at - w) <= 2 for w in white):
            return "ended: fainted, and the party whited out"
        return "ended: the Pokémon fainted"
    if at in white:  # the white-out heals the party on the way to the Center
        return "ended: the party whited out and was healed at a Pokémon Center"
    cures = sorted(k for k in lost if k.lower() in CURE_ITEMS)
    if cures:
        return f"ended after {cures[0]} was used"
    healed = (mem.hp or 0) == (mem.max_hp or -1) and (old.hp or 0) < (old.max_hp or 0)
    if before is not None and (any("healed to perfect health" in s for s in before.seen)
                               or (healed and "Pokémon Center" in (before.place or ""))):
        return "ended: healed at a Pokémon Center"
    return "ended"


def find_events(turns: Sequence[Turn], battles: Sequence[Battle]) -> tuple[list[Event], dict[int, list[str]]]:
    """Everything that happened, as scored events, and the goals as they stood at each turn.

    A turn record's facts (place, party, bag, money) are read when its prompt is made, before its act; the
    act's own results (the text seen, the feedback, the milestones) are in the same record. So a change of the
    facts seen at turn N was made by the act of turn N-1, and its event is dated N-1: it then falls in the
    same turn as the text and the milestone that came with it (the parcel handed over, the level gained)."""
    white = _whiteout_turns(turns)
    events: list[Event] = []
    places: set[str] = set()
    areas: set[str] = set()
    texts: Counter = Counter()
    known: dict[str, Member] = {}
    bag: dict[str, int] | None = None
    money: int | None = None
    goals: list[str] = list(turns[0].goals_prompt or []) if turns else []
    goals_at: dict[int, list[str]] = {}
    prev_place: str | None = None
    status_since: dict[str, tuple[str, int]] = {}
    last_plan = ""
    for i, t in enumerate(turns):
        first_turn = i == 0
        at = turns[i - 1].turn if i else t.turn  # the act that made what this turn's facts show
        before = turns[i - 1] if i else None
        # places
        if t.place and t.place not in places:
            if not first_turn:
                new_area = area_of(t.place) not in areas
                events.append(Event(at, "new_area" if new_area else "new_place",
                                    f"first time in {t.place}", 40 if new_area else 18, t.place))
            places.add(t.place)
            areas.add(area_of(t.place) or "")
        elif t.place and prev_place and t.place != prev_place:
            pass
        prev_place = t.place or prev_place
        for m in t.milestones:
            events.append(Event(t.turn, "milestone", f"MILESTONE: {MILESTONE_WORDS.get(m, m)} ({m})", 100, t.place, {"name": m}))
        if t.turn in white:
            woke = _woke_in(turns, i)
            events.append(Event(t.turn, "whiteout", "whited out" + (f" and woke in {woke}" if woke else ""), 60, t.place))
        lost_now: dict[str, int] = {}
        if t.bag is not None and bag is not None:
            lost_now = {k: bag[k] - t.bag.get(k, 0) for k in bag if bag[k] > t.bag.get(k, 0)}
        # party
        if t.party:
            for mem in t.party:
                old = known.get(mem.key)
                if old is None:
                    if not first_turn and known:
                        events.append(Event(at, "joined", f"{mem.name} ({mem.species}, Lv {mem.level}) joined the team", 55, t.place))
                    known[mem.key] = mem
                    if mem.status:
                        status_since[mem.key] = (mem.status[0], at)
                    continue
                if old.species != mem.species:
                    events.append(Event(at, "evolved", f"{old.species} evolved into {mem.species}", 70, t.place))
                if old.level is not None and mem.level is not None and mem.level > old.level:
                    events.append(Event(at, "level", f"{mem.name} grew to Lv {mem.level}", 14, t.place, {"name": mem.name, "level": mem.level}))
                if mem.status != old.status:
                    if mem.status and not old.status:
                        events.append(Event(at, "status", f"{mem.name} got {mem.status[0]}", 16, t.place))
                        status_since[mem.key] = (mem.status[0], at)
                    elif not mem.status and old.status:
                        kind, since = status_since.pop(mem.key, (old.status[0], None))
                        how = _status_end(old, mem, lost_now, before, white, at)
                        events.append(Event(at, "status", f"{mem.name}'s {kind} {how}" + (f", {at - since} turns after it began" if since else ""), 16, t.place))
                known[mem.key] = mem
        # items and money
        if t.bag is not None:
            if bag is not None:
                gained = {k: v - bag.get(k, 0) for k, v in t.bag.items() if v > bag.get(k, 0)}
                lost = lost_now
                spent = (money - t.money) if (money is not None and t.money is not None) else 0
                if gained:
                    how = "bought" if spent > 0 and not lost else ("got" if not lost else "got")
                    text = f"{how} " + ", ".join(f"{k} x{v}" if v != 1 else k for k, v in gained.items()) + (f" for ¥{spent}" if how == "bought" else "")
                    events.append(Event(at, "item_gained", text, 30, t.place, {"items": gained, "how": how}))
                if lost:
                    sold = spent < 0
                    text = ("sold " if sold else "used or gave ") + ", ".join(f"{k} x{v}" if v != 1 else k for k, v in lost.items())
                    events.append(Event(at, "item_used", text, 14, t.place, {"items": lost}))
            bag = t.bag
        if t.money is not None:
            money = t.money
        # game text outside battle
        plain = [s for s in t.seen if not BATTLE_INTRO.match(s)]
        if t.mode != "battle" and plain:
            new = [s for s in plain if texts[norm(s)] == 0]
            for s in plain:
                texts[norm(s)] += 1
            if new:
                sp = SPEAKER.match(new[0])
                text = (f'{sp.group(1)} said "{cut(sp.group(2), 140)}"' if sp else f'text: "{cut(new[0], 140)}"')
                if len(new) > 1:
                    text += f' / "{cut(new[1], 100)}"'
                events.append(Event(t.turn, "talk", text, 22 if sp else 12, t.place, {"speaker": sp.group(1) if sp else None}))
            else:
                events.append(Event(t.turn, "talk_again", f'text seen before: "{cut(plain[0], 100)}" (seen {texts[norm(plain[0])]} times now)', 2, t.place))
        elif t.mode == "battle":
            for s in t.seen:
                mm = re.match(r"^(.+?) learned (.+?)!$", s)
                if mm:
                    events.append(Event(t.turn, "learned", f"{mm.group(1)} learned {mm.group(2)}", 30, t.place))
        # goals
        for c in t.changes:
            kind = c.get("kind")
            via = c.get("via")
            who = {"reflection": " (in a reflection)", "ladder": " (after the harness's questions)"}.get(via or "", "")
            if kind == "goals" and isinstance(c.get("new"), list):
                old = [str(g) for g in c.get("old") or goals]
                new = [str(g) for g in c["new"]]
                added = [g for g in new if g not in old]
                removed = [g for g in old if g not in new]
                reason = c.get("reason")
                for g in list(added):
                    twin = next((r for r in removed if r.lower() == g.lower() or is_rewording(r, g)), None)
                    if twin is not None:
                        added.remove(g)
                        removed.remove(twin)
                        if twin.lower() != g.lower():
                            events.append(Event(t.turn, "goal_reworded", f'reworded goal{who}: "{cut(twin, 80)}" → "{cut(g, 80)}"', 8, t.place))
                if added:
                    events.append(Event(t.turn, "goal_new", "wrote goal" + ("s" if len(added) > 1 else "") + who + ": " + "; ".join(f'"{cut(g, 90)}"' for g in added), 24, t.place))
                if removed:
                    plural_s = "s" if len(removed) > 1 else ""
                    listed = "; ".join(f'"{cut(g, 90)}"' for g in removed)
                    if reason == "done":  # the model's own claim: the game does not say a goal is done
                        text = f"the model marked goal{plural_s} finished{who} (its own claim, not checked against the game): {listed}"
                    else:
                        word = {"ladder_blocked": "set to wait (blocked)", "review_limit": "set aside by the harness"}.get(reason or "", "dropped")
                        text = f"{word} goal{plural_s}{who}: {listed}"
                    events.append(Event(t.turn, "goal_done" if reason == "done" else "goal_dropped", text, 22, t.place))
                goals = new
            elif kind == "refused" and c.get("reason") in ("also_listed",) and c.get("name"):
                events.append(Event(t.turn, "goal_held", f'tried to finish goal "{cut(c["name"], 80)}" while still listing it; it was kept', 6, t.place))
            elif kind == "next" and c.get("new") and norm(str(c["new"])) != last_plan:
                answer = any(t.notices for t in turns[max(0, i - 2) : i + 1])  # an answer to a notice says more
                events.append(Event(t.turn, "plan", f'said what it would do differently: "{cut(c["new"], 140)}"', 7 if answer else 2, t.place))
                last_plan = norm(str(c["new"]))
            elif kind in ("added", "replaced") and c.get("name") and c.get("new"):
                events.append(Event(t.turn, "memory", f'wrote in memory "{cut(c["name"], 40)}": {cut(c["new"], 120)}', 6, t.place))
            elif kind == "place_added" and c.get("new"):
                events.append(Event(t.turn, "memory", f"noted about {c.get('place') or 'this place'}: {cut(c['new'], 120)}", 6, t.place))
        goals_at[t.turn] = list(goals)
        # reflections, notices, help
        if t.reflection and t.reflection.get("reasoning"):
            why = t.reflection.get("event") or t.reflection.get("trigger") or ""
            events.append(Event(t.turn, "reflection", f'looking back ({cut(why, 60)}): "{cut(t.reflection["reasoning"], 260)}"', 20, t.place))
        if "escalation" in t.notices and (t.escalation or t.nudge):
            events.append(Event(t.turn, "escalation", f'escalation notice: "{cut(t.escalation or t.nudge, 200)}"', 9, t.place))
        if t.ladder:
            events.append(Event(t.turn, "ladder", f'the harness asked closed questions about goal "{cut(t.ladder.get("goal"), 80)}": outcome {t.ladder.get("outcome")}', 16, t.place))
        if t.explore:
            events.append(Event(t.turn, "explore", "used the explore action the harness offered", 10, t.place))
        if "you were walked around it" in t.feedback:
            events.append(Event(t.turn, "walked_around", "the harness walked it around a block: " + cut(t.feedback, 160), 3, t.place))
        for line in t.operator:
            events.append(Event(t.turn, "operator", line, 50, t.place))
    for b in battles:
        if b.trainer or b.outcome in ("lost", "caught"):
            out = {"won": "won", "lost": "lost", "caught": "caught it", "ran": "ran away"}.get(b.outcome or "", b.outcome or "not settled")
            text = f"battle with {b.label()} ({b.span()}): {out}"
            if b.quote:
                text += f' ("{cut(b.quote, 100)}")'
            score = 45 if b.trainer else (50 if b.outcome == "caught" else 40)
            events.append(Event(b.last, "battle", text, score, b.place, {"battle": b}))
    events.sort(key=lambda e: (e.turn, -e.score))
    return events, goals_at


# ---------------------------------------------------------------------------------------------
# News and stalls
# ---------------------------------------------------------------------------------------------


def news_points(turns: Sequence[Turn], events: Sequence[Event]) -> list[float]:
    """Per turn, how much was new: ground first stood on, places, text, the team, items, milestones.
    A stall is a long stretch where this stays near zero."""
    by_turn: dict[int, float] = Counter()
    weights = {"milestone": 5, "new_area": 5, "new_place": 3, "joined": 3, "evolved": 3, "level": 1,
               "item_gained": 1, "talk": 1, "battle": 0}
    for e in events:
        if e.kind == "battle":
            b = e.data.get("battle")
            if b is not None and b.trainer and b.outcome == "won":
                by_turn[e.turn] += 2
            elif b is not None and b.outcome == "caught":
                by_turn[e.turn] += 2
        else:
            by_turn[e.turn] += weights.get(e.kind, 0)
    tiles: set[tuple[Any, Any, Any]] = set()
    out = []
    for i, t in enumerate(turns):
        pts = by_turn.get(t.turn, 0.0)
        if t.mode != "battle" and t.place is not None and t.x is not None:
            key = (t.place, t.x, t.y)
            if key not in tiles and i:
                pts += 1
            tiles.add(key)
        out.append(float(pts))
    return out


@dataclass
class Stall:
    first: int
    last: int
    kind: str = "stall"
    """"stall": a long stretch with little new; "loop": a shorter one the harness's notices caught."""
    places: list[tuple[str, int]] = field(default_factory=list)
    """(place, turns spent there) most first."""
    entries: list[tuple[str, int]] = field(default_factory=list)
    """(place, times entered during the stall)."""
    loops: list[tuple[str, str, int]] = field(default_factory=list)
    """(A, B, times gone back and forth)."""
    goals_held: list[str] = field(default_factory=list)
    goals_start: list[str] = field(default_factory=list)
    goals_written: list[str] = field(default_factory=list)
    actions: list[tuple[str, int]] = field(default_factory=list)
    notices: dict[str, int] = field(default_factory=dict)
    notice_example: str | None = None
    reflections: int = 0
    battles: int = 0
    whiteouts: int = 0
    target_shown: int = 0
    target_followed: int = 0
    target_example: str | None = None
    voices: list[tuple[int, str]] = field(default_factory=list)
    ended_by: list[str] = field(default_factory=list)
    since_milestone: int | None = None
    group_first: int | None = None
    group_last: int | None = None

    @property
    def turns(self) -> int:
        return self.last - self.first + 1

    @property
    def main_place(self) -> str:
        return self.places[0][0] if self.places else "?"

    def to_json(self) -> dict[str, Any]:
        return {
            "kind": self.kind, "first": self.first, "last": self.last, "turns": self.turns, "main_place": self.main_place,
            "places": self.places, "entries": self.entries, "loops": self.loops, "goals_held": self.goals_held,
            "goals_start": self.goals_start, "goals_written": self.goals_written, "actions": self.actions,
            "notices": self.notices, "reflections": self.reflections, "battles": self.battles,
            "whiteouts": self.whiteouts, "target_shown": self.target_shown, "target_followed": self.target_followed,
            "voices": self.voices, "ended_by": self.ended_by, "turns_since_milestone": self.since_milestone,
            "stretch": [self.group_first, self.group_last],
        }


def quiet_spans(points: Sequence[float], window: int = STALL_WINDOW, quiet: float = STALL_QUIET,
                min_len: int = STALL_MIN, merge_gap: int = STALL_MERGE_GAP) -> list[tuple[int, int]]:
    """Index spans ``(i, j)`` covered by windows whose news is at most ``quiet``, trimmed to turns with
    no news at their ends, merged across short gaps, and at least ``min_len`` long."""
    n = len(points)
    if n < window:
        window = max(1, n)
    mark = [False] * n
    run = sum(points[:window])
    for i in range(0, n - window + 1):
        if i:
            run += points[i + window - 1] - points[i - 1]
        if run <= quiet:
            for k in range(i, i + window):
                mark[k] = True
    spans: list[list[int]] = []
    i = 0
    while i < n:
        if not mark[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and mark[j + 1]:
            j += 1
        a, b = i, j
        while a < b and points[a] > 0:
            a += 1
        while b > a and points[b] > 0:
            b -= 1
        if spans and a - spans[-1][1] <= merge_gap:
            spans[-1][1] = b
        else:
            spans.append([a, b])
        i = j + 1
    return [(a, b) for a, b in spans if b - a + 1 >= min_len]


def _smoothed_places(turns: Sequence[Turn], a: int, b: int, half: int = 20) -> list[str]:
    out = []
    for i in range(a, b + 1):
        lo, hi = max(a, i - half), min(b, i + half)
        c = Counter(turns[k].place or "?" for k in range(lo, hi + 1))
        out.append(c.most_common(1)[0][0])
    return out


def split_by_place(turns: Sequence[Turn], a: int, b: int, min_len: int = STALL_PLACE_MIN,
                   whiteouts: set[int] | None = None) -> list[tuple[int, int]]:
    """A stall cut where its main place changes for at least ``min_len`` turns, and after a white-out."""
    smooth = _smoothed_places(turns, a, b)
    segs: list[list[Any]] = []
    for k, p in enumerate(smooth):
        i = a + k
        if segs and segs[-1][2] == p and not (whiteouts and turns[i - 1].turn in whiteouts):
            segs[-1][1] = i
        else:
            segs.append([i, i, p])
    merged: list[list[Any]] = []
    for s in segs:
        if merged and (s[1] - s[0] + 1 < min_len) and not (whiteouts and turns[s[0] - 1].turn in whiteouts):
            merged[-1][1] = s[1]
        else:
            merged.append(s)
    # a short first piece joins the next one
    if len(merged) > 1 and merged[0][1] - merged[0][0] + 1 < min_len:
        merged[1][0] = merged[0][0]
        merged.pop(0)
    return [(s[0], s[1]) for s in merged]


def _top_actions(turns: Sequence[Turn], k: int = 4) -> list[tuple[str, int]]:
    c: Counter = Counter()
    shown: dict[str, str] = {}
    for t in turns:
        if t.mode != "battle" and t.actions and not t.skipped:
            c[t.actions.lower()] += 1
            shown.setdefault(t.actions.lower(), t.actions)
    return [(shown[a], n) for a, n in c.most_common(k) if n >= 3]


def _voice(t: Turn, limit: int = 220) -> str | None:
    text = t.comment or t.said
    return cut(text, limit) if text else None


HELD_SHARE = 0.9
"""A goal is "held" through a stretch when it (or a rewording of it) is listed on this share of its turns."""


def _same_goal(a: str, b: str) -> bool:
    return a.strip().lower() == b.strip().lower() or is_rewording(a, b)


def held_goals(lists: Sequence[Sequence[str]], share: float = HELD_SHARE) -> list[str]:
    """The goals listed (as written, or reworded) on at least ``share`` of the turns, in the wording
    used most; a goal taken off for a turn or two and written again still counts."""
    if not lists:
        return []
    out: list[str] = []
    seen: list[str] = []
    for goals in lists:
        for g in goals:
            if any(_same_goal(g, s) for s in seen):
                continue
            seen.append(g)
            hits = [next((x for x in other if _same_goal(g, x)), None) for other in lists]
            if sum(1 for h in hits if h is not None) >= share * len(lists):
                out.append(Counter(h for h in hits if h is not None).most_common(1)[0][0])
    return out


def describe_stall(turns: Sequence[Turn], a: int, b: int, events: Sequence[Event], goals_at: dict[int, list[str]],
                   last_milestone_before: int | None) -> Stall:
    part = turns[a : b + 1]
    s = Stall(part[0].turn, part[-1].turn)
    s.places = Counter(t.place or "?" for t in part).most_common()
    entries: Counter = Counter()
    pairs: Counter = Counter()
    for i in range(a, b + 1):
        if i > 0 and turns[i].place and turns[i - 1].place and turns[i].place != turns[i - 1].place:
            entries[turns[i].place] += 1
            pairs[tuple(sorted((turns[i - 1].place, turns[i].place)))] += 1
    s.entries = entries.most_common(6)
    s.loops = [(p, q, n) for (p, q), n in pairs.most_common(3) if n >= 4]
    lists = [goals_at.get(t.turn, []) for t in part]
    s.goals_start = list(lists[0]) if lists else []
    s.goals_held = held_goals(lists)
    written: list[str] = []
    for e in events:
        if s.first <= e.turn <= s.last and e.kind == "goal_new":
            written.append(f"turn {e.turn}: {e.text}")
    s.goals_written = written[:4]
    s.actions = _top_actions(part)
    notices: Counter = Counter()
    for t in part:
        for n in t.notices:
            notices[n] += 1
        if "escalation" in t.notices and s.notice_example is None:
            s.notice_example = cut(t.escalation or t.nudge, 300)
    s.notices = dict(notices)
    s.reflections = sum(1 for t in part if t.reflection)
    s.battles = sum(1 for i, t in enumerate(part) if t.mode == "battle" and (i == 0 or part[i - 1].mode != "battle"))
    s.whiteouts = sum(1 for e in events if e.kind == "whiteout" and s.first <= e.turn <= s.last)
    shown = [t for t in part if t.target]
    s.target_shown = len(shown)
    s.target_followed = sum(1 for t in shown if t.target_followed)
    if shown:
        s.target_example = cut(Counter(t.target for t in shown).most_common(1)[0][0], 220)
    voiced = [t for t in part if t.mode != "battle" and _voice(t)]
    if voiced:
        picks = [voiced[0], voiced[len(voiced) // 2], voiced[-1]]
        seen_turns = set()
        for t in picks:
            if t.turn not in seen_turns:
                s.voices.append((t.turn, _voice(t) or ""))
                seen_turns.add(t.turn)
    s.since_milestone = (s.first - last_milestone_before) if last_milestone_before is not None else None
    s.ended_by = what_ended(turns, b, events)
    return s


END_ORDER = ["milestone", "operator", "whiteout", "new_area", "went", "new_place", "joined", "evolved", "explore",
             "target", "ladder", "walked_around", "reflection", "plan", "goal_new", "goal_done", "goal_dropped",
             "battle", "talk", "item_gained"]
"""The kinds of event that may have ended a stall, most telling first."""


def what_ended(turns: Sequence[Turn], b: int, events: Sequence[Event], before: int = 8, after: int = 8) -> list[str]:
    """What happened around the end of the stall that ends at index ``b`` (from ``before`` turns
    before its last turn to ``after`` turns after), most telling kind first, then nearest. A guess
    from the record: the writer reads it as what happened, not as a proven cause."""
    if b + 1 >= len(turns):
        return ["nothing: the recording ends here"]
    lo, hi = turns[max(0, b - before)].turn, turns[min(len(turns) - 1, b + after)].turn
    end = turns[b].turn
    found: list[tuple[int, int, str]] = []

    def add(kind: str, turn: int, text: str) -> None:
        found.append((END_ORDER.index(kind), abs(turn - end), f"turn {turn}: {text}"))

    for e in events:
        if lo <= e.turn <= hi and e.kind in END_ORDER:
            add(e.kind, e.turn, e.text)
    stall_places = {t.place for t in turns[max(0, b - 60) : b + 1]}
    for t in turns[b + 1 : b + 1 + after]:
        if t.place and t.place not in stall_places:
            add("went", t.turn, f"went to {t.place}, which it had not been in during the stall")
            break
    for t in turns[max(0, b - before) : b + 1 + after]:
        if t.target_followed:
            add("target", t.turn, f"followed the harness's target line ({cut(t.target, 140)})")
            break
    found.sort()
    out: list[str] = []
    for _, _, text in found:
        if text not in out:
            out.append(text)
    return out[:4] or ["no single event: new ground came back little by little"]


def find_stalls(turns: Sequence[Turn], events: Sequence[Event], goals_at: dict[int, list[str]],
                points: Sequence[float] | None = None, earlier: Sequence[int] = (), *,
                window: int = STALL_WINDOW, quiet: float = STALL_QUIET, min_len: int = STALL_MIN) -> list[Stall]:
    """Long stretches with little new (``quiet_spans``), each cut where its main place changes or the
    player whited out (``split_by_place``). A piece much shorter than a stall (the walk back from a
    white-out, say) is not reported on its own."""
    points = list(points) if points is not None else news_points(turns, events)
    whiteouts = {e.turn for e in events if e.kind == "whiteout"}
    milestones = sorted(list(earlier) + [e.turn for e in events if e.kind == "milestone"])
    stalls: list[Stall] = []
    for a, b in quiet_spans(points, window=window, quiet=quiet, min_len=min_len):
        group = (turns[a].turn, turns[b].turn)
        for x, y in split_by_place(turns, a, b, min_len=min(STALL_PLACE_MIN, min_len), whiteouts=whiteouts):
            if y - x + 1 < min_len // 2:
                continue
            before = [m for m in milestones if m < turns[x].turn]
            st = describe_stall(turns, x, y, events, goals_at, before[-1] if before else None)
            st.group_first, st.group_last = group
            stalls.append(st)
    return stalls


def find_loops(turns: Sequence[Turn], events: Sequence[Event], goals_at: dict[int, list[str]],
               stalls: Sequence[Stall], earlier: Sequence[int] = (), *, gap: int = LOOP_GAP,
               lead: int = LOOP_LEAD) -> list[Stall]:
    """Shorter loops the harness noticed: notices (nudges, area notices, escalations) no more than
    ``gap`` turns apart, at least ``LOOP_NOTICES`` of them or one escalation, outside the stalls. The
    loop starts ``lead`` turns before its first notice (a notice looks back that far)."""
    index = {t.turn: i for i, t in enumerate(turns)}
    covered = set()
    for s in stalls:
        covered.update(range(s.first, s.last + 1))
    marks = [t.turn for t in turns if t.notices]
    clusters: list[list[int]] = []
    for m in marks:
        if clusters and m - clusters[-1][-1] <= gap:
            clusters[-1].append(m)
        else:
            clusters.append([m])
    milestones = sorted(list(earlier) + [e.turn for e in events if e.kind == "milestone"])
    out: list[Stall] = []
    for c in clusters:
        escalated = any("escalation" in turns[index[m]].notices for m in c)
        if len(c) < LOOP_NOTICES and not escalated:
            continue
        a = max(0, index[c[0]] - lead)
        b = index[c[-1]]
        if out and turns[a].turn <= out[-1].last:
            a = index[out[-1].last] + 1
        span = range(turns[a].turn, turns[b].turn + 1)
        if b <= a or sum(1 for t in span if t in covered) > len(span) // 2:
            continue
        while a < b and turns[a].turn in covered:  # never inside a stall: keep the part outside it
            a += 1
        k = a
        while k < b and turns[k + 1].turn not in covered:
            k += 1
        b = k
        if b - a + 1 < lead:
            continue
        before = [m for m in milestones if m < turns[a].turn]
        s = describe_stall(turns, a, b, events, goals_at, before[-1] if before else None)
        s.kind = "loop"
        out.append(s)
    return out


# ---------------------------------------------------------------------------------------------
# Chapters
# ---------------------------------------------------------------------------------------------


def boundary_candidates(turns: Sequence[Turn], events: Sequence[Event], stalls: Sequence[Stall],
                        grid: int = 10) -> dict[int, tuple[float, str]]:
    """Turn -> (strength, why) for a chapter starting at that turn."""
    first = turns[0].turn
    last = turns[-1].turn
    cand: dict[int, tuple[float, str]] = {}

    def put(turn: int, why: str) -> None:
        if turn <= first or turn > last:
            return
        s = BOUNDARY_STRENGTH[why]
        if turn not in cand or cand[turn][0] < s:
            cand[turn] = (s, why)

    valid = {t.turn for t in turns}
    for t in turns[::grid]:
        put(t.turn, "grid")
    for i in range(1, len(turns)):
        if turns[i].place != turns[i - 1].place:
            put(turns[i].turn, "place_change")
    for e in events:
        if e.kind == "milestone":
            nxt = next((t.turn for t in turns if t.turn > e.turn), None)
            if nxt is not None:
                put(nxt, "milestone")
        elif e.kind == "new_area":
            put(e.turn, "new_area")
        elif e.kind == "new_place":
            put(e.turn, "new_place")
        elif e.kind == "whiteout":
            nxt = next((t.turn for t in turns if t.turn > e.turn), None)
            if nxt is not None:
                put(nxt, "whiteout")
    for s in stalls:
        put(s.first, "stall_start")
        nxt = next((t.turn for t in turns if t.turn > s.last), None)
        if nxt is not None:
            put(nxt, "stall_end")
    return {k: v for k, v in cand.items() if k in valid}


def split_chapters(turns: Sequence[Turn], candidates: dict[int, tuple[float, str]], *, min_turns: int = 80,
                   max_turns: int = 400, ideal: int = 275) -> list[tuple[int, int, str]]:
    """The chapters as ``(first turn, last turn, why it starts there)``: the split that gains the most
    boundary strength for the least deviation from ``ideal`` turns, with no chapter shorter than
    ``min_turns`` or longer than ``max_turns`` (a game shorter than ``min_turns`` is one chapter)."""
    if not turns:
        return []
    index = {t.turn: i for i, t in enumerate(turns)}
    n = len(turns)
    if n <= min_turns:
        return [(turns[0].turn, turns[-1].turn, "start")]
    count = max(1, round(n / ideal))
    ideal_len = n / count
    starts = [0] + sorted(index[t] for t in candidates)
    strength = {0: 0.0, **{index[t]: s for t, (s, _) in candidates.items()}}
    why = {0: "start", **{index[t]: w for t, (_, w) in candidates.items()}}
    best: dict[int, tuple[float, int]] = {0: (0.0, -1)}
    ends = starts[1:] + [n]

    def cost(length: int) -> float:
        return LENGTH_WEIGHT * ((length - ideal_len) / ideal_len) ** 2 + CHAPTER_COST

    for e in ends:
        top: tuple[float, int] | None = None
        for s in starts:
            if s >= e or s not in best:
                continue
            length = e - s
            if length > max_turns:
                continue
            if length < min_turns and not (e == n and length >= min_turns // 2 and s != 0):
                continue
            gain = best[s][0] - cost(length) + (strength.get(e, 0.0) if e < n else 0.0)
            if top is None or gain > top[0]:
                top = (gain, s)
        if top is not None:
            best[e] = top
    if n not in best:  # no split fits the limits: cut evenly
        k = max(1, -(-n // max_turns))
        size = -(-n // k)
        return [(turns[i].turn, turns[min(n, i + size) - 1].turn, "start" if i == 0 else "even") for i in range(0, n, size)]
    cuts = []
    e = n
    while e > 0:
        s = best[e][1]
        cuts.append((s, e))
        e = s
    cuts.reverse()
    return [(turns[s].turn, turns[e - 1].turn, why.get(s, "grid")) for s, e in cuts]


# ---------------------------------------------------------------------------------------------
# Digests
# ---------------------------------------------------------------------------------------------


@dataclass
class Chapter:
    number: int
    first: int
    last: int
    why_start: str
    turns: list[Turn]
    events: list[Event]
    battles: list[Battle]
    stalls: list[Stall]
    goals_start: list[str]
    goals_end: list[str]
    since_milestone: int | None
    last_milestone: tuple[int, str] | None = None
    goals_held: list[str] = field(default_factory=list)
    digest: str = ""
    tokens: int = 0
    level: int = 0
    gist: str = ""
    after: list[Turn] = field(default_factory=list)
    """The turns just after the chapter (at most ``AFTER_TURNS``): their facts show how the chapter's last act ended."""


def _places_line(turns: Sequence[Turn]) -> str:
    spent = Counter(t.place or "?" for t in turns)
    entered: Counter = Counter()
    for i in range(1, len(turns)):
        if turns[i].place != turns[i - 1].place and turns[i].place:
            entered[turns[i].place] += 1
    parts = []
    for p, n in spent.most_common(8):
        parts.append(f"{p} ({n} turns" + (f", entered {plural(entered[p], 'time')}" if entered[p] else "") + ")")
    more = len(spent) - 8
    return "; ".join(parts) + (f"; and {more} more" if more > 0 else "")


def _route_line(turns: Sequence[Turn]) -> str:
    """The places in order with folded repeats, for the summary."""
    seq: list[str] = []
    for t in turns:
        if t.place and (not seq or seq[-1] != t.place):
            seq.append(t.place)
    if len(seq) <= 10:
        return " → ".join(seq)
    return " → ".join(seq[:5]) + f" → … ({len(seq) - 10} more moves) … → " + " → ".join(seq[-5:])


def _battle_summary(battles: Sequence[Battle]) -> list[str]:
    if not battles:
        return ["Battles: none."]
    wild = [b for b in battles if not b.trainer]
    trainers = [b for b in battles if b.trainer]
    lines = []
    if wild:
        species = Counter(n for b in wild for n, _ in b.foes[:1])
        outcomes = Counter(b.outcome or "not settled" for b in wild)
        lines.append(f"Wild battles: {len(wild)} (" + ", ".join(f"{s} x{n}" for s, n in species.most_common(6))
                     + (", …" if len(species) > 6 else "") + "); outcomes: " + ", ".join(f"{o} {n}" for o, n in outcomes.most_common()) + ".")
    if trainers:
        lines.append("Trainer battles: " + "; ".join(f"{b.span()}: {b.label()}, {b.outcome or 'not settled'}" for b in trainers[:8])
                     + (f"; and {len(trainers) - 8} more" if len(trainers) > 8 else "") + ".")
    return lines


def _team_line(turns: Sequence[Turn], which: str, after: Sequence[Turn] = ()) -> str:
    """The party at the start (the first turn's facts) or the end of the chapter. A turn's facts are read
    before its act, so the end is read from the first turn after the chapter (after a white-out, a heal, a
    level gained on the last turn); when the game ends with the chapter, the last turn's facts are the
    latest there are and the line says they were read before that turn's act."""
    if which == "start":
        return _team_short(next((t.party for t in turns if t.party), None)) or "unknown"
    party = next((t.party for t in after if t.party), None)
    if party:
        return _team_short(party)
    party = next((t.party for t in reversed(turns) if t.party), None)
    return (_team_short(party) + " (as of the start of the last turn; nothing is recorded after it)") if party else "unknown"


def _money_at_end(ch: "Chapter") -> tuple[int | None, bool]:
    """Money after the chapter's last act (from the next turn's facts), and whether it is the exact end."""
    money = next((t.money for t in ch.after if t.money is not None), None)
    if money is not None:
        return money, True
    return ch.turns[-1].money, False


def _items_line(events: Sequence[Event]) -> str | None:
    got: Counter = Counter()
    used: Counter = Counter()
    for e in events:
        if e.kind == "item_gained":
            got.update(e.data.get("items") or {})
        elif e.kind == "item_used":
            used.update(e.data.get("items") or {})
    if not got and not used:
        return None
    parts = []
    if got:
        parts.append("gained " + ", ".join(f"{k} x{v}" for k, v in got.most_common(8)))
    if used:
        parts.append("used, sold or gave " + ", ".join(f"{k} x{v}" for k, v in used.most_common(8)))
    return "Items: " + "; ".join(parts) + "."


def _goals_lines(ch: Chapter) -> list[str]:
    lines = ["Goals at the start: " + ("; ".join(f'"{g}"' for g in ch.goals_start) if ch.goals_start else "(none)") + "."]
    kinds = Counter(e.kind for e in ch.events if e.kind in ("goal_new", "goal_done", "goal_dropped"))
    if ch.goals_held:
        lines.append("Held through the chapter (listed on at least 90% of its turns): " + "; ".join(f'"{g}"' for g in ch.goals_held) + ".")
    if kinds:
        lines.append(f"Goal changes: {kinds.get('goal_new', 0)} writes of new goals, {kinds.get('goal_done', 0)} marked finished by the model (its own claim), {kinds.get('goal_dropped', 0)} dropped.")
    lines.append("Goals at the end: " + ("; ".join(f'"{g}"' for g in ch.goals_end) if ch.goals_end else "(none)") + ".")
    return lines


def _stall_block(s: Stall, d: int) -> list[str]:
    q = (220, 150, 100)[min(d, 2)]
    title = "Stall" if s.kind == "stall" else "Loop (shorter; the harness noticed it)"
    lines = [f"### {title}: {span_text(s.first, s.last)} ({s.turns} turns) in {s.main_place}"]
    if s.group_first is not None and (s.group_first, s.group_last) != (s.first, s.last):
        lines.append(f"- Part of a longer stretch with little new: turns {s.group_first} to {s.group_last} ({s.group_last - s.group_first + 1} turns).")
    if s.since_milestone is not None:
        lines.append(f"- It began {plural(s.since_milestone, 'turn')} after the last milestone.")
    lines.append("- Where: " + "; ".join(f"{p} {n} turns" for p, n in s.places[:5])
                 + (". Entered: " + "; ".join(f"{p} {n} times" for p, n in s.entries[:4]) if s.entries else "") + ".")
    if s.loops:
        lines.append("- Back and forth: " + "; ".join(f"{p} ↔ {r} ({n} crossings)" for p, r, n in s.loops) + ".")
    if s.goals_held:
        lines.append("- Goal held throughout (listed on at least 90% of its turns): " + "; ".join(f'"{g}"' for g in s.goals_held) + ".")
    elif s.goals_start:
        lines.append("- Goals at its start (changed during it): " + "; ".join(f'"{g}"' for g in s.goals_start) + ".")
    if s.goals_written and d < 2:
        lines.append("- Goals written during it: " + " | ".join(cut(g, q) for g in s.goals_written[:3]) + ".")
    if s.actions:
        lines.append("- Most repeated actions (outside battle): " + "; ".join(f'"{a}" {n} times' for a, n in s.actions) + ".")
    other = [f"{s.battles} battles"] + ([f"{s.whiteouts} white-outs"] if s.whiteouts else []) + [f"{s.reflections} reflections"]
    notes = ", ".join(f"{n} {k}" for k, n in sorted(s.notices.items())) or "none"
    lines.append(f"- Notices from the harness: {notes}. Also: {', '.join(other)}.")
    if s.notice_example and d < 2:
        lines.append(f'- An escalation notice read: "{cut(s.notice_example, q)}"')
    if s.target_shown:
        lines.append(f"- The harness's target line was shown on {s.target_shown} turns and followed on {s.target_followed}"
                     + (f'; most often: "{cut(s.target_example, q)}"' if s.target_example and d < 2 else "") + ".")
    for turn, text in s.voices:
        lines.append(f'- In its own words, turn {turn}: "{cut(text, q)}"')
    lines.append("- What happened as it ended (read from the record, most telling first): "
                 + " | ".join(cut(x, q + 40) for x in s.ended_by) + ".")
    return lines


def _voice_events(ch: Chapter, every: int) -> list[Event]:
    """The model's own words at intervals, so its voice runs through the chapter."""
    out = []
    next_turn = ch.first
    for t in ch.turns:
        if t.turn >= next_turn and t.mode != "battle" and t.comment:
            out.append(Event(t.turn, "voice", f'comment: "{t.comment}"', 10, t.place))
            next_turn = t.turn + every
    return out


def _turn_lines(ch: Chapter, picks: Sequence[Event], d: int) -> list[str]:
    q_said = (200, 130, 80, 0)[min(d, 3)]
    q_ev = (260, 180, 120, 90)[min(d, 3)]
    by_turn: dict[int, list[Event]] = {}
    for e in picks:
        by_turn.setdefault(e.turn, []).append(e)
    tmap = {t.turn: t for t in ch.turns}
    lines = []
    last_place = None
    for turn in sorted(by_turn):
        evs = sorted(by_turn[turn], key=lambda e: -e.score)
        t = tmap.get(turn)
        place = t.place if t else evs[0].place
        head = f"t{turn}" + (f" [{place}]" if place and place != last_place else "")
        last_place = place or last_place
        bits = [cut(e.text, q_ev) for e in evs]
        main = evs[0].kind
        if t is not None and main in ("milestone", "new_area", "whiteout", "joined", "evolved", "battle") and t.seen and d < 2:
            game = [s for s in t.seen[:3] if not any(s[:40] in b for b in bits)]
            if game:
                bits.append("game: " + " / ".join(f'"{cut(s, 100)}"' for s in game[:2]))
        if t is not None and q_said and main != "voice":
            if t.comment and not any(t.comment[:40] in b for b in bits):
                bits.append(f'comment: "{cut(t.comment, q_said)}"')
            elif t.said and main in ("milestone", "new_area", "goal_new", "goal_done", "goal_dropped", "battle", "whiteout"):
                bits.append(f'said: "{cut(t.said, q_said)}"')
        lines.append(f"- {head}: " + " | ".join(bits))
    return lines


def build_digest(ch: Chapter, max_tokens: int = 4000, target_words: int = 400, meta: dict[str, Any] | None = None) -> None:
    """Fill ``ch.digest`` (and ``tokens``, ``level``): the summary block, the stalls, then the turns
    worth telling, held to ``max_tokens`` estimated tokens. A long chapter is summarised harder."""
    meta = meta or {}
    n = ch.last - ch.first + 1
    in_battle = sum(1 for t in ch.turns if t.mode == "battle")
    skipped = sum(1 for t in ch.turns if t.skipped)
    notices = Counter(x for t in ch.turns for x in t.notices)
    reflections = sum(1 for t in ch.turns if t.reflection)
    milestones = [e for e in ch.events if e.kind == "milestone"]
    whiteouts = [e for e in ch.events if e.kind == "whiteout"]
    head = [
        f"# Chapter {ch.number}: {span_text(ch.first, ch.last)} ({n} turns)",
        "",
        "## Summary",
        f"- Player: {meta.get('player') or 'unknown'}; played by the model {meta.get('model') or 'unknown'}. The writer is asked for about {target_words} words.",
        f"- Turns: {ch.first} to {ch.last} ({n} turns; {in_battle} of them in battle"
        + (f"; {skipped} skipped for an unusable reply" if skipped else "") + ").",
        (f"- At the start, {plural(ch.since_milestone or 0, 'turn')} had passed since the last milestone "
         f"({MILESTONE_WORDS.get(ch.last_milestone[1], ch.last_milestone[1])}, turn {ch.last_milestone[0]})."
         if ch.last_milestone is not None else "- No milestone before this chapter."),
        "- Route: " + _route_line(ch.turns) + ".",
        "- Time spent: " + _places_line(ch.turns) + ".",
        "- New places: " + (", ".join(f"{e.place} (turn {e.turn})" for e in ch.events if e.kind in ("new_area", "new_place")) or "none") + ".",
        "- Milestones: " + (", ".join(f"{MILESTONE_WORDS.get(e.text.split('(')[-1].rstrip(')'), e.text)} (turn {e.turn})" for e in milestones) or "none") + ".",
        f"- Team at the start: {_team_line(ch.turns, 'start')}. At the end: {_team_line(ch.turns, 'end', ch.after)}.",
    ]
    team_events = [e for e in ch.events if e.kind in ("joined", "evolved", "learned")]
    if team_events:
        head.append("- Team changes: " + "; ".join(f"{e.text} (turn {e.turn})" for e in team_events[:8]) + ".")
    levels = [e for e in ch.events if e.kind == "level"]
    if levels:
        head.append(f"- Level-ups: {len(levels)} (" + ", ".join(f"Lv {e.data.get('level')} at turn {e.turn}" for e in levels[:10]) + (", …" if len(levels) > 10 else "") + ").")
    statuses = [e for e in ch.events if e.kind == "status"]
    if statuses:
        head.append("- Status: " + "; ".join(f"{e.text} (turn {e.turn})" for e in statuses[:6]) + (f"; and {len(statuses) - 6} more changes" if len(statuses) > 6 else "") + ".")
    head += ["- " + x for x in _battle_summary(ch.battles)]
    if whiteouts:
        head.append("- White-outs: " + "; ".join(f"turn {e.turn}, {e.text}" for e in whiteouts) + ".")
    items = _items_line(ch.events)
    if items:
        head.append("- " + items)
    end_money, exact = _money_at_end(ch)
    if ch.turns[0].money is not None and end_money is not None:
        head.append(f"- Money: ¥{ch.turns[0].money} at the start, ¥{end_money} at the end"
                    + ("" if exact else " (as of the start of the last turn)") + ".")
    head += ["- " + x for x in _goals_lines(ch)]
    head.append(f"- Harness notices: {notices.get('nudge', 0)} loop nudges, {notices.get('area', 0)} area notices "
                f"(little new for a while), {notices.get('escalation', 0)} escalations; {reflections} reflections.")
    real = [s for s in ch.stalls if s.kind == "stall"]
    loops = [s for s in ch.stalls if s.kind == "loop"]
    if real:
        head.append("- Stalls: " + "; ".join(f"{span_text(s.first, s.last)} ({s.turns} turns) in {s.main_place}" for s in real) + ". Details below.")
        stalled = sum(min(s.last, ch.last) - max(s.first, ch.first) + 1 for s in real)
        head.append(f"- Turns of this chapter spent stalled: {stalled} of {n}.")
    else:
        head.append("- Stalls: none.")
    if loops:
        head.append("- Shorter loops the harness noticed: " + "; ".join(f"{span_text(s.first, s.last)} ({s.turns} turns) in {s.main_place}" for s in loops) + ". Details below.")
    ops = [e for e in ch.events if e.kind == "operator"]
    if ops:
        head.append("- A person stepped in: " + "; ".join(f"turn {e.turn}: {e.text}" for e in ops[:4]) + ".")

    candidates = [e for e in ch.events if e.kind not in ("talk_again", "level", "status", "item_used")]
    candidates += [e for e in ch.events if e.kind == "level" and e.data.get("level", 0) % 5 == 0]
    spacing = max(15, n // 14)
    candidates += _voice_events(ch, spacing)
    # repeated texts and big repeats: one line each for the most repeated
    again: dict[str, list[Event]] = {}
    for e in ch.events:
        if e.kind == "talk_again":
            again.setdefault(norm(e.text.split(" (seen")[0]), []).append(e)
    for group in sorted(again.values(), key=len, reverse=True)[:2]:
        if len(group) >= 4:
            text = group[-1].text.split(" (seen")[0]
            candidates.append(Event(group[-1].turn, "repeat", f"{text} — seen {len(group)} times in this chapter", 12, None))
    # A long chapter is told with shorter quotes; the stall blocks may also push the wording down.
    level = next((k for k, limit in enumerate(LEVEL_TURNS) if n <= limit), len(LEVEL_TURNS))
    while True:
        stall_lines: list[str] = []
        for s in ch.stalls:
            stall_lines += _stall_block(s, level) + [""]
        fixed = "\n".join(head) + "\n\n" + ("## Stalls and loops\n\n" + "\n".join(stall_lines) if stall_lines else "")
        if estimate_tokens(fixed) <= max_tokens * 0.6 or level >= 3:
            break
        level += 1
    room = max_tokens - estimate_tokens(fixed) - 60
    picks: list[Event] = []
    lines: list[str] = []
    for e in sorted(candidates, key=lambda e: (-e.score, e.turn)):
        trial = _turn_lines(ch, picks + [e], level)
        if estimate_tokens("\n".join(trial)) > room:
            if e.score >= 40:
                continue
            break
        picks.append(e)
        lines = trial
    text = fixed + "\n## Turns worth telling\n\n" + ("\n".join(lines) if lines else "(none)") + "\n"
    dropped = len(candidates) - len(picks)
    if dropped:
        text += f"\n({dropped} smaller moments were left out to keep this digest short.)\n"
    while estimate_tokens(text) > max_tokens and "\n- t" in text:  # last resort: drop the last turn lines
        cut_at = text.rfind("\n- t")
        text = text[:cut_at] + "\n(more turns left out)\n"
    ch.digest, ch.tokens, ch.level = text, estimate_tokens(text), level


def gist(ch: Chapter) -> str:
    bits = []
    ms = [MILESTONE_WORDS.get(e.text.split("(")[-1].rstrip(")"), "") for e in ch.events if e.kind == "milestone"]
    if ms:
        bits.append("; ".join(m for m in ms if m))
    areas = [e.place for e in ch.events if e.kind == "new_area"]
    if areas:
        bits.append("first time in " + ", ".join(a for a in areas if a))
    trainers = [b for b in ch.battles if b.trainer]
    if trainers:
        bits.append(f"{len(trainers)} trainer battles")
    if any(e.kind == "evolved" for e in ch.events):
        bits.append(next(e.text for e in ch.events if e.kind == "evolved"))
    w = sum(1 for e in ch.events if e.kind == "whiteout")
    if w:
        bits.append(plural(w, "white-out"))
    for s in ch.stalls:
        bits.append(f"{'stalled' if s.kind == 'stall' else 'looped'} {s.turns} turns in {s.main_place} ({s.first}-{s.last})")
    if not bits:
        bits.append("travel in " + ", ".join(p for p, _ in Counter(t.place or "?" for t in ch.turns).most_common(2)))
    return "; ".join(bits)


# ---------------------------------------------------------------------------------------------
# The whole book
# ---------------------------------------------------------------------------------------------


def make_chapters(turns: Sequence[Turn], *, min_turns: int = 80, max_turns: int = 400, ideal: int = 275,
                  max_tokens: int = 4000, target_words: int = 400, meta: dict[str, Any] | None = None
                  ) -> tuple[list[Chapter], list[Stall], list[Event]]:
    meta = meta or {}
    earlier = list(meta.get("milestones_before") or [])
    battles = find_battles(turns)
    events, goals_at = find_events(turns, battles)
    stalls = find_stalls(turns, events, goals_at, earlier=[t for t, _ in earlier])
    loops = find_loops(turns, events, goals_at, stalls, earlier=[t for t, _ in earlier])
    cand = boundary_candidates(turns, events, stalls)
    spans = split_chapters(turns, cand, min_turns=min_turns, max_turns=max_turns, ideal=ideal)
    milestones = sorted(earlier + [(e.turn, e.data.get("name", "")) for e in events if e.kind == "milestone"])
    both = sorted(stalls + loops, key=lambda s: s.first)
    chapters = []
    for k, (a, b, why) in enumerate(spans, 1):
        part = [t for t in turns if a <= t.turn <= b]
        before = [m for m in milestones if m[0] < a]
        ch = Chapter(
            number=k, first=a, last=b, why_start=why, turns=part,
            events=[e for e in events if a <= e.turn <= b],
            battles=[x for x in battles if a <= x.last <= b],
            stalls=[s for s in both if s.first <= b and s.last >= a],
            goals_start=goals_at.get(a, []), goals_end=goals_at.get(b, []),
            since_milestone=(a - before[-1][0]) if before else None,
            last_milestone=before[-1] if before else None,
            goals_held=held_goals([goals_at.get(t.turn, []) for t in part]),
            after=[t for t in turns if b < t.turn <= b + AFTER_TURNS],
        )
        build_digest(ch, max_tokens=max_tokens, target_words=target_words, meta=meta)
        ch.gist = gist(ch)
        chapters.append(ch)
    return chapters, both, events


def cmd_chapters(args: argparse.Namespace) -> None:
    turns, meta = load_game(args.run_dir, first=args.first, last=args.last, all_models=args.all_models)
    if not turns:
        raise SystemExit("no turns to tell")
    for note in meta["notes"]:
        print("note:", note, file=sys.stderr)
    chapters, stalls, events = make_chapters(turns, min_turns=args.min_turns, max_turns=args.max_turns,
                                             ideal=args.turns_per_chapter, max_tokens=args.max_tokens,
                                             target_words=args.target_words, meta=meta)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("chapter_[0-9][0-9].md"):
        old.unlink()
    book = {
        "v": 1,
        "source": str(Path(args.run_dir).resolve()),
        "model": meta["model"], "player": meta["player"],
        "first_turn": meta["first_turn"], "last_turn": meta["last_turn"],
        "runs": meta["runs"], "runs_left_out": meta["skipped_runs"], "notes": meta["notes"],
        "settings": {"target_words": args.target_words, "min_turns": args.min_turns, "max_turns": args.max_turns,
                     "turns_per_chapter": args.turns_per_chapter, "max_tokens": args.max_tokens,
                     "stall_window": STALL_WINDOW, "stall_quiet": STALL_QUIET, "stall_min": STALL_MIN},
        "milestones": [{"turn": e.turn, "text": e.text} for e in events if e.kind == "milestone"],
        "stalls": [s.to_json() for s in stalls],
        "chapters": [],
    }
    for ch in chapters:
        name = f"chapter_{ch.number:02d}.md"
        (out / name).write_text(ch.digest, encoding="utf-8")
        book["chapters"].append({
            "number": ch.number, "first": ch.first, "last": ch.last, "turns": ch.last - ch.first + 1,
            "starts_at": ch.why_start, "gist": ch.gist,
            "places": [p for p, _ in Counter(t.place or "?" for t in ch.turns).most_common()],
            "milestones": [e.text for e in ch.events if e.kind == "milestone"],
            "stalls": [[s.first, s.last] for s in ch.stalls],
            "digest": name, "digest_tokens": ch.tokens, "digest_level": ch.level,
            "written": f"chapter_{ch.number:02d}.written.md",
        })
    (out / "chapters.json").write_text(json.dumps(book, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"{len(turns)} turns ({meta['first_turn']} to {meta['last_turn']}), {len(chapters)} chapters, {len(stalls)} stalls -> {out}")
    for ch in chapters:
        print(f"  {ch.number:2d}  {ch.first:5d}-{ch.last:<5d} ({ch.last - ch.first + 1:3d} turns, starts at {ch.why_start}, digest ~{ch.tokens} tokens): {ch.gist}")
    for s in stalls:
        held = "; ".join(s.goals_held) or "(goals changed)"
        print(f"  {s.kind} {s.first}-{s.last} ({s.turns}) in {s.main_place}; held: {cut(held, 90)}; ended by: {cut(s.ended_by[0], 110)}")


# ---------------------------------------------------------------------------------------------
# The writer's brief
# ---------------------------------------------------------------------------------------------

BRIEF_INTRO = """# Writing brief: one chapter of a story from a recorded game

You are turning part of the log of a real, recorded play-through into one chapter of a short book. A
language model played the Game Boy Advance game Pokémon FireRed through an emulator, one turn at a time:
each turn it saw the screen and some text about the game, wrote its reasoning and a short comment, and
pressed buttons. A harness around the game read the game's memory, told the model what its presses did,
and now and then gave it notices when it seemed stuck, or paused it to reflect.

You are given a digest of one chapter's turns. It begins with a summary (the turn span, the places and
how long was spent in each, milestones, battles, the team, items, goals, notices and the stalls), then
gives each stall in detail (how long, where, the goal held, the actions repeated, the notices, the model's
own words at the start, middle and end, and what ended it), then lists the turns worth telling, each with
its turn number: what happened, the game's own text ("game:", or quoted after "said" for a person), the
model's comments ("comment:"), its reasoning ("said:"), its goals and its reflections ("looking back").
You may also be given "the story so far": one paragraph per earlier chapter.

The player character's name in the game is RED. The rival's name is BLUE. "MOM", "PROF. OAK" and others
speak in the game text exactly as quoted.

## Rules of fidelity (these matter most)
- Every event in the story happened in the digest, in the same order. Invent no event, battle, item, person,
  place, line of dialogue or outcome.
- Game dialogue you quote is the game's text, word for word (you may fix capitals to normal case).
- You may add what the record cannot hold: sensory detail of places the game shows (a town, a lab, grass),
  RED's feelings, small gestures, and the inner voice, as long as nothing contradicts the record.
- The player's mistakes and detours are part of the story: walking into the same wall, going in and out of a
  door, misreading a sign, a battle lost. Tell them truthfully; humour is welcome, mockery is not.
- Use the model's own "said" and "comment" lines as the source of RED's thoughts and intentions.
"""

STYLES = {
    "journal": """## Voice: the player's own journal
Write in the first person, as the AI player itself keeping a journal of this stretch of its game. It knows
what it is: a model that sees a picture of a screen and a few lines of text each turn, sends some button
presses, and waits to see what they did. The boy in the picture is RED; the journal's "I" is the one deciding
where he walks. It can count its turns, and it does. It is candid about its mistakes and wry about them, never
self-pitying and never mocking. Its thoughts at the time come from its own "said" and "comment" lines; it may
look back on them with hindsight, but it never claims to have known then what it learned later. The harness's
notices and reflections are part of its world: it can say what the harness told it and what it did with that.
Past tense, plain sentences, Markdown only for the title (`## ...`) and italics for quoted game text.
""",
    "novel": """## Voice: a short novel
Write in the third person, past tense, close on RED's point of view, warm and lightly humorous, the way a good
middle-grade adventure novel reads. RED's thoughts come from the model's "said" and "comment" lines.
Markdown only for the title (`## ...`) and italics.
""",
}

BRIEF_FORM = """## Length and weight
- The chapter is about {words} words: no fewer than {low} and never more than {high}. The limit is firm. A
  chapter can cover hundreds of turns, so most of the digest will not make it in; choose.
- Compress plain travel to a clause ("I crossed Route 3 in twenty turns"). Wild battles that went as expected
  are a number, not a scene ("eleven wild battles, all won").
- Give stalls their weight in proportion to how they felt, with their numbers: how many turns, where, which
  goal was held, what was tried, what the harness said, what finally broke it ("I spent 190 turns walking the
  same corridor of B2F, sure the exit was just past the next turn."). A stall of hundreds of turns is the
  centre of its chapter, not a footnote; a short one is a sentence. The digest's "what happened as it ended"
  lists what happened near a stall's end, most telling first; it is not proof of which one ended it, so tell
  what happened in its order and do not claim a cause the record does not show.
- The summary's numbers come from the game's memory. Where the model's own words disagree with them (it
  thought it was cornered, or healed, or somewhere else), the numbers are right; the journal may notice the gap.
- Keep the turn numbers to the few that matter; the counts carry the story.

## Continuity
- If you are given the story so far, continue from it: do not retell it, and do not contradict it.
- Start where this chapter starts; end where it ends. Do not foreshadow what the digest does not show.

## Form of your answer
Write exactly this, and nothing else:

```
## <a short chapter title>

<the chapter, about {words} words>

---
Summary: <one paragraph of 50 to 90 words: what happened in this chapter, in the third person, plain and
factual, with the numbers that matter. It is given to the writer of the next chapter as the story so far.>

Turns used:
- Paragraph 1: turns <a>-<b>
- Paragraph 2: ...
```
"""


def written_parts(text: str) -> dict[str, Any]:
    """A written chapter's title, body and summary (a fence the writer copied from the brief is dropped)."""
    lines = [line for line in text.strip().splitlines() if not line.strip().startswith("```")]
    title = None
    body_lines: list[str] = []
    rest: list[str] = []
    seen_rule = False
    for line in lines:
        if title is None and line.startswith("## "):
            title = line[3:].strip()
            continue
        if not seen_rule and line.strip() == "---":
            seen_rule = True
            continue
        (rest if seen_rule else body_lines).append(line)
    summary = None
    m = re.search(r"^Summary:\s*(.*?)(?:\n\s*\n|\nTurns used:|\Z)", "\n".join(rest), re.S | re.M)
    if m:
        summary = flat(m.group(1))
    return {"title": title, "body": "\n".join(body_lines).strip(), "summary": summary}


def story_so_far(book: Path, number: int) -> list[str]:
    out = []
    for k in range(1, number):
        path = book / f"chapter_{k:02d}.written.md"
        if not path.is_file():
            out.append(f"- Chapter {k}: (not written yet)")
            continue
        parts = written_parts(path.read_text(encoding="utf-8"))
        out.append(f"- Chapter {k}" + (f", {parts['title']}" if parts["title"] else "") + f": {parts['summary'] or '(no summary given)'}")
    return out


def make_brief(style: str, words: int, book: Path | None = None, chapter: int | None = None) -> str:
    if style not in STYLES:
        raise SystemExit(f"unknown style {style!r}; known: {', '.join(STYLES)}")
    text = BRIEF_INTRO + "\n" + STYLES[style] + "\n" + BRIEF_FORM.format(words=words, low=round(words * 0.85), high=round(words * 1.1))
    if book is not None and chapter is not None:
        info = json.loads((book / "chapters.json").read_text(encoding="utf-8"))
        chs = {c["number"]: c for c in info["chapters"]}
        if chapter not in chs:
            raise SystemExit(f"no chapter {chapter} in {book}")
        c = chs[chapter]
        text += f"\n# Chapter {chapter} of {len(chs)}: turns {c['first']} to {c['last']}\n\n## The story so far\n"
        text += ("\n".join(story_so_far(book, chapter)) if chapter > 1 else "(this is the first chapter)") + "\n\n"
        text += "## The digest of this chapter\n\n" + (book / c["digest"]).read_text(encoding="utf-8")
    return text


def cmd_brief(args: argparse.Namespace) -> None:
    text = make_brief(args.style, args.words, Path(args.book) if args.book else None, args.chapter)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(text, encoding="utf-8")
    print(f"{args.out}: ~{estimate_tokens(text)} tokens")


# ---------------------------------------------------------------------------------------------
# The book
# ---------------------------------------------------------------------------------------------


def _inline(text: str) -> str:
    s = html.escape(text, quote=False)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", s)
    s = re.sub(r"(?<![\w_])_(?!\s)(.+?)(?<!\s)_(?![\w_])", r"<em>\1</em>", s)
    return s


BOOK_CSS = """
:root { --bg: #fbf8f2; --fg: #2a2723; --muted: #7a7268; --rule: #e3dccf; }
@media (prefers-color-scheme: dark) { :root { --bg: #1d1b19; --fg: #e9e4dc; --muted: #a39b90; --rule: #3a3631; } }
body { background: var(--bg); color: var(--fg); margin: 0; font: 18px/1.65 Georgia, "Iowan Old Style", serif; }
main { max-width: 38rem; margin: 0 auto; padding: 3rem 16px 5rem; }
h1 { font-size: 2.2rem; line-height: 1.2; margin: 0 0 .4rem; }
.sub { color: var(--muted); margin: 0 0 2.5rem; font-style: italic; }
nav ol { padding-left: 1.4rem; color: var(--muted); } nav a { color: inherit; }
h2 { font-size: 1.45rem; margin: 3.5rem 0 .2rem; border-top: 1px solid var(--rule); padding-top: 2rem; }
.span { color: var(--muted); font-size: .9rem; margin: 0 0 1.4rem; letter-spacing: .02em; }
p { margin: 0 0 1.05rem; }
.missing { color: var(--muted); font-style: italic; }
"""


def cmd_assemble(args: argparse.Namespace) -> None:
    book = Path(args.dir)
    info = json.loads((book / "chapters.json").read_text(encoding="utf-8"))
    title = args.title or f"The journal of {str(info.get('model') or 'an AI player').split('/')[-1]}"
    sub = f"Pokémon FireRed, turns {info.get('first_turn')} to {info.get('last_turn')}"
    chapters = []
    for c in info["chapters"]:
        path = book / c["written"]
        parts = written_parts(path.read_text(encoding="utf-8")) if path.is_file() else None
        chapters.append((c, parts))
    out = Path(args.out)
    if out.suffix.lower() == ".html":
        body = [f"<h1>{html.escape(title)}</h1>", f'<p class="sub">{html.escape(sub)}</p>', "<nav><ol>"]
        for c, parts in chapters:
            name = (parts or {}).get("title") or f"Chapter {c['number']}"
            body.append(f'<li><a href="#ch{c["number"]}">{html.escape(name)}</a></li>')
        body.append("</ol></nav>")
        for c, parts in chapters:
            name = (parts or {}).get("title") or "(not written yet)"
            body.append(f'<h2 id="ch{c["number"]}">{c["number"]}. {html.escape(name)}</h2>')
            body.append(f'<p class="span">Turns {c["first"]} to {c["last"]}</p>')
            if parts and parts["body"]:
                for para in re.split(r"\n\s*\n", parts["body"]):
                    if para.strip():
                        body.append(f"<p>{_inline(flat(para))}</p>")
            else:
                body.append('<p class="missing">This chapter has not been written yet.</p>')
        page = ("<!doctype html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
                "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
                f"<title>{html.escape(title)}</title><style>{BOOK_CSS}</style></head>\n<body><main>\n"
                + "\n".join(body) + "\n</main></body></html>\n")
        out.write_text(page, encoding="utf-8")
    else:
        lines = [f"# {title}", "", f"*{sub}*", ""]
        for c, parts in chapters:
            name = (parts or {}).get("title") or "(not written yet)"
            lines += [f"## {c['number']}. {name}", "", f"*Turns {c['first']} to {c['last']}*", ""]
            lines += [parts["body"] if parts and parts["body"] else "*This chapter has not been written yet.*", ""]
        out.write_text("\n".join(lines), encoding="utf-8")
    written = sum(1 for _, p in chapters if p)
    print(f"{out}: {written} of {len(chapters)} chapters written")


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    c = sub.add_parser("chapters", help="chapter digests and chapters.json for a whole game")
    c.add_argument("run_dir", help="a run or trial folder (the runs it was resumed from are included)")
    c.add_argument("--out", required=True, help="folder for chapters.json and chapter_NN.md (never a run folder)")
    c.add_argument("--target-words", type=int, default=400)
    c.add_argument("--min-turns", type=int, default=80)
    c.add_argument("--max-turns", type=int, default=400)
    c.add_argument("--turns-per-chapter", type=int, default=275, help="the ideal chapter length in turns")
    c.add_argument("--max-tokens", type=int, default=4000, help="estimated tokens per digest")
    c.add_argument("--first", type=int, help="first turn to include")
    c.add_argument("--last", type=int, help="last turn to include")
    c.add_argument("--all-models", action="store_true", help="keep turns played by other models earlier in the chain")
    c.set_defaults(run=cmd_chapters)
    b = sub.add_parser("brief", help="the writer's brief (with --book and --chapter: the whole prompt for one chapter)")
    b.add_argument("--style", default="journal", choices=sorted(STYLES))
    b.add_argument("--words", type=int, default=400)
    b.add_argument("--out", required=True)
    b.add_argument("--book", help="a folder made by 'chapters'")
    b.add_argument("--chapter", type=int)
    b.set_defaults(run=cmd_brief)
    a = sub.add_parser("assemble", help="join chapter_NN.written.md files into one book")
    a.add_argument("dir")
    a.add_argument("--out", required=True, help="FILE.html or FILE.md")
    a.add_argument("--title")
    a.set_defaults(run=cmd_assemble)
    args = parser.parse_args(argv)
    if args.command == "brief" and (args.book is None) != (args.chapter is None):
        parser.error("--book and --chapter go together")
    args.run(args)


if __name__ == "__main__":
    main()
