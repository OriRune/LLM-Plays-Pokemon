"""Memory that holds lessons (WP8.13): a basis on each entry, refusing writes that restate the
facts shown every turn, place notes (switch ``place_notes``) and the narrower reflection question.
Fake game and scripted models; no ROM, no emulator, no server."""
import json

import pytest

from harness.core.config import PRESETS, Config, ConfigError, HelpConfig, PromptConfig, load_config, parse_config
from harness.core.interfaces import Scenario
from harness.core.loop import run_trial
from harness.core.memory import (
    PLACE_NOTE_SAME_SHARE,
    Change,
    KnowledgeBase,
    is_note_rewording,
    parse_basis,
    restate_share,
)
from harness.core.prompt import (
    GUESSES_TITLE,
    PLACE_NOTES_TITLE,
    ReflectionReason,
    build_prompt,
    build_reflection_prompt,
    reflection_rules_text,
    rules_text,
    shown_every_turn,
)
from harness.core.reply import (
    REFLECTION_SCHEMA,
    InvalidReply,
    MemoryWrite,
    parse_reflection,
    parse_reply,
    reflection_schema,
    reply_schema,
)
from harness.core.runlog import RunLog, read_trial
from tests.test_knowledge import kb_config, refl_config, sample_kb, transcript
from tests.test_knowledge_loop import ReflectingGame, RoutingModel, kb_reply, records
from tests.test_loop import RIGHT, CorridorGame, last_user_text
from tests.test_prompt import ADAPTER_TEXT, check_snapshot, make_history, observation

FACTS = "Location: Town A\nPosition: x=6, y=4, facing up\nParty:\n1. Hero Lv 17, HP 40/52, Kick 12/35, Shout 38/40"


def W(name, text, basis=None):
    return MemoryWrite(name, text, basis)


# ---- the restate rule ---------------------------------------------------------------


def test_restate_share_counts_words_and_numbers_apart_and_skips_stop_words():
    assert restate_share("Hero Lv17, HP 40/52.", FACTS) == 1.0  # lv and 17 are two tokens
    assert restate_share("The hero is at x=6, y=4 and the shop is closed.", FACTS) == pytest.approx(5 / 9)  # hero, x, 6, y, 4 of hero, is, at, x, 6, y, 4, shop, closed
    assert restate_share("", FACTS) == 0.0 and restate_share("...", FACTS) == 0.0
    assert restate_share("Kick works well against birds.", "") == 0.0


def test_a_write_that_restates_the_facts_is_refused_logged_and_told():
    k = KnowledgeBase(restate_share=0.5)
    [c] = k.apply(None, [W("hero", "Hero Lv 17, HP 40/52, knows Kick and Shout.")], turn=3, shown=FACTS)
    assert (c.kind, c.reason, c.name, c.applied) == ("refused", "restates", "hero", False)
    assert c.share == 0.89 and c.new == "Hero Lv 17, HP 40/52, knows Kick and Shout."  # all but "knows"
    assert c.notice == '"hero" was not kept: it only says how things stand right now, and the facts show you that. What happened and what you learned are kept.'
    assert c.to_json()["share"] == 0.89 and "basis" not in c.to_json()
    assert "a copy of the status shown now (89%)" in c.line()
    assert len(k) == 0
    # a lesson is kept, at the same threshold
    [c] = k.apply(None, [W("kick", "Kick beats the birds in the woods in one or two hits.", "saw")], turn=4, shown=FACTS)
    assert c.kind == "added" and c.basis == "saw" and c.share is None


def test_a_rewrite_that_restates_is_refused_and_the_old_text_stays():
    k = KnowledgeBase(restate_share=0.5)
    k.apply(None, [W("woods", "The way north is blocked by trees; try the east side.")], turn=1, shown=FACTS)
    [c] = k.apply(None, [W("woods", "Position x=6, y=4, facing up.")], turn=2, shown=FACTS)
    assert c.kind == "refused" and c.old == "The way north is blocked by trees; try the east side."
    assert k.get("woods").text == "The way north is blocked by trees; try the east side."


def test_the_rule_is_off_at_zero_without_facts_and_for_deletions():
    off = KnowledgeBase(restate_share=0.0)
    [c] = off.apply(None, [W("hero", "Hero Lv 17, HP 40/52")], turn=1, shown=FACTS)
    assert c.kind == "added"
    on = KnowledgeBase(restate_share=0.5)
    [c] = on.apply(None, [W("hero", "Hero Lv 17, HP 40/52")], turn=1, shown="")
    assert c.kind == "added"
    [c] = on.apply(None, [W("hero", "")], turn=2, shown=FACTS)
    assert c.kind == "deleted"


