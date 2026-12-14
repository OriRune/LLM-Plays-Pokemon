"""Memory that keeps what the player achieved and learned (WP8.61).

1. only a copy of the running status is refused, not what happened or was learned (refusals of the logged games)
2. the words of that refusal
3. ``prompt.knowledge_full = "archive"``: a full memory puts the entry unused longest away, and finds it again
"""
import json
from pathlib import Path

import pytest

from harness.core.config import ConfigError, PromptConfig
from harness.core.memory import Change, KnowledgeBase, copies_status
from harness.core.prompt import select_knowledge
from harness.core.reply import MemoryWrite
from harness.live.records import apply_change
from harness.live.state import MemChange
from tests.test_knowledge_loop import kb_reply, kb_run, records
from tests.test_loop import RIGHT, last_user_text

LOGGED = json.loads((Path(__file__).parent / "fixtures/wp861/refusals.json").read_text(encoding="utf-8"))
"""Writes the games refused as ``restates`` (game, turn, text, the facts shown); ``kept``: what the rule does now."""
FACTS = "Location: Town A\nPosition: x=6, y=4, facing up\nParty:\n1. Hero Lv 17, HP 40/52, Kick 12/35, Shout 38/40"


def W(name, text, basis=None):
    return MemoryWrite(name, text, basis)


# ---- 1. the rule ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("case", LOGGED, ids=lambda c: f"{c['g']}-{c['turn']}-{'kept' if c['kept'] else 'refused'}")
def test_logged_refusals(case):
    k = KnowledgeBase(restate_share=0.5)
    if case["name"] is None:
        [c] = k.add_place_note("here", case["text"], case["turn"], shown=case["facts"])
        assert (c.kind == "place_added") is case["kept"]
    else:
        [c] = k.apply(None, [W(case["name"], case["text"])], turn=case["turn"], shown=case["facts"])
        assert (c.kind == "added") is case["kept"] and (case["kept"] or c.reason == "restates")


def test_both_kinds_are_in_the_fixture():
    assert sum(c["kept"] for c in LOGGED) >= 15 and sum(not c["kept"] for c in LOGGED) >= 5


def test_the_rule_in_small():
    copies = lambda t: copies_status(t, FACTS)
    assert copies("Hero Lv 17, HP 40/52.")
    assert copies("Hero is at level 17, Lv 17, with Kick 12/35.")
    assert copies("Now at (6,4) in Town A.") and not copies("The shop in Town A is at (6,4).")
    assert copies("Kick has 12 PP.")
    assert not copies("Hero learned Kick in Town A and beat a foe with HP 40/52 left.")       # it happened
    assert not copies("Beds heal everyone in Town A. Doors open with A. HP 40/52.")           # most of it is no status
    assert not copies("Hero Lv 30, HP 88/99.")                                                # other numbers
    assert not copies("Town A has 17 houses.")                                                # a number by chance


# ---- 2. the words -----------------------------------------------------------------------------------------


def test_the_notice_is_true_of_amounts_shown_only_now():
    k = KnowledgeBase(restate_share=0.5)
    [c] = k.apply(None, [W("hero", "Hero Lv 17, HP 40/52.")], turn=3, shown=FACTS)
    assert c.notice == ('"hero" was not kept: it only says how things stand right now, and the facts show you that. '
                        "What happened and what you learned are kept.")
    [c] = k.add_place_note("Town A", "Position x=6, y=4.", 3, shown=FACTS)
    assert c.notice.startswith("Your place note was not kept: it only says how things stand right now")


# ---- 3. a full memory ------------------------------------------------------------------------------------


def full(when="archive", cap=3, path=None):
    k = KnowledgeBase(cap, when_full=when, path=path)
    k.apply(None, [W("inn", "The inn heals for free.")], turn=1)
    k.apply(None, [W("dragon", "The dragon sleeps in the cave.")], turn=2)
    k.apply(None, [W("bridge", "The bridge is guarded at night.")], turn=3)
    return k


