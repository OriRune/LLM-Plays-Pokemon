"""WP8.24: tools/story_book.py on small made-up games: the quiet-span and stall finder, loops the
notices caught, held goals, battles, the chapter split, the digest's token cap, loading a chain of
runs played by two models, and the brief and book from written chapters. No emulator, no model."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load():
    spec = importlib.util.spec_from_file_location("story_book", ROOT / "tools" / "story_book.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["story_book"] = mod
    spec.loader.exec_module(mod)
    return mod


sb = _load()


# --- a made-up game ---------------------------------------------------------------------------


def record(turn, place="Town", x=0, y=0, *, mode="overworld", actions=None, feedback="Moved.", seen=None,
           comment=None, reasoning="I walk.", milestones=None, notices=None, changes=None, level=5, opposing=None,
           trainer=False, money=1000, bag=None, prompt=""):
    facts = {
        "location": place, "x": x, "y": y, "mode": mode, "money": money,
        "party": [{"state": "ok", "personality": 1, "ot_id": 2, "species": "Squirtle", "nickname": "SQUIRTLE",
                   "level": level, "hp": 20, "max_hp": 20, "status_names": [], "ot_name": "RED"}],
        "snapshot": {"bag": {"Items": [{"name": k, "quantity": v} for k, v in (bag or {"Potion": 1}).items()]}},
        "battle": {"is_trainer": trainer} if mode == "battle" else None,
    }
    extra = {
        "location": place, "seen_text": seen or [], "stuck": {"events": notices or []},
        "knowledge": {"changes": changes or []}, "opposing": opposing or [],
    }
    if comment:
        extra["comment"] = {"text": comment}
    return {
        "turn": turn, "mode": mode, "facts": facts, "extra": extra, "prompt": prompt,
        "reply_raw": json.dumps({"reasoning": reasoning}), "feedback": feedback,
        "actions": actions if actions is not None else [{"button": "RIGHT", "count": 3}],
        "milestones_new": milestones or [], "skipped": False, "stop_event": None, "nudge": None, "intervention": None,
    }


def turns_of(records):
    return [sb.turn_from_record(r, "run", keep_prompt_goals=(i == 0)) for i, r in enumerate(records)]


def stalled_game():
    """Turns 1-50 walk new ground in Town; 51-200 pace two tiles of Cave with area notices and one
    goal held; turn 201 reaches a milestone; 202-230 walk new ground in City."""
    recs = []
    goal = {"kind": "goals", "old": [], "new": ["Find the exit"], "turn": 1}
    for t in range(1, 51):
        recs.append(record(t, "Town", x=t, y=0, changes=[goal] if t == 1 else None))
    for t in range(51, 201):
        notices = ["area"] if t % 12 == 0 else (["escalation"] if t == 150 else [])
        acts = [{"button": "LEFT", "count": 3}] if t % 2 else [{"button": "RIGHT", "count": 3}]
        recs.append(record(t, "Cave", x=t % 2, y=5, actions=acts, notices=notices,
                           comment=f"Still looking for the exit ({t}).", reasoning="I try the other side."))
    recs.append(record(201, "Cave", x=1, y=5, milestones=["boulder_badge"], seen=["You got the BADGE!"]))
    for t in range(202, 231):
        recs.append(record(t, "City", x=t, y=9))
    return recs


# --- quiet spans and stalls -------------------------------------------------------------------


def test_quiet_spans_find_trim_merge_and_drop():
    pts = [1.0] * 30 + [0.0] * 80 + [1.0] + [0.0] * 5 + [1.0] * 30
    spans = sb.quiet_spans(pts, window=20, quiet=1, min_len=40, merge_gap=12)
    assert len(spans) == 1
    a, b = spans[0]
    assert pts[a] == 0 and pts[b] == 0          # trimmed to quiet ends
    assert a <= 31 and b >= 110                  # covers the quiet stretch, across the lone point
    assert sb.quiet_spans([0.0] * 30 + [1.0] * 50, window=20, quiet=1, min_len=40) == []  # too short


def test_stall_found_with_place_goal_actions_notices_and_end():
    turns = turns_of(stalled_game())
    battles = sb.find_battles(turns)
    events, goals_at = sb.find_events(turns, battles)
    stalls = sb.find_stalls(turns, events, goals_at)
    assert len(stalls) == 1
    s = stalls[0]
    assert 51 <= s.first <= 60 and 190 <= s.last <= 201
    assert s.main_place == "Cave"
    assert s.goals_held == ["Find the exit"]
    assert {a for a, _ in s.actions} >= {"LEFT x3", "RIGHT x3"}
    assert s.notices.get("area", 0) >= 10 and s.notices.get("escalation") == 1
    assert len(s.voices) == 3 and all("exit" in v for _, v in s.voices)
    assert any("MILESTONE" in x for x in s.ended_by)


def test_stall_split_where_the_main_place_changes():
    recs = [record(t, "Town", x=t) for t in range(1, 41)]
    recs += [record(t, "Cave", x=t % 2, y=1) for t in range(41, 141)]
    recs += [record(t, "Mine", x=t % 2, y=2) for t in range(141, 241)]
    recs += [record(t, "City", x=t, y=3) for t in range(241, 281)]
    turns = turns_of(recs)
    events, goals_at = sb.find_events(turns, sb.find_battles(turns))
    stalls = sb.find_stalls(turns, events, goals_at)
    assert [s.main_place for s in stalls] == ["Cave", "Mine"]
    assert stalls[0].group_first == stalls[1].group_first  # one stretch, told as two stalls
    assert any("Mine" in x for x in stalls[0].ended_by)


def test_loop_from_notices_outside_stalls():
    recs = []
    for t in range(1, 121):
        notices = ["nudge"] if t in (60, 66, 72) else []
        recs.append(record(t, "Town", x=t, y=0, notices=notices))
    turns = turns_of(recs)
    events, goals_at = sb.find_events(turns, sb.find_battles(turns))
    assert sb.find_stalls(turns, events, goals_at) == []
    loops = sb.find_loops(turns, events, goals_at, [])
    assert len(loops) == 1 and loops[0].kind == "loop"
    assert loops[0].first == 60 - sb.LOOP_LEAD and loops[0].last == 72
    assert loops[0].notices == {"nudge": 3}


def test_held_goals_tolerate_rewording_and_a_short_gap():
    lists = [["Find Oak in the lab"]] * 50 + [[]] * 2 + [["Find Oak in the lab now"]] * 48
    assert sb.held_goals(lists) == ["Find Oak in the lab"]
    assert sb.held_goals([["Find the exit"]] * 5 + [["Buy a potion"]] * 5) == []


# --- events -----------------------------------------------------------------------------------


def test_battles_wild_and_trainer_with_outcomes():
    recs = [
        record(1, seen=["Wild PIDGEY appeared!", "Go! SQUIRTLE!"], feedback="Walked 2 steps, then a battle started."),
        record(2, mode="battle", opposing=[{"name": "Pidgey", "level": 3}], feedback="Chose TACKLE and the turn played out."),
        record(3, mode="battle", opposing=[{"name": "Pidgey", "level": 3}],
               feedback="Chose TACKLE; along the way the battle ended: you won, and you can move again."),
        record(4, seen=["BUG CATCHER RICK would like to battle!"]),
        record(5, mode="battle", trainer=True, opposing=[{"name": "Weedle", "level": 6}]),
        record(6, mode="battle", trainer=True, opposing=[{"name": "Caterpie", "level": 6}],
               seen=["Player defeated BUG CATCHER RICK!", "Darn! I'm going to catch some stronger ones!"],
               feedback="Chose BUBBLE; along the way the battle ended: you won, and you can move again.", level=6),
        record(7, level=6),
    ]
    battles = sb.find_battles(turns_of(recs))
    assert [(b.first, b.last, b.outcome, b.trainer) for b in battles] == [(1, 3, "won", False), (4, 6, "won", True)]
    assert battles[1].trainer_name == "BUG CATCHER RICK"
    assert [n for n, _ in battles[1].foes] == ["Weedle", "Caterpie"]
    assert battles[1].quote.startswith("Darn!")
    events, _ = sb.find_events(turns_of(recs), battles)
    kinds = [e.kind for e in events]
    assert "battle" in kinds and "level" in kinds
    assert not any(e.kind == "talk" and "appeared" in e.text for e in events)  # battle intros are not talk


def test_goals_from_first_prompt_and_rewording_events():
    recs = [record(1, prompt="## Your goals\n1. Find Professor Oak  [written turn 3, while in Town]\n\n## Side goals\n(none)\n"),
            record(2, changes=[{"kind": "goals", "old": ["Find Professor Oak"], "new": ["Find Professor Oak now", "Get a Pokémon"]}]),
            record(3, changes=[{"kind": "goals", "old": ["Find Professor Oak now", "Get a Pokémon"], "new": ["Get a Pokémon"], "reason": "done"}])]
    turns = turns_of(recs)
    events, goals_at = sb.find_events(turns, [])
    assert goals_at[1] == ["Find Professor Oak"]
    assert sorted(e.kind for e in events if e.kind.startswith("goal")) == ["goal_done", "goal_new", "goal_reworded"]
    assert next(e.text for e in events if e.kind == "goal_new") == 'wrote goal: "Get a Pokémon"'
    assert goals_at[3] == ["Get a Pokémon"]


def test_whiteout_from_the_game_text_in_older_logs():
    recs = [record(1, "Forest", seen=["RED whited out!"]), record(2, "Center")]
    events, _ = sb.find_events(turns_of(recs), [])
    assert [e.text for e in events if e.kind == "whiteout"] == ["whited out and was taken to Center"]


# --- chapters and digests ---------------------------------------------------------------------


def test_split_chapters_cuts_at_strong_boundaries_within_limits():
    turns = turns_of([record(t, x=t) for t in range(1, 1001)])
    cand = {t: (0.0, "grid") for t in range(11, 1001, 10)}
    cand[301] = (10.0, "milestone")
    cand[651] = (6.0, "stall_start")
    chapters = sb.split_chapters(turns, cand, min_turns=80, max_turns=400, ideal=275)
    starts = [a for a, _, _ in chapters]
    assert 301 in starts and 651 in starts
    assert all(80 <= b - a + 1 <= 400 for a, b, _ in chapters)
    assert chapters[0][0] == 1 and chapters[-1][1] == 1000
    assert all(chapters[k][1] + 1 == chapters[k + 1][0] for k in range(len(chapters) - 1))


def test_split_chapters_scales_to_a_long_game():
    turns = turns_of([record(t, x=t) for t in range(1, 3001)])
    cand = {t: (0.0, "grid") for t in range(11, 3001, 10)}
    chapters = sb.split_chapters(turns, cand)
    assert 10 <= len(chapters) <= 12
    assert sb.split_chapters(turns[:60], {}) == [(1, 60, "start")]


def test_digest_held_to_its_token_cap_and_names_the_stall():
    recs = stalled_game()
    for r in recs[:50]:  # a lot to tell: new text on every early turn (texts differing only in numbers are one text)
        word = chr(65 + r["turn"] % 26) + chr(65 + r["turn"] // 26)
        r["extra"]["seen_text"] = [f"PERSON {word}: line {word} {'x' * 200}"]
        r["extra"]["comment"] = {"text": "c" * 300}
    turns = turns_of(recs)
    chapters, stalls, _ = sb.make_chapters(turns, min_turns=200, max_tokens=1500, meta={"player": "RED", "model": "m"})
    assert len(chapters) == 1 and len(stalls) == 1
    d = chapters[0].digest
    assert chapters[0].tokens <= 1500
    assert "### Stall: turns" in d and "Cave" in d and "Find the exit" in d
    assert "left out to keep this digest short" in d
    assert "boulder_badge" in d


def test_cmd_chapters_on_a_chain_of_two_models(tmp_path):
    runs = tmp_path / "runs"

    def make_run(name, model, recs, resumed=None):
        trial = runs / name / "trial_1"
        trial.mkdir(parents=True)
        (runs / name / "config.toml").write_text(f'[model]\nname = "{model}"\n', encoding="utf-8")
        (trial / "turns.jsonl").write_text("".join(json.dumps(r) + "\n" for r in recs), encoding="utf-8")
        if resumed:
            (trial / "trial.json").write_text(json.dumps({"resumed_from": resumed}), encoding="utf-8")

    make_run("r1", "big", [record(t, x=t, milestones=["left_house"] if t == 5 else None) for t in range(1, 21)])
    make_run("r2", "small", stalled_game()[20:], {"run": "r1", "trial": "trial_1", "turn": 20})
    turns, meta = sb.load_game(runs / "r2")
    assert turns[0].turn == 21 and meta["model"] == "small"
    assert meta["milestones_before"] == [(5, "left_house")]
    assert [r["run"] for r in meta["skipped_runs"]] == ["r1"]
    all_turns, _ = sb.load_game(runs / "r2", all_models=True)
    assert all_turns[0].turn == 1
    out = tmp_path / "book"
    sb.main(["chapters", str(runs / "r2"), "--out", str(out), "--min-turns", "60"])
    book = json.loads((out / "chapters.json").read_text(encoding="utf-8"))
    assert book["first_turn"] == 21 and book["chapters"]
    assert any(s["kind"] == "stall" for s in book["stalls"])
    for c in book["chapters"]:
        assert (out / c["digest"]).is_file()
    assert "since the last milestone (left the house, turn 5)" in (out / book["chapters"][0]["digest"]).read_text(encoding="utf-8")


# --- brief and book ---------------------------------------------------------------------------


def test_brief_story_so_far_and_assemble(tmp_path):
    book = tmp_path / "book"
    book.mkdir()
    (book / "chapters.json").write_text(json.dumps({
        "model": "provider/m", "first_turn": 1, "last_turn": 300,
        "chapters": [
            {"number": 1, "first": 1, "last": 150, "digest": "chapter_01.md", "written": "chapter_01.written.md"},
            {"number": 2, "first": 151, "last": 300, "digest": "chapter_02.md", "written": "chapter_02.written.md"},
        ]}), encoding="utf-8")
    (book / "chapter_01.md").write_text("# Chapter 1 digest\n", encoding="utf-8")
    (book / "chapter_02.md").write_text("# Chapter 2 digest\n", encoding="utf-8")
    (book / "chapter_01.written.md").write_text(
        "```\n## Next Door\n\nI walked *east*.\n\nThen west & back.\n\n---\nSummary: RED found Oak after 22 turns.\n\n"
        "Turns used:\n- Paragraph 1: turns 1-5\n```\n", encoding="utf-8")
    parts = sb.written_parts((book / "chapter_01.written.md").read_text(encoding="utf-8"))
    assert parts["title"] == "Next Door" and parts["summary"] == "RED found Oak after 22 turns."
    assert "Turns used" not in parts["body"]

    brief = sb.make_brief("journal", 400, book, 2)
    assert "never more than 440" in brief and "first person" in brief
    assert "- Chapter 1, Next Door: RED found Oak after 22 turns." in brief
    assert brief.rstrip().endswith("# Chapter 2 digest")
    plain = sb.make_brief("journal", 300)
    assert "Rules of fidelity" in plain and "The story so far" not in plain

    sb.main(["assemble", str(book), "--out", str(tmp_path / "b.html")])
    page = (tmp_path / "b.html").read_text(encoding="utf-8")
    assert "<title>The journal of m</title>" in page
    assert "<em>east</em>" in page and "west &amp; back" in page
    assert "Turns 151 to 300" in page and "not been written yet" in page
    sb.main(["assemble", str(book), "--out", str(tmp_path / "b.md"), "--title", "A Book"])
    md = (tmp_path / "b.md").read_text(encoding="utf-8")
    assert md.startswith("# A Book") and "## 1. Next Door" in md and "*Turns 1 to 150*" in md