def test_the_threshold_is_configurable_and_checked():
    assert PromptConfig().knowledge_restate_share == 0.5
    assert PromptConfig(knowledge_restate_share=0).knowledge_restate_share == 0.0
    for bad in (-0.1, 1.5, "half", True):
        with pytest.raises(ConfigError, match="knowledge_restate_share"):
            PromptConfig(knowledge_restate_share=bad)
    with pytest.raises(ValueError):
        KnowledgeBase(restate_share=2)


def test_shown_every_turn_is_the_facts_only_under_ram_facts():
    obs = observation(facts_text=FACTS)
    assert shown_every_turn(kb_config().help, obs) == FACTS
    assert shown_every_turn(kb_config(ram_facts=False).help, obs) == ""


# ---- the basis ----------------------------------------------------------------------


@pytest.mark.parametrize("raw,want", [("saw", "saw"), (" TOLD ", "told"), ("Guess", "guess"), ("maybe", None),
                                       ("", None), (None, None), (3, None), (["saw"], None), (True, None)])
def test_parse_basis_is_lenient(raw, want):
    assert parse_basis(raw) == want


def test_a_basis_never_makes_a_reply_invalid_and_other_extra_keys_still_do():
    body = {"reasoning": "r", "actions": [{"button": "A"}], "remember": [
        {"name": "a", "text": "x", "basis": "SAW"}, {"name": "b", "text": "y", "basis": 7},
        {"name": "c", "text": "z", "basis": "probably"}, {"name": "d", "text": "w"}]}
    parsed = parse_reply(json.dumps(body), knowledge=True)
    assert [w.basis for w in parsed.remember] == ["saw", None, None, None]
    body["remember"][0]["sure"] = True
    with pytest.raises(InvalidReply) as err:
        parse_reply(json.dumps(body), knowledge=True)
    assert err.value.reason == "extra_field"
    refl = parse_reflection(json.dumps({"reasoning": "r", "remember": [{"name": "a", "text": "x", "basis": "told"}]}))
    assert refl.remember[0].basis == "told"
    assert reply_schema(knowledge=True)["properties"]["remember"]["items"]["properties"]["basis"] == {"type": ["string", "null"]}


def test_the_basis_is_stored_saved_loaded_and_a_basis_change_alone_is_a_rewrite(tmp_path):
    k = KnowledgeBase(path=tmp_path / "knowledge.json")
    k.apply(None, [W("birds", "Kick is strong against birds.", "guess"), W("door", "The door is locked.")], turn=2)
    saved = json.loads((tmp_path / "knowledge.json").read_text())
    assert saved["entries"][0]["basis"] == "guess" and "basis" not in saved["entries"][1]
    [c] = k.apply(None, [W("birds", "Kick is strong against birds.", "saw")], turn=5)
    assert (c.kind, c.basis, c.old, c.new) == ("replaced", "saw", "Kick is strong against birds.", "Kick is strong against birds.")
    assert k.apply(None, [W("birds", "Kick is strong against birds.", "saw")], turn=6) == []
    loaded = KnowledgeBase.load(tmp_path / "knowledge.json")
    assert loaded.get("birds").basis == "saw" and loaded.get("door").basis is None
    data = json.loads((tmp_path / "knowledge.json").read_text())
    data["entries"][1]["basis"] = "rumour"
    (tmp_path / "knowledge.json").write_text(json.dumps(data))
    assert KnowledgeBase.load(tmp_path / "knowledge.json").get("door").basis is None


def guess_kb():
    k = sample_kb()
    k.apply(None, [W("Town A shop", "The shop in Town A may open in the morning.", "guess")], turn=12)
    return k


def test_guesses_are_shown_apart_with_their_turn(tmp_path):
    p = build_prompt(kb_config(), ADAPTER_TEXT, observation(facts_text="Location: Town A"), "Moved.", make_history(kb_config()),
                     knowledge=guess_kb())
    names = [n for n, _ in p.sections]
    assert names.index("knowledge") < names.index("guesses") < names.index("knowledge_names")
    guesses = dict(p.sections)["guesses"]
    assert guesses == f"## {GUESSES_TITLE}\n- Town A shop: The shop in Town A may open in the morning. (written on turn 12)"
    assert "Town A shop" not in dict(p.sections)["knowledge"]
    # none guessed: no section at all
    plain = build_prompt(kb_config(), ADAPTER_TEXT, observation(), "Moved.", make_history(kb_config()), knowledge=sample_kb())
    assert "guesses" not in [n for n, _ in plain.sections] and GUESSES_TITLE not in plain.text


def test_the_rules_explain_the_basis_and_say_what_wins_over_memory():
    with_facts = rules_text(False, ADAPTER_TEXT, knowledge=True, facts=True)
    assert '"basis": "saw"' in with_facts and '"basis": "told"}' in with_facts  # explained, and the example uses it
    assert "If your memory disagrees with the Facts, the Facts are right: correct the entry." in with_facts
    no_facts = rules_text(False, ADAPTER_TEXT, knowledge=True, facts=False)
    assert "Facts" not in no_facts
    assert "If your memory disagrees with what is on the screen, the screen is right: correct the entry." in no_facts
    assert "basis" not in rules_text(True, ADAPTER_TEXT)  # nothing without the knowledge base
    refl = reflection_rules_text(ADAPTER_TEXT, facts=True)
    assert '"basis": "told"}' in refl and "the Facts are right" in refl