def test_refuse_is_the_default_and_as_before(tmp_path):
    assert PromptConfig().knowledge_full == "refuse"
    k = full("refuse", path=tmp_path / "k.json")
    assert k.note_shown(["inn"], 9) == []
    [c] = k.apply(None, [W("boat", "A boat leaves at noon.")], turn=10)
    assert (c.kind, c.reason) == ("refused", "full") and "memory is full (3 entries)" in c.notice
    data = json.loads((tmp_path / "k.json").read_text())
    assert set(data) == {"v", "goals", "entries"} and all("used" not in e for e in data["entries"])
    with pytest.raises(ConfigError, match="knowledge_full"):
        PromptConfig(knowledge_full="drop")
    with pytest.raises(ValueError):
        KnowledgeBase(when_full="drop")


def test_the_entry_unused_longest_is_put_away_and_the_model_is_told_once():
    k = full()
    assert k.note_shown(["inn"], 5) == []                        # used later than the others
    added, away = k.apply(None, [W("boat", "A boat leaves at noon.")], turn=10)
    assert added.kind == "added" and added.notice is None
    assert (away.kind, away.name, away.old, away.reason) == ("archived", "dragon", "The dragon sleeps in the cave.", "full")
    assert away.notice == ('Your memory is full (3 entries), so "dragon" was put away. What is put away comes back when '
                           "it matches what you see or when you recall it by name.")
    assert [e.name for e in k.entries] == ["inn", "bridge", "boat"] and [e.name for e in k.archived] == ["dragon"]
    assert k.get("Dragon").text == "The dragon sleeps in the cave."
    shown, others = select_knowledge(k, "noon", 600)
    assert [e.name for e in shown] == ["boat"] and [e.name for e in others] == ["bridge", "inn"]


def test_one_put_away_comes_back_when_it_matches_or_is_recalled():
    k = full()
    k.apply(None, [W("boat", "A boat leaves at noon.")], turn=10)          # puts "inn" away
    shown, _ = select_knowledge(k, "You see an inn.", 600)
    assert [e.name for e in shown] == ["inn"]
    back, away = k.note_shown([e.name for e in shown], 11)
    assert (back.kind, back.name, back.new, back.reason) == ("restored", "inn", "The inn heals for free.", "matched")
    assert (away.kind, away.name, away.notice) == ("archived", "dragon", None)   # no write, so nothing is told
    shown, _ = select_knowledge(k, "nothing here", 600, ("dragon",))
    back = k.note_shown([e.name for e in shown], 12, ["dragon"])[0]
    assert (back.name, back.reason) == ("dragon", "recalled")
    assert k.get("dragon").written == 2                                     # as it was


def test_what_is_never_put_away():
    k = full()
    k.apply(["Find the inn"], (), turn=4)
    k.note_shown(["dragon"], 10)                                            # matched on this turn
    _, away = k.apply(None, [W("boat", "A boat leaves at noon.")], turn=10)
    assert away.name == "bridge"                                            # "inn" is older, but a goal names it
    k.note_shown(["dragon"], 11)
    [c] = k.apply(None, [W("bridge", "The bridge is open by day.")], turn=11)[:1]
    assert (c.kind, c.reason, c.old) == ("replaced", "archived", "The bridge is guarded at night.")
    k.note_shown(["dragon", "bridge"], 12)                                  # none left to put away: refused, nothing lost
    [c] = k.apply(None, [W("tower", "The tower has a bell.")], turn=12)
    assert (c.kind, c.reason) == ("refused", "full") and len(k) == 3


def test_writes_to_one_put_away():
    k = full()
    k.apply(None, [W("boat", "A boat leaves at noon.")], turn=10)           # "inn" away
    back, _ = k.apply(None, [W("inn", "The inn heals for free.")], turn=11)
    assert (back.kind, back.reason) == ("restored", "written") and "brought back 'inn'" in back.line()
    [c] = k.apply(None, [W("dragon", "")], turn=12)
    assert (c.kind, c.reason) == ("deleted", "archived") and k.get("dragon") is None and k.archived == ()