def test_the_reflection_asks_the_narrower_question_and_lists_the_guesses():
    config = refl_config()
    p = build_reflection_prompt(config, ADAPTER_TEXT, observation(facts_text="Location: Town A"), guess_kb(), transcript(),
                                ReflectionReason(turns=3))
    task = dict(p.sections)["task"]
    assert "What did you learn in these turns that will still be true 100 turns from now?" in task
    assert f'Look at "{GUESSES_TITLE}"' in task and "Fix or delete any entry that turned out to be wrong." in task
    assert f"## {GUESSES_TITLE}\n- Town A shop" in p.text
    plain = build_reflection_prompt(config, ADAPTER_TEXT, observation(), sample_kb(), transcript(), ReflectionReason(turns=3))
    assert GUESSES_TITLE not in plain.text and "place_note" not in plain.text


# ---- place notes: the store ---------------------------------------------------------


def test_is_rewording():
    assert is_note_rewording("The stairs lead to a locked room.", "A locked room is where the stairs lead.")
    assert not is_note_rewording("The shop sells potions for 300.", "The shop sells antidotes for 100.")
    assert is_note_rewording("Exit north", "Exit north")
    assert not is_note_rewording("Dark", "Dark room with three people in it")  # one word is not enough to match
    assert is_note_rewording("...", "  ...  ")
    assert 0 < PLACE_NOTE_SAME_SHARE < 1


def test_place_notes_add_reword_cap_refuse_and_drop(tmp_path):
    k = KnowledgeBase(path=tmp_path / "knowledge.json", restate_share=0.5, place_notes_max=3)
    [c] = k.apply_place("Town A", "The well in the middle is dry.", 1)
    assert (c.kind, c.place, c.new) == ("place_added", "Town A", "The well in the middle is dry.")
    assert "noted on Town A" in c.line()
    k.apply_place("Town A", "The old man by the gate wants a drink.", 2)
    [c] = k.apply_place("Town A", "The well in the middle of town is dry.", 3)  # a rewording replaces, newest last
    assert (c.kind, c.old) == ("place_replaced", "The well in the middle is dry.")
    assert [n.text for n in k.place_notes("Town A")] == ["The old man by the gate wants a drink.", "The well in the middle of town is dry."]
    assert k.apply_place("Town A", "The well in the middle of town is dry.", 4) == []  # the same again: nothing
    k.apply_place("Town A", "The house on the left is empty.", 5)
    added, dropped = k.apply_place("Town A", "A boat waits at the east pier.", 6)  # past the cap: the oldest goes
    assert added.kind == "place_added" and (dropped.kind, dropped.reason, dropped.old) == ("place_dropped", "cap", "The old man by the gate wants a drink.")
    assert len(k.place_notes("Town A")) == 3 and k.place_notes("Town B") == () and k.place_notes(None) == ()
    [c] = k.apply_place("Town A", "Position x=6, y=4.", 7, shown=FACTS)
    assert (c.kind, c.reason, c.place, c.name) == ("refused", "restates", "Town A", None) and "a note on Town A" in c.line()
    [c] = k.apply_place(None, "Somewhere nice.", 7)
    assert (c.kind, c.reason) == ("refused", "no_place") and c.notice
    assert k.apply_place("Town A", "   ", 7) == []
    changes = k.apply_place("Town A", None, 8, drop=[1, 9, 1])
    assert [(c.kind, c.reason) for c in changes] == [("refused", "not_found"), ("place_dropped", "asked")]
    assert changes[1].old == "The well in the middle of town is dry."
    saved = json.loads((tmp_path / "knowledge.json").read_text())
    assert [n["text"] for n in saved["places"]["Town A"]] == ["The house on the left is empty.", "A boat waits at the east pier."]
    loaded = KnowledgeBase.load(tmp_path / "knowledge.json")
    assert loaded.places == k.places
    k.apply_place("Town A", None, 9, drop=[1, 2])
    assert "places" not in k.to_json() and "places" not in json.loads((tmp_path / "knowledge.json").read_text())


def test_a_long_note_is_cut_and_said():
    k = KnowledgeBase(place_note_tokens=5)
    [c] = k.apply_place("Town A", "The well in the middle of the town is dry and very deep.", 1)
    assert c.cut and c.new.endswith("...") and len(c.new) <= 20 and "cut short" in c.notice


def test_change_to_json_leaves_out_the_new_fields_while_they_are_none():
    assert set(Change("added", 1, name="a", new="b").to_json()) == {"kind", "turn", "name", "old", "new", "reason", "cut"}
    assert Change("place_added", 1, new="b", place="P").to_json()["place"] == "P"


# ---- place notes: switch, reply, prompt ---------------------------------------------


def test_the_switch_is_opt_in_and_needs_the_knowledge_base_and_the_facts(tmp_path):
    assert not any(values["place_notes"] for values in PRESETS.values())
    assert HelpConfig(preset="baseline", notes=False, knowledge_base=True, place_notes=True).place_notes
    with pytest.raises(ConfigError, match="place_notes needs help.knowledge_base"):
        HelpConfig(preset="baseline", place_notes=True)
    with pytest.raises(ConfigError, match="help.ram_facts"):
        HelpConfig(preset="baseline", notes=False, knowledge_base=True, ram_facts=False, place_notes=True)
    from pathlib import Path
    cfg = load_config(Path(__file__).resolve().parent.parent / "configs" / "kb_full_explore_strata.toml")
    assert cfg.help.place_notes and cfg.help.knowledge_base and cfg.help.ram_facts


def test_place_note_in_a_reply_only_with_the_switch():
    text = json.dumps({"reasoning": "r", "actions": [{"button": "A"}], "place_note": "  The well\nis dry. "})
    with pytest.raises(InvalidReply) as err:
        parse_reply(text, knowledge=True)
    assert err.value.reason == "extra_field"
    with pytest.raises(InvalidReply):
        parse_reply(text, place_notes=True)  # needs the knowledge base
    parsed = parse_reply(text, knowledge=True, place_notes=True)
    assert parsed.place_note == "The well is dry." and parsed.place_note_problem is None
    bad = parse_reply(json.dumps({"reasoning": "r", "actions": [{"button": "A"}], "place_note": ["x"]}), knowledge=True, place_notes=True)
    assert bad.place_note is None and "must be text" in bad.place_note_problem and len(bad.presses) == 1
    assert reply_schema(knowledge=True, place_notes=False) == reply_schema(knowledge=True)
    assert "place_note" in reply_schema(knowledge=True, place_notes=True)["properties"]


def test_place_notes_in_a_reflection():
    body = {"reasoning": "r", "place_note": "The well is dry.", "drop_place_notes": [2, 1, 2]}
    with pytest.raises(InvalidReply):
        parse_reflection(json.dumps(body))
    refl = parse_reflection(json.dumps(body), place_notes=True)
    assert refl.place_note == "The well is dry." and refl.drop_place_notes == (2, 1)
    bad = parse_reflection(json.dumps({"reasoning": "r", "drop_place_notes": "2"}), place_notes=True)
    assert bad.drop_place_notes == () and bad.drop_place_notes_problem
    assert reflection_schema() is REFLECTION_SCHEMA
    assert set(reflection_schema(place_notes=True)["properties"]) == {"reasoning", "goals", "side_goals", "done", "next", "set_aside", "remember", "place_note", "drop_place_notes"}


def place_config(**switches):
    switches.setdefault("place_notes", True)
    return kb_config(**switches)


def place_kb():
    k = guess_kb()
    k.apply_place("Town A", "The old man by the gate wants a drink.", 14)
    k.apply_place("Town A", "The house on the left is empty.", 15)
    k.apply_place("Town B", "Nothing here yet.", 3)
    return k


def test_the_notes_on_this_place_are_shown_numbered_only_there(tmp_path):
    config = place_config()
    p = build_prompt(config, ADAPTER_TEXT, observation(location="Town A", facts_text="Location: Town A"), "Moved.",
                     make_history(config), knowledge=place_kb())
    assert dict(p.sections)["place_notes"] == (f"## {PLACE_NOTES_TITLE}\n1. The old man by the gate wants a drink. (turn 14)\n"
                                               "2. The house on the left is empty. (turn 15)")
    assert "Nothing here yet" not in p.text
    names = [n for n, _ in p.sections]
    assert names.index("knowledge_names") + 1 == names.index("place_notes") < names.index("history")
    rules = p.messages[0]["content"]
    assert '"place_note"' in rules and "Example of an answer that keeps a note on the place you are in" in rules
    assert '"drop_place_notes"' not in rules  # only the reflection offers that
    elsewhere = build_prompt(config, ADAPTER_TEXT, observation(location="Town C"), "Moved.", make_history(config), knowledge=place_kb())
    assert dict(elsewhere.sections)["place_notes"] == f"## {PLACE_NOTES_TITLE}\n(none)"


def test_with_the_switch_off_no_place_note_text_reaches_the_prompt(tmp_path):
    config = kb_config()
    with_places = build_prompt(config, ADAPTER_TEXT, observation(location="Town A"), "Moved.", make_history(config), knowledge=place_kb())
    without = build_prompt(config, ADAPTER_TEXT, observation(location="Town A"), "Moved.", make_history(config), knowledge=guess_kb())
    assert with_places.text == without.text and with_places.messages == without.messages
    assert "place_note" not in with_places.text and PLACE_NOTES_TITLE not in with_places.text
    refl_a = build_reflection_prompt(refl_config(), ADAPTER_TEXT, observation(location="Town A"), place_kb(), transcript(), ReflectionReason())
    refl_b = build_reflection_prompt(refl_config(), ADAPTER_TEXT, observation(location="Town A"), guess_kb(), transcript(), ReflectionReason())
    assert refl_a.text == refl_b.text