def test_the_file_keeps_the_archive_and_old_files_load(tmp_path):
    path = tmp_path / "k.json"
    k = full(path=path)
    k.note_shown(["inn"], 5)
    k.apply(None, [W("boat", "A boat leaves at noon.")], turn=10)
    data = json.loads(path.read_text())
    assert [e["name"] for e in data["archived"]] == ["dragon"]
    assert {e["name"]: e.get("used") for e in data["entries"]} == {"inn": 5, "bridge": None, "boat": None}
    for when in ("archive", "refuse"):                                      # a switch back loses nothing
        again = KnowledgeBase.load(path, 3, when_full=when)
        assert again.to_json() == data
        assert select_knowledge(again, "a dragon", 600)[0][0].name == "dragon"
    assert again.note_shown(["dragon"], 20) == [] and len(again.archived) == 1   # under "refuse" nothing moves
    old = {"v": 1, "goals": [], "entries": [{"name": f"e{i}", "text": f"Text {i}.", "written": i, "changed": i}
                                            for i in range(1, 7)]}
    path.write_text(json.dumps(old))
    k = KnowledgeBase.load(path, 3, when_full="archive")
    changes = k.apply(None, [W("new", "Something new.")], turn=9)           # over the cap already: one notice
    assert [c.name for c in changes] == ["new", "e1", "e2", "e3", "e4"] and len(k) == 3
    assert [bool(c.notice) for c in changes] == [False, True, False, False, False]
    assert '"e1" and 3 more were put away' in changes[1].notice


def test_watchers_follow():
    k = full()
    entries = {e.name: e.text for e in k.entries}
    changes = k.apply(None, [W("boat", "A boat leaves at noon.")], turn=10) + k.note_shown(["inn"], 11)
    for c in changes:
        line = MemChange.from_json(json.loads(json.dumps(c.to_json())))
        apply_change([], entries, line)
        assert c.line() and line.line() and "refused" not in c.line() + line.line()
    assert entries == {e.name: e.text for e in k.entries}
    assert Change(**changes[1].to_json()).line() == "put away 'inn' (memory full): The inn heals for free."


def test_in_the_loop(tmp_path):
    """Cap 1: the second entry puts the first away; "recall" brings it back, logged before the turn's own writes."""
    turns = [kb_reply(remember=[{"name": "first lesson", "text": "Zebras hide in the tall grass."}]),
             RIGHT,
             kb_reply(remember=[{"name": "second lesson", "text": "Owls fly at night."}]),
             kb_reply(recall=["first lesson"]), RIGHT, RIGHT]
    _, _, model, trial = kb_run(tmp_path, turns, reflection=False, budget=6,
                                prompt={"knowledge_max_entries": 1, "knowledge_full": "archive"})
    recs = records(trial)
    kinds = [[(c["kind"], c["name"]) for c in (r.extra.get("knowledge") or {}).get("changes", [])] for r in recs]
    assert kinds[2] == [("added", "second lesson"), ("archived", "first lesson")]
    assert kinds[4] == [("restored", "first lesson"), ("archived", "second lesson")]
    prompts = [last_user_text(c) for c in model.of("turn")]
    assert 'so "first lesson" was put away.' in prompts[3] and "put away" not in prompts[4]
    assert "- first lesson" not in prompts[3] and "- first lesson: Zebras hide in the tall grass." in prompts[4]
    saved = json.loads(trial.knowledge_path.read_text())
    assert [e["name"] for e in saved["archived"]] == ["second lesson"]


def test_continuations_know_the_change():
    """``tools/continue_from.py``: a log's refusal in the old words, told in the new ones or kept now."""
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
    import continue_from as cf
    old = ('Now at x=1. "hero" was not kept: it repeats what you are shown every turn. The old entry "hero" is still in '
           'your memory, unchanged: "HP 9/52.". If it is out of date, remove it by writing "hero" with an empty text.')
    new = old.replace("it repeats what you are shown every turn.",
                      "it only says how things stand right now, and the facts show you that. "
                      "What happened and what you learned are kept.")
    rec = lambda feedback, names: {"prompt": feedback + names, "extra": {"prompt_sections": [
        {"name": "feedback", "start": 0, "end": len(feedback)},
        {"name": "knowledge_names", "start": len(feedback), "end": len(feedback + names)}]}}
    for now, names, causes in ((new, "- inn", {"status_notice"}),
                               ("Now at x=1.", "- hero at the inn\n- inn", {"status_notice", "lesson_kept"})):
        found = cf.explain(cf.prompt_differences(rec(old, "- inn"), rec(now, names)))
        assert {d.cause for d in found} == causes, found