def test_the_reflection_shows_the_notes_and_offers_dropping_them():
    config = refl_config(place_notes=True)
    p = build_reflection_prompt(config, ADAPTER_TEXT, observation(location="Town A", facts_text="Location: Town A"), place_kb(),
                                transcript(), ReflectionReason(event="a battle ended", turns=3, first=False))
    assert '"drop_place_notes"' in p.messages[0]["content"] and '"place_note"' in p.messages[0]["content"]
    assert f"## {PLACE_NOTES_TITLE}\n1. The old man" in p.text
    assert 'goes in "place_note"' in dict(p.sections)["task"]


def test_snapshot_place_notes_turn_and_reflection(tmp_path):
    config = refl_config(place_notes=True)
    obs = observation(location="Town A", facts_text="Location: Town A\nPosition: x=6, y=4, facing up\nMode: overworld",
                      dialog_text="Hello! The shop is closed today.")
    p = build_prompt(config, ADAPTER_TEXT, obs, "Moved 2 of 5 steps up, then blocked at (6,4).", make_history(config),
                     knowledge=place_kb(), knowledge_notice='"party" was not kept: it only says how things stand right now, and the facts show you that. What happened and what you learned are kept.')
    check_snapshot("place_notes_turn", p.text)
    r = build_reflection_prompt(config, ADAPTER_TEXT, obs, place_kb(), transcript(),
                                ReflectionReason(event="a battle ended", turns=3, first=False))
    check_snapshot("place_notes_reflection", r.text)


# ---- the loop -----------------------------------------------------------------------


def place_run(tmp_path, turns, reflections=(), *, help_=None, prompt=None, game=None, budget=3, knowledge_file=None, where="runs"):
    h = {"notes": False, "knowledge_base": True, "reflection": bool(reflections), "place_notes": True}
    h.update(help_ or {})
    data = {"run": {"runs_dir": str(tmp_path / where), "checkpoint_interval": 2}, "help": h, "prompt": prompt or {}}
    config = parse_config(data, base_dir=tmp_path)
    game = game or CorridorGame(20)
    model = RoutingModel(turns, reflections or ('{"reasoning": "nothing"}',))
    trial = RunLog(config).trial(1, seed=11, idle_frames=30)
    if knowledge_file is not None:
        trial.knowledge_path.write_text(knowledge_file)
    scenario = Scenario("corridor", "walk right", tmp_path / "none.state", None, budget)
    run_trial(config, game, model, trial, scenario, seed=11, idle_frames=30, sleep=lambda s: None)
    return game, model, trial


def test_a_restating_write_is_refused_in_the_loop_and_the_model_is_told(tmp_path):
    turns = [kb_reply(remember=[{"name": "where", "text": "Position x=0"}, {"name": "lesson", "text": "RIGHT moves me one tile."}]),
             RIGHT, RIGHT]
    _, model, trial = place_run(tmp_path, turns, help_={"place_notes": False})
    recs = records(trial)
    refused, added = recs[0].extra["knowledge"]["changes"]
    assert (refused["kind"], refused["reason"], refused["share"], refused["new"]) == ("refused", "restates", 1.0, "Position x=0")
    assert added["kind"] == "added"
    second = last_user_text(model.calls[1])
    assert '## Result of your last action\nNow at x=1. "where" was not kept: it only says how things stand right now, and the facts show you that. What happened and what you learned are kept.' in second
    assert json.loads(trial.knowledge_path.read_text())["entries"][0]["name"] == "lesson"


def test_without_the_facts_shown_nothing_is_refused(tmp_path):
    turns = [kb_reply(remember=[{"name": "where", "text": "Position x=0"}]), RIGHT]
    _, _, trial = place_run(tmp_path, turns, help_={"place_notes": False, "ram_facts": False}, budget=2)
    assert records(trial)[0].extra["knowledge"]["changes"][0]["kind"] == "added"


def test_place_notes_through_the_loop_and_a_reflection(tmp_path):
    game = ReflectingGame(reflect_on={2}, length=20)
    turns = [kb_reply(place_note="The corridor has no doors.",
                      remember=[{"name": "speed", "text": "The sign says RIGHT is quick.", "basis": "guess"}]),
             kb_reply(place_note=7),
             RIGHT, RIGHT]
    reflections = [json.dumps({"reasoning": "r", "place_note": "Walls on both sides of the corridor.",
                               "drop_place_notes": [1, 4], "remember": [{"name": "speed", "text": "The sign says RIGHT is quick.", "basis": "saw"}]})]
    _, model, trial = place_run(tmp_path, turns, reflections, game=game, budget=4)
    recs = records(trial)
    [c0, c1] = recs[0].extra["knowledge"]["changes"]
    assert (c0["kind"], c0["basis"]) == ("added", "guess") and (c1["kind"], c1["place"], c1["new"]) == ("place_added", "Corridor", "The corridor has no doors.")
    assert "must be text" in recs[1].extra["knowledge"]["place_note_problem"]
    second = last_user_text(model.of("turn")[1])
    assert f"## {PLACE_NOTES_TITLE}\n1. The corridor has no doors. (turn 1)" in second
    assert f"## {GUESSES_TITLE}\n- speed: The sign says RIGHT is quick. (written in Corridor, turn 1)" in second  # "sign" matches the text seen
    assert "Your place note must be text" in last_user_text(model.of("turn")[2])
    refl = recs[1].extra["reflection"]
    kinds = [(c["kind"], c.get("reason")) for c in refl["changes"]]
    assert kinds == [("replaced", None), ("refused", "not_found"), ("place_dropped", "asked"), ("place_added", None)]
    reflection_call = model.of("reflection")[0]
    assert '"drop_place_notes"' in reflection_call["messages"][0]["content"]
    assert f"## {PLACE_NOTES_TITLE}\n1. The corridor has no doors." in last_user_text(reflection_call)
    saved = json.loads(trial.knowledge_path.read_text())
    assert saved["places"] == {"Corridor": [{"text": "Walls on both sides of the corridor.", "turn": 2}]}
    assert saved["entries"][0]["basis"] == "saw"
    # a checkpoint carries the notes and the bases (this one was taken at the end of turn 2, before the reflection)
    cp = json.loads((trial.checkpoints_dir / "turn_000002.state.knowledge.json").read_text())
    assert cp["places"] == {"Corridor": [{"text": "The corridor has no doors.", "turn": 1}]} and cp["entries"][0]["basis"] == "guess"


def test_with_the_switch_off_a_trial_plays_identically_whatever_the_store_holds(tmp_path):
    seeded = json.dumps({"v": 1, "goals": ["walk"], "entries": [],
                         "places": {"Corridor": [{"text": "A note from an earlier run.", "turn": 1}]}})
    plain = json.dumps({"v": 1, "goals": ["walk"], "entries": []})
    turns = [kb_reply(remember=[{"name": "a", "text": "RIGHT moves me.", "basis": "saw"}]), RIGHT, RIGHT]

    def play(where, knowledge_file):
        game, model, trial = place_run(tmp_path, turns, help_={"place_notes": False}, knowledge_file=knowledge_file, where=where)
        recs = [{k: v for k, v in r.to_json().items() if k != "time"} for r in records(trial)]
        return game.x, [c["messages"] for c in model.calls], [c["schema"] for c in model.calls], recs

    a, b = play("a", seeded), play("b", plain)
    assert a == b
    # and a reply that sends a place note is refused as before (an extra field)
    _, _, trial = place_run(tmp_path, [kb_reply(place_note="x")], help_={"place_notes": False}, budget=1, where="c")
    first = records(trial)[0]
    assert first.skipped and first.invalid_reason == "extra_field"


def test_resume_carries_the_place_notes_and_the_bases(tmp_path):
    from harness.core.runner import resume_run, run_scenario
    from harness.core.saves import resolve_source
    from tests.test_loop import ScriptedModel
    from tests.test_resume import Factory

    def config(runs):
        return parse_config({"run": {"runs_dir": str(tmp_path / runs), "scenario": "c1_walk", "trials": 1, "base_seed": 100,
                                     "checkpoint_interval": 2},
                             "help": {"notes": False, "knowledge_base": True, "place_notes": True}}, base_dir=tmp_path)

    first = kb_reply(place_note="The corridor is long.", remember=[{"name": "a", "text": "RIGHT moves me.", "basis": "told"}])
    outcome = run_scenario(config("runs"), Factory(length=9), ScriptedModel([first, RIGHT]), budget_turns=2, check_model=False)
    model = ScriptedModel([RIGHT])
    cp = resolve_source(outcome.run_dir / "trial_1", config("runs2").run.saves_dir)
    resumed = resume_run(config("runs2"), Factory(length=9), model, cp, budget_turns=1, check_model=False, report=lambda line: None)
    text = last_user_text(model.calls[0])
    assert f"## {PLACE_NOTES_TITLE}\n1. The corridor is long. (turn 1)" in text
    carried = json.loads((resumed.run_dir / "trial_1" / "knowledge.json").read_text())
    assert carried["places"]["Corridor"][0]["text"] == "The corridor is long." and carried["entries"][0]["basis"] == "told"


# ---- the viewer and the window ------------------------------------------------------


def test_the_viewer_replays_memory_with_the_new_change_kinds(tmp_path):
    pytest.importorskip("pygame")
    import os
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    from harness.live.state import MemChange
    from harness.live.viewer import TrialView, _change_lines

    game = ReflectingGame(reflect_on={2}, length=20)
    turns = [kb_reply(place_note="The corridor has no doors.",
                      remember=[{"name": "where", "text": "Position x=0"}, {"name": "speed", "text": "RIGHT is quick.", "basis": "guess"}]),
             RIGHT, RIGHT]
    reflections = [json.dumps({"reasoning": "r", "drop_place_notes": [1]})]
    _, _, trial = place_run(tmp_path, turns, reflections, game=game, budget=3)
    view = TrialView(trial.path)
    last = view.state_at(len(view) - 1)
    lines = [c.line() for c in last.memory_changes]
    assert "refused 'where': a copy of the status shown now: Position x=0" in lines
    assert "noted on Corridor: The corridor has no doors." in lines
    assert "dropped a note on Corridor: The corridor has no doors." in lines
    assert {"name": "speed", "text": "RIGHT is quick."} in last.knowledge["entries"]
    assert all(e["name"] != "where" for e in last.knowledge["entries"])
    rec = records(trial)[0]
    shown = _change_lines(rec.extra["knowledge"]["changes"])
    assert shown[0].startswith("refused 'where': a copy of the status shown now (100%)")
    assert shown[1] == "wrote 'speed' (a guess): RIGHT is quick." and shown[2] == "noted on Corridor: The corridor has no doors."
    assert MemChange(3, "place_dropped", old="x", reason="cap", place="P").line() == "dropped a note on P: x (the oldest, to make room)"


def test_a_write_with_no_number_is_never_refused_as_a_restatement():
    k = KnowledgeBase(restate_share=0.5)
    assert restate_share("The hero is in the shop.", FACTS + "\nLocation: shop") >= 0.5
    [c] = k.apply(None, [W("shop", "The hero is in the shop.")], turn=1, shown=FACTS + "\nLocation: shop")
    assert c.kind == "added"


def test_a_goal_listed_and_called_done_in_one_reply_is_kept():
    k = KnowledgeBase()
    k.apply(["Carry the parcel to the professor"], [], turn=1)
    changes = k.apply(["Carry the parcel to the professor"], [], turn=2, done=["Carry the parcel to the professor"])
    assert k.goals == ("Carry the parcel to the professor",) or list(k.goals) == ["Carry the parcel to the professor"]
    [c] = [c for c in changes if c.kind == "refused"]
    assert c.reason == "also_listed" and "was kept" in c.notice
    k.apply(None, [], turn=3, done=["Carry the parcel to the professor"])
    assert list(k.goals) == []


PARCEL, CAVE = "Carry the parcel to the professor", "Find the cave"


def test_a_goal_listed_and_called_done_a_second_time_is_taken_off(tmp_path):
    """The user's decision of Dec 1, 2026: refuse once, obey the second time. In four games the keep
    rule had refused 18 goals 35 times, two of them on four turns in a row."""
    k = KnowledgeBase(path=tmp_path / "knowledge.json")
    k.apply([PARCEL, CAVE], [], turn=1)
    [first] = k.apply([PARCEL, CAVE], [], turn=5, done=[PARCEL])
    assert first.reason == "also_listed" and "the second time it is taken off" in first.notice
    assert list(k.goals) == [PARCEL, CAVE]
    assert json.loads(k.path.read_text())["done_asked"] == [{"text": PARCEL, "turn": 5}]   # saved though nothing was applied
    k = KnowledgeBase.load(k.path)                                # a resume keeps what was asked
    k.apply([PARCEL, CAVE], [], turn=6)                           # listed alone in between: nothing is forgotten
    changes = k.apply([PARCEL, CAVE], [], turn=40, done=[PARCEL.upper()])
    [off] = [c for c in changes if c.reason == "done"]
    assert off.kind == "goals" and off.old == [PARCEL, CAVE] and off.new == [CAVE]
    assert off.notice == f'"{PARCEL.upper()}" was in both your goals and "done" a second time, so it was taken off.'
    assert not [c for c in changes if c.kind == "refused"] and list(k.goals) == [CAVE]
    assert not k.set_aside                                        # finished, not set aside
    data = json.loads(k.path.read_text())
    assert "done_asked" not in data and data["done_twice"] == [{"text": PARCEL.upper(), "turn": 40}]


def test_a_goal_taken_off_that_way_is_not_put_back_by_the_same_reply_again(tmp_path):
    """The 12B sent one reply on four turns in a row (goals and "done" both naming two goals): without
    this the goal would come and go on alternate turns."""
    k = KnowledgeBase(path=tmp_path / "knowledge.json")
    k.apply([PARCEL, CAVE], [], turn=1)
    k.apply([PARCEL, CAVE], [], turn=2, done=[PARCEL])
    k.apply([PARCEL, CAVE], [], turn=3, done=[PARCEL])
    for turn in (4, 5):
        k = KnowledgeBase.load(k.path)
        [c] = k.apply([PARCEL, CAVE], [], turn=turn, done=[PARCEL])
        assert (c.kind, c.reason) == ("refused", "done_before") and "taken off on turn 3" in c.notice
        assert list(k.goals) == [CAVE] and not k.set_aside
    k.apply([PARCEL, CAVE], [], turn=6)                           # listed without "done": it is wanted again
    assert list(k.goals) == [PARCEL, CAVE] and "done_twice" not in json.loads(k.path.read_text())
    [again] = k.apply([PARCEL, CAVE], [], turn=7, done=[PARCEL])  # and the count starts again
    assert again.reason == "also_listed" and list(k.goals) == [PARCEL, CAVE]


def test_the_second_time_counts_per_goal_and_only_while_the_goal_is_held():
    k = KnowledgeBase()
    k.apply([PARCEL], [], turn=1, side_goals=[CAVE])
    k.apply([PARCEL], [], turn=2, side_goals=[CAVE], done=[CAVE])             # a side goal, asked once
    [c] = k.apply([PARCEL], [], turn=3, side_goals=[CAVE], done=[PARCEL])     # another goal: its own first time
    assert c.reason == "also_listed" and list(k.goals) == [PARCEL] and list(k.side_goals) == [CAVE]
    changes = k.apply([PARCEL], [], turn=4, side_goals=[CAVE], done=[CAVE])
    assert [(c.kind, c.reason) for c in changes] == [("side_goals", "done")] and list(k.side_goals) == []
    k.apply([], [], turn=5)                                       # the parcel goal is left out: set aside
    assert [a.text for a in k.set_aside] == [PARCEL]
    [c] = [c for c in k.apply([PARCEL], [], turn=6, done=[PARCEL]) if c.kind == "refused"]   # taken up again: asked afresh
    assert c.reason == "also_listed" and list(k.goals) == [PARCEL]


def test_done_never_takes_off_a_goal_the_same_reply_wrote(tmp_path):
    """Qwen3.6 35B, Nov 30, 2026 (turns 155 and 166): "done" named the old goals, and the rewording
    match took the reply's own new goals off instead."""
    from harness.core.memory import KnowledgeBase
    kb = KnowledgeBase(path=tmp_path / "k.json")
    kb.apply(["Continue exploring Route 1 and catch more Pokémon",
              "Return to Pallet Town to get the Pokédex from Professor Oak"], [], 64)
    kb.apply(["Heal Bulbasaur at the Pokémon Center", "Get the Pokédex from Professor Oak",
              "Leave Pallet Town to explore Route 1"], [], 155,
             done=["Continue exploring Route 1 and catch more Pokémon",
                   "Return to Pallet Town to get the Pokédex from Professor Oak"])
    assert list(kb.goals) == ["Heal Bulbasaur at the Pokémon Center", "Get the Pokédex from Professor Oak",
                              "Leave Pallet Town to explore Route 1"]
    assert not kb.set_aside
    changes = kb.apply(["Find the Pokémon Center in Pallet Town to heal Bulbasaur."], [], 166,
                       done=["Heal Bulbasaur at the Pokémon Center"])
    assert list(kb.goals) == ["Find the Pokémon Center in Pallet Town to heal Bulbasaur."]
    assert not [c for c in changes if c.kind == "refused"]
    # A goal that was there before the reply is still taken off by "done".
    kb.apply(None, [], 170, done=["Find the Pokémon Center in Pallet Town to heal Bulbasaur."])
    assert list(kb.goals) == []


def test_done_never_takes_off_a_goal_the_same_reply_lists_again():
    # Gemma 12B, Dec 1, 2026, turns 136 and 195: "south" took off "north", one sign another.
    k = KnowledgeBase()
    k.apply(["Explore the north of Route 1"], [], turn=1)
    changes = k.apply(["Explore the north of Route 1"], [], turn=2, done=["Explore the south of Route 1"])
    assert list(k.goals) == ["Explore the north of Route 1"] and not changes
    signs = ["Read the sign at (5,14)", "Read the sign at (13,7)"]
    k = KnowledgeBase()
    k.apply(None, [], turn=1, side_goals=signs)
    k.apply(None, [], turn=2, side_goals=signs, done=["Read the sign at (16,16)"])
    assert list(k.side_goals) == signs


def test_done_does_not_take_a_goal_with_other_coordinates_for_its_own():
    k = KnowledgeBase()
    k.apply(["Read the sign at (5,14)"], [], turn=1)
    [c] = k.apply(None, [], turn=2, done=["Read the sign at (16,16)"])
    assert (c.kind, c.reason) == ("refused", "no_goal") and list(k.goals) == ["Read the sign at (5,14)"]
    k.apply(None, [], turn=3, done=["Read sign (5,14)"])
    assert list(k.goals) == []
