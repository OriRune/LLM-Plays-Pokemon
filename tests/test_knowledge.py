"""Knowledge base and reflection (WP8.1): store, matching, reply fields, prompt, config."""
import json

import pytest

from harness.core.config import (
    HELP_SWITCHES,
    OPT_IN_SWITCHES,
    PRESETS,
    Config,
    ConfigError,
    HelpConfig,
    PromptConfig,
    load_config,
    parse_config,
    write_config,
)
from harness.core.interfaces import Button, Press
from harness.core.memory import (
    Entry,
    KnowledgeBase,
    TranscriptTurn,
    match_entries,
    match_words,
)
from harness.core.model_client import ModelClient
from harness.core.prompt import (
    NONE_MARKER,
    ReflectionReason,
    build_prompt,
    build_reflection_prompt,
    knowledge_context,
    rules_text,
    select_knowledge,
)
from harness.core.reply import (
    KNOWLEDGE_REASON_CODES,
    MAX_NAME_CHARS,
    REFLECTION_SCHEMA,
    REPLY_SCHEMA,
    InvalidReply,
    MemoryWrite,
    parse_reflection,
    parse_reply,
    reply_schema,
    retry_message,
    retry_reflection_message,
)
from harness.core.runner import read_run_config
from tests.test_prompt import ADAPTER_TEXT, M_DIALOG, M_FACTS, check_snapshot, entry, make_history, observation

# ---- store ------------------------------------------------------------------------


def kb(tmp_path=None, **kw):
    return KnowledgeBase(path=None if tmp_path is None else tmp_path / "knowledge.json", **kw)


def W(name, text):
    return MemoryWrite(name, text)


def test_add_replace_and_delete_by_name_case_insensitively(tmp_path):
    k = kb(tmp_path)
    [c] = k.apply(None, [W("Blue Door", "It is locked.")], turn=3)
    assert (c.kind, c.name, c.old, c.new) == ("added", "Blue Door", None, "It is locked.")
    [c] = k.apply(None, [W("  blue   DOOR ", "It opens with the key.")], turn=7)
    assert (c.kind, c.old, c.new) == ("replaced", "It is locked.", "It opens with the key.")
    [e] = k.entries
    assert (e.name, e.text, e.written, e.changed) == ("blue DOOR", "It opens with the key.", 3, 7)
    assert k.get("BLUE door") == e
    [c] = k.apply(None, [W("Blue door", "")], turn=9)
    assert (c.kind, c.old, c.new) == ("deleted", "It opens with the key.", None)
    assert len(k) == 0 and c.line() == "deleted 'blue DOOR'"


def test_null_text_deletes_and_deleting_a_missing_name_is_refused_and_said():
    k = kb()
    k.apply(None, [W("well", "Empty.")], turn=1)
    [c] = k.apply(None, [W("well", None)], turn=2)
    assert c.kind == "deleted"
    [c] = k.apply(None, [W("well", "   ")], turn=3)
    assert c.kind == "refused" and c.reason == "not_found" and '"well"' in c.notice
    assert c.line() == "refused 'well': no such entry to delete"


def test_an_unchanged_write_is_not_a_change(tmp_path):
    k = kb(tmp_path)
    k.apply(None, [W("well", "Empty.")], turn=1)
    (tmp_path / "knowledge.json").unlink()
    assert k.apply(None, [W("well", "  Empty. ")], turn=2) == []
    assert not (tmp_path / "knowledge.json").exists()  # nothing changed, nothing saved
    assert k.get("well").changed == 1


def test_a_new_entry_past_the_cap_is_refused_and_existing_ones_still_change():
    k = kb(max_entries=2)
    k.apply(None, [W("a", "one"), W("b", "two")], turn=1)
    changes = k.apply(None, [W("c", "three"), W("A", "uno"), W("b", "")], turn=2)
    assert [c.kind for c in changes] == ["refused", "replaced", "deleted"]
    refused = changes[0]
    assert refused.reason == "full" and "full (2 entries)" in refused.notice and "empty text" in refused.notice
    assert refused.line() == "refused 'c': full"
    assert [e.name for e in k.entries] == ["A"]
    [c] = k.apply(None, [W("c", "three")], turn=3)  # room again after the delete
    assert c.kind == "added"


def test_long_text_and_goals_are_cut_and_the_model_is_told():
    k = kb(entry_tokens=5)  # 20 characters
    [c] = k.apply(None, [W("long", "x" * 50)], turn=1)
    assert c.cut and k.get("long").text == "x" * 17 + "..." and "cut short" in c.notice
    assert c.line().endswith("(cut short)")
    [g] = k.apply(["y" * 40, "short"], [], turn=2)
    assert g.cut and k.goals == ("y" * 17 + "...", "short") and g.notice


def test_goals_replace_the_whole_list_and_an_empty_list_clears_them():
    k = kb()
    [c] = k.apply(["get out of town", "find the shop"], [], turn=1)
    assert (c.kind, c.old, c.new) == ("goals", [], ["get out of town", "find the shop"])
    assert c.line() == "goals: get out of town; find the shop"
    assert k.apply(["get out of town", "find the shop"], [], turn=2) == []  # unchanged
    assert k.apply(None, [], turn=3) == []  # not sent: unchanged
    c, moved = k.apply([], [], turn=4)  # the goals that were left out are kept: see test_set_aside.py
    assert k.goals == () and c.line() == "goals cleared" and moved.kind == "set_aside"


def test_saved_after_every_change_and_loads_back(tmp_path):
    k = kb(tmp_path)
    k.apply(["one goal"], [W("a", "one"), W("B b", "two")], turn=4)
    k.apply(None, [W("a", "uno")], turn=6)
    data = json.loads((tmp_path / "knowledge.json").read_text())
    assert data["v"] == 1 and data["goals"] == ["one goal"]
    assert data["entries"] == [
        {"name": "a", "text": "uno", "written": 4, "changed": 6},
        {"name": "B b", "text": "two", "written": 4, "changed": 4},
    ]
    back = KnowledgeBase.load(tmp_path / "knowledge.json")
    assert back.goals == k.goals and back.entries == k.entries
    config = Config(help=HelpConfig(notes=False, knowledge_base=True))
    assert KnowledgeBase.from_config(config, tmp_path / "knowledge.json").entries == k.entries
    fresh = KnowledgeBase.from_config(config, tmp_path / "none.json")
    assert len(fresh) == 0 and fresh.max_entries == 200 and fresh.entry_tokens == 60


def test_change_records_are_json():
    k = kb()
    changes = k.apply(["g"], [W("a", "one")], turn=1) + k.apply(None, [W("a", "two")], turn=2)
    for c in changes:
        assert json.loads(json.dumps(c.to_json())) == c.to_json()
    assert changes[-1].to_json() == {"kind": "replaced", "turn": 2, "name": "a", "old": "one", "new": "two",
                                     "reason": None, "cut": False}


# ---- matching ---------------------------------------------------------------------


def E(name, text, changed=1, written=1):
    return Entry(name, text, written, changed)


def test_match_words_are_lowercase_letter_runs_of_three_without_stop_words():
    assert match_words("The OLD man at Route-7 said: go WEST! Lv12 ok") == {"old", "man", "route", "said", "west"}
    assert match_words("") == frozenset()


def test_ranking_counts_name_hits_double_then_recency_then_name():
    entries = [
        E("tall grass", "Wild creatures jump out here.", changed=1),
        E("shop", "The clerk sells grass seeds.", changed=9),
        E("river", "Cannot cross without a boat.", changed=5),
        E("bakery", "Opens in the morning.", changed=2),
        E("baker", "Opens in the morning too.", changed=2, written=2),
        E("abc", "Opens in the morning.", changed=2, written=2),
    ]
    ranked = match_entries(entries, "You walk into the tall GRASS. Wild creatures appear!")
    assert [(s, e.name) for s, e in ranked[:2]] == [(6, "tall grass"), (1, "shop")]
    # no overlap: by changed, then written, then name
    assert [e.name for s, e in ranked[2:]] == ["river", "abc", "baker", "bakery"]
    assert match_entries(entries, "You walk into the tall GRASS. Wild creatures appear!") == ranked  # deterministic


def test_select_knowledge_fits_the_budget_and_lists_the_rest_by_name():
    k = kb()
    k.apply(["leave town"], [W(f"door {i}", "A locked door. " * 3) for i in range(5)], turn=1)
    k.apply(None, [W("shop", "Sells bread.")], turn=2)
    shown, others = select_knowledge(k, "a door", budget_tokens=40)
    assert [e.name for e in shown] == ["door 0", "door 1"]  # 5 + 2 x 14 tokens fit in 40
    assert [e.name for e in others] == ["door 2", "door 3", "door 4", "shop"]
    # nothing to match on: most recently changed first
    shown, _ = select_knowledge(k, "", budget_tokens=40)
    assert shown[0].name == "shop"
    # a context with words but no hits shows nothing in full
    shown, others = select_knowledge(k, "nothing relevant whatsoever", budget_tokens=400)
    assert shown == [] and len(others) == 6


def test_recalled_entries_are_shown_after_the_ranked_ones_whatever_their_rank():
    k = kb()
    k.apply(None, [W("door", "Locked."), W("well", "Empty."), W("sign", "Says hello.")], turn=1)
    shown, others = select_knowledge(k, "a door", 600, recall=["sign"])
    assert [e.name for e in shown] == ["door", "sign"] and [e.name for e in others] == ["well"]
    # a recalled entry that also matches is shown once, with the recalled ones; unknown names are ignored
    shown, others = select_knowledge(k, "a door", 600, recall=["WELL", "door", "missing"])
    assert [e.name for e in shown] == ["well", "door"] and [e.name for e in others] == ["sign"]
    shown, _ = select_knowledge(k, "a door", 1, recall=["well"])  # over budget, still shown
    assert [e.name for e in shown] == ["well"]


# ---- reply ------------------------------------------------------------------------


def body(**extra):
    obj = {"reasoning": "go", "actions": [{"button": "A"}]}
    obj.update(extra)
    return json.dumps(obj)


def reason_of(text, **kw):
    with pytest.raises(InvalidReply) as info:
        parse_reply(text, **kw)
    return info.value.reason


def test_knowledge_fields_are_parsed_with_the_switch_on():
    r = parse_reply(body(goals=["a", " ", "b"], remember=[{"name": " door ", "text": "locked"}, {"name": "x", "text": None}],
                         recall=["door", "DOOR", "", "well"]), knowledge=True)
    assert r.goals == ("a", "b") and r.note is None
    assert r.remember == (MemoryWrite("door", "locked"), MemoryWrite("x", None))
    assert r.recall == ("door", "well")
    plain = parse_reply(body(), knowledge=True)
    assert plain.goals is None and plain.remember == () and plain.recall == ()
    assert parse_reply(body(goals=[]), knowledge=True).goals == ()


@pytest.mark.parametrize("field, value", [("goals", ["a"]), ("remember", []), ("recall", ["a"])])
def test_knowledge_fields_are_refused_with_the_switch_off(field, value):
    assert reason_of(body(**{field: value})) == "extra_field"


def test_note_is_refused_with_the_knowledge_base_on_and_kept_with_it_off():
    assert reason_of(body(note="hi"), knowledge=True) == "extra_field"
    assert parse_reply(body(note="hi")).note == "hi"


@pytest.mark.parametrize("extra, code", [
    ({"goals": ["a", "b", "c", "d", "e", "f"]}, "too_many_goals"),
    ({"remember": [{"name": "  ", "text": "t"}]}, "bad_name"),
    ({"remember": [{"name": "n" * (MAX_NAME_CHARS + 1), "text": "t"}]}, "bad_name"),
    ({"recall": ["n" * (MAX_NAME_CHARS + 1)]}, "bad_name"),
    ({"goals": "a"}, "bad_type"),
    ({"goals": [1]}, "bad_type"),
    ({"remember": {"name": "a", "text": "b"}}, "bad_type"),
    ({"remember": ["a"]}, "bad_type"),
    ({"remember": [{"name": 1, "text": "b"}]}, "bad_type"),
    ({"remember": [{"name": "a", "text": 3}]}, "bad_type"),
    ({"remember": [{"name": "a"}]}, "missing_field"),
    ({"remember": [{"name": "a", "text": "b", "why": "c"}]}, "extra_field"),
    ({"recall": "a"}, "bad_type"),
    ({"recall": [None]}, "bad_type"),
])
def test_knowledge_field_limits_and_types(extra, code):
    assert reason_of(body(**extra), knowledge=True) == code


def test_five_of_each_is_allowed():
    r = parse_reply(body(goals=list("abcde"), remember=[{"name": f"n{i}", "text": "t"} for i in range(5)],
                         recall=[f"n{i}" for i in range(5)]), knowledge=True)
    assert len(r.goals) == len(r.remember) == len(r.recall) == 5


def test_every_knowledge_reason_code_is_exercised():
    assert set(KNOWLEDGE_REASON_CODES) == {"too_many_goals", "too_many_writes", "too_many_recalls", "bad_name",
                                          "recall_only"}


def test_reflection_reply():
    r = parse_reflection(json.dumps({"reasoning": "learned", "goals": ["g"], "remember": [{"name": "a", "text": "b"}]}))
    assert r.reasoning == "learned" and r.goals == ("g",) and r.remember == (MemoryWrite("a", "b"),)
    r = parse_reflection('```json\n{"reasoning": "nothing new"}\n```')
    assert r.goals is None and r.remember == ()
    for bad, code in [
        (json.dumps({"reasoning": "x", "actions": [{"button": "A"}]}), "extra_field"),
        (json.dumps({"reasoning": "x", "recall": ["a"]}), "extra_field"),
        (json.dumps({"goals": []}), "missing_field"),
        ("I learned a lot.", "not_json"),
        (json.dumps({"reasoning": "x", "goals": list("abcdef")}), "too_many_goals"),
    ]:
        with pytest.raises(InvalidReply) as info:
            parse_reflection(bad)
        assert info.value.reason == code
    with pytest.raises(InvalidReply) as info:
        parse_reflection(json.dumps({"reasoning": "x"}), truncated=True)
    assert info.value.reason == "truncated"


def test_schemas():
    assert reply_schema() is REPLY_SCHEMA and reply_schema(knowledge=False) is REPLY_SCHEMA
    on = reply_schema(knowledge=True)
    assert list(on["properties"]) == ["reasoning", "actions", "goals", "done", "next", "remember", "recall"]
    assert on["required"] == ["reasoning", "actions"] and on["additionalProperties"] is False
    assert list(REPLY_SCHEMA["properties"]) == ["reasoning", "actions", "note"]  # unchanged
    assert list(REFLECTION_SCHEMA["properties"]) == ["reasoning", "goals", "side_goals", "done", "next", "set_aside", "remember"]
    assert REFLECTION_SCHEMA["required"] == ["reasoning"]
    json.dumps(on), json.dumps(REFLECTION_SCHEMA)


def test_retry_messages():
    error = InvalidReply("too_many_writes", "remember has 6 items; the limit is 5 per answer")
    on = retry_message(error, knowledge=True)
    assert '"remember"' in on and '"note"' not in on and "6 items" in on and "\n" not in on
    assert retry_message(error) == retry_message(error, knowledge=False) and '"note"' in retry_message(error)
    refl = retry_reflection_message(error)
    assert "no actions" in refl and '"remember"' in refl and "\n" not in refl


# ---- prompt -----------------------------------------------------------------------


def kb_config(preset="baseline", **switches):
    switches.setdefault("notes", False)
    switches.setdefault("knowledge_base", True)
    return Config(help=HelpConfig(preset=preset, **switches))


def sample_kb():
    k = KnowledgeBase()
    k.apply(["Find the way out of Town A", "Learn what the people here want"], [], turn=2)
    k.apply(None, [
        W("Town A shop", "The shop in Town A sells bread. I had too little money to buy any."),
        W("locked blue door", "The blue door in Town A stays shut when I press A on it."),
        W("fountain", "Nothing happens when I press A at the fountain."),
        W("running", "Holding a direction longer does not make me run."),
        W("first battle", "I won by using my first move four times."),
    ], turn=5)
    k.apply(None, [W("fountain", "Nothing happens when I press A at the fountain, from any side.")], turn=9)
    return k


def build_kb(config, tmp_path, **kwargs):
    args = dict(adapter_text=ADAPTER_TEXT, observation=observation(), feedback="Moved 2 steps up.",
                history=make_history(config), knowledge=sample_kb())
    args.update(kwargs)
    return build_prompt(config, **args)


def test_knowledge_sections_replace_the_notes_and_come_before_the_history(tmp_path):
    p = build_kb(kb_config(), tmp_path)
    names = [n for n, _ in p.sections]
    assert names[:5] == ["rules", "goals", "knowledge", "knowledge_names", "history"]
    assert "notes" not in names and "## Your notes" not in p.text
    assert "## Your goals\n1. Find the way out of Town A\n2. Learn what the people here want" in p.text
    rules = p.messages[0]["content"]
    for field in ('"goals"', '"remember"', '"recall"', "About your memory:", "Worth keeping", "Not worth keeping"):
        assert field in rules
    assert '"note"' not in rules


def test_empty_knowledge_base_shows_none_markers(tmp_path):
    p = build_kb(kb_config(), tmp_path, knowledge=KnowledgeBase())
    for title in ("Your goals", "What you know that matches now", "Other things you know (names only)"):
        assert f"## {title}\n{NONE_MARKER}" in p.text
    assert build_kb(kb_config(), tmp_path, knowledge=None).text == p.text


def test_matching_uses_what_the_prompt_shows(tmp_path):
    obs = observation(facts_text="Location: Town A", dialog_text="The fountain sparkles.")
    p = build_kb(kb_config(), tmp_path, observation=obs, feedback=None)
    known = dict(p.sections)["knowledge"]
    assert "- fountain:" in known and "- Town A shop:" in known and "- running:" not in known
    assert "- running" in dict(p.sections)["knowledge_names"]


def test_no_leak_selection_ignores_facts_and_dialog_when_their_switches_are_off(tmp_path):
    config = kb_config(ram_facts=False, dialog_text=False)
    a = build_kb(config, tmp_path, observation=observation(facts_text="fountain fountain", dialog_text="Town A shop"))
    b = build_kb(config, tmp_path, observation=observation(facts_text="running battle", dialog_text="locked blue door"))
    for name in ("goals", "knowledge", "knowledge_names"):
        assert dict(a.sections)[name] == dict(b.sections)[name]
    context = knowledge_context(config.help, observation(facts_text="fountain", dialog_text="door", map_text="grass"),
                                "Moved up.", ["seen"])
    assert context == "Moved up."
    # with the switches on the selection follows the facts
    on = kb_config()
    c = build_kb(on, tmp_path, observation=observation(facts_text="fountain", dialog_text=None), feedback=None)
    d = build_kb(on, tmp_path, observation=observation(facts_text="running", dialog_text=None), feedback=None)
    assert dict(c.sections)["knowledge"] != dict(d.sections)["knowledge"]


def test_pixels_only_with_the_knowledge_base_matches_on_nothing_but_shows_recent(tmp_path):
    config = kb_config("pixels_only")
    p = build_kb(config, tmp_path, seen_text=["fountain"])
    assert "FACTSMARK" not in p.text and "DIALOGMARK" not in p.text and "fountain sparkles" not in p.text
    known = dict(p.sections)["knowledge"]
    assert known.splitlines()[1].startswith("- fountain:")  # the most recently changed entry


def test_recall_is_shown_in_full_on_the_next_prompt(tmp_path):
    obs = observation(facts_text="Location: Town A", dialog_text=None)
    p = build_kb(kb_config(), tmp_path, observation=obs, feedback=None, recall=["FIRST BATTLE"])
    known = dict(p.sections)["knowledge"]
    assert known.splitlines()[-1] == "- first battle: I won by using my first move four times."
    assert "first battle" not in dict(p.sections)["knowledge_names"]


def test_budget_limits_the_entries_shown(tmp_path):
    from harness.core.config import PromptConfig
    config = Config(help=HelpConfig(notes=False, knowledge_base=True), prompt=PromptConfig(knowledge_shown_tokens=40))
    obs = observation(facts_text="Town A fountain door shop", dialog_text=None)
    p = build_kb(config, tmp_path, observation=obs, feedback=None)
    known = dict(p.sections)["knowledge"]
    assert len(known.splitlines()[1:]) == 1  # goals (about 18 tokens) + one entry (about 21) fit in 40
    assert len(dict(p.sections)["knowledge_names"].splitlines()[1:]) == 4


def test_memory_notice_goes_on_the_feedback_line_or_its_own_section(tmp_path):
    notice = 'Not saved: "x". Your memory is full (200 entries).'
    p = build_kb(kb_config(), tmp_path, knowledge_notice=notice)
    assert "## Result of your last action\nMoved 2 steps up. " + notice in p.text
    off = build_kb(kb_config(action_feedback=False), tmp_path, knowledge_notice=notice)
    assert "## About your memory\n" + notice in off.text and "Moved 2 steps up" not in off.text
    # the notice is ignored without the knowledge base
    plain = build_prompt(Config(), ADAPTER_TEXT, observation(), "fb", make_history(Config()), knowledge_notice=notice)
    assert notice not in plain.text


def test_rules_with_the_knowledge_base_off_are_unchanged():
    assert rules_text(True, ADAPTER_TEXT) == rules_text(True, ADAPTER_TEXT, knowledge=False)
    on = rules_text(False, ADAPTER_TEXT, knowledge=True)
    assert on.endswith(ADAPTER_TEXT)
    # the ordinary example writes nothing to memory; the second one does
    first, second = on.split("Example of a valid answer:\n")[1].split("\n")[0], on.split("learned something:\n")[1].split("\n")[0]
    assert "remember" not in first and "goals" not in first
    assert '"remember"' in second and '"goals"' in second
    json.loads(first), json.loads(second)
    parse_reply(first, knowledge=True), parse_reply(second, knowledge=True)


def test_snapshot_knowledge_turn(tmp_path):
    config = kb_config()
    obs = observation(facts_text="Location: Town A\nPosition: x=6, y=4, facing up\nMode: overworld",
                      dialog_text="Hello! The shop is closed today.")
    p = build_kb(config, tmp_path, observation=obs, feedback="Moved 2 of 5 steps up, then blocked at (6,4).",
                 recall=["first battle"], knowledge_notice='Not saved: "well". Your memory is full (200 entries). '
                 "Delete an entry you no longer need by writing its name with an empty text.")
    check_snapshot("knowledge_turn", p.text)


# ---- reflection prompt --------------------------------------------------------------


def transcript():
    return [
        TranscriptTurn(11, (Press(Button.A),), (Button.A,), "mode_changed", "Pressed A: a battle started.",
                       ("A wild creature appeared!",), "Hello! The shop is closed today."),
        TranscriptTurn(12, (), (), None, "Your last reply could not be used (not_json), so nothing was pressed.", skipped=True),
        TranscriptTurn(13, (Press(Button.A, 2),), (Button.A, Button.A), "mode_changed", "Pressed A twice: the battle ended.",
                       ("You used Tackle!", "The wild creature fainted!"), None),
    ]


def reflect(config, **kw):
    args = dict(adapter_text=ADAPTER_TEXT, observation=observation(facts_text="Location: Town A\nMode: overworld",
                                                                     dialog_text=None),
                knowledge=sample_kb(), transcript=transcript(),
                reason=ReflectionReason(event="a battle ended", turns=3, first=False))
    args.update(kw)
    return build_reflection_prompt(config, **args)


def refl_config(**switches):
    return kb_config(reflection=True, **switches)


def test_reflection_prompt_layout_and_no_image():
    p = reflect(refl_config())
    assert p.image_png is None and [x["type"] for x in p.messages[1]["content"]] == ["text"]
    assert [n for n, _ in p.sections] == ["rules", "reason", "transcript", "facts", "dialog", "goals", "knowledge",
                                          "knowledge_names", "task"]
    rules = p.messages[0]["content"]
    assert '"actions"' not in rules and '"recall"' not in rules and "press no buttons" in rules
    assert "## Why the game is paused\nThe game is paused because a battle ended." in p.text
    assert "Turn 12: Your reply could not be used (no reply), so nothing was pressed." in p.text
    assert "  Text shown while pressing: You used Tackle! / The wild creature fainted!" in p.text
    assert "## Other things you know (names only)\n(none)" in p.text  # all entries fit
    for example in [line for line in rules.splitlines() if line.startswith("{")]:
        parse_reflection(example)


def test_reflection_reason_hides_the_label_and_milestone_without_ram_facts():
    reason = ReflectionReason(event="a battle ended", milestone=True, turns=3, first=False)
    on = dict(reflect(refl_config(), reason=reason).sections)["reason"]
    assert "a battle ended" in on and "important point" in on
    off = reflect(refl_config(ram_facts=False), reason=reason)
    assert "battle ended" not in dict(off.sections)["reason"] and "important point" not in off.text
    assert "This is a pause to look back" in off.text and "## Facts" not in off.text
    interval = ReflectionReason(interval=True, turns=40, first=True)
    assert "40 turns went by since the start." in reflect(refl_config(ram_facts=False), reason=interval).text


def test_reflection_transcript_follows_the_switches():
    p = reflect(refl_config(dialog_text=False, action_feedback=False))
    assert "Tackle" not in p.text and "Hello!" not in p.text and "## Dialog" not in p.text
    assert "Turn 13: A x2" in p.text and "battle ended" not in dict(p.sections)["transcript"]


def test_reflection_transcript_keeps_the_newest_turns_within_budget():
    config = Config(help=HelpConfig(notes=False, knowledge_base=True, reflection=True),
                    prompt=PromptConfig(reflection_transcript_tokens=40))
    many = [TranscriptTurn(t, (Press(Button.UP),), (Button.UP,), None, f"Moved up at turn {t}.") for t in range(1, 21)]
    text = dict(reflect(config, transcript=many).sections)["transcript"]
    lines = text.splitlines()[1:]
    assert lines[0].endswith("earlier turns left out.)") and lines[-1].startswith("Turn 20:")
    assert "Turn 1:" not in text


def test_reflection_shows_names_only_past_its_budget():
    config = Config(help=HelpConfig(notes=False, knowledge_base=True, reflection=True),
                    prompt=PromptConfig(reflection_knowledge_tokens=40))
    p = reflect(config)
    assert dict(p.sections)["knowledge_names"].splitlines()[1] != NONE_MARKER


def test_snapshot_reflection():
    check_snapshot("reflection", reflect(refl_config()).text)


# ---- config -----------------------------------------------------------------------


def test_knowledge_base_and_reflection_are_opt_in_and_in_no_preset():
    assert OPT_IN_SWITCHES == {"knowledge_base", "reflection", "commentary", "side_goals", "pathfinder", "place_notes",
                               "walk_around", "thinking_on_demand", "explore_target", "visit_record", "goal_check", "event_log",
                               "asked_line", "goal_review", "goal_ladder", "explore_action", "tips", "character",
                               "naming", "goal_menu", "recap", "game_knowledge", "intent", "claim_check",
                               "clues", "claim_test", "goal_tie", "journey", "catch_facts", "said_vs_pressed", "remedy_record",
                               "matchup_record", "person_check", "progress_record", "local_ledger", "turn_action",
                               "obstacle_record", "obstacle_contrast", "move_record"} and OPT_IN_SWITCHES <= set(HELP_SWITCHES)
    for name, values in PRESETS.items():
        assert not values["knowledge_base"] and not values["reflection"], name
    assert PRESETS["baseline"]["notes"] and PRESETS["full"]["notes"]


def test_notes_and_knowledge_base_together_are_rejected():
    with pytest.raises(ConfigError, match="help.notes and help.knowledge_base"):
        HelpConfig(preset="baseline", knowledge_base=True)
    cfg = HelpConfig(preset="baseline", notes=False, knowledge_base=True)
    assert cfg.knowledge_base and not cfg.reflection and set(cfg.overridden) == {"notes", "knowledge_base", "battle_record"}
    assert HelpConfig(preset="pixels_only", knowledge_base=True).knowledge_base


def test_reflection_needs_the_knowledge_base():
    with pytest.raises(ConfigError, match="help.reflection needs help.knowledge_base"):
        HelpConfig(preset="pixels_only", reflection=True)
    assert HelpConfig(preset="full", notes=False, knowledge_base=True, reflection=True).reflection


def test_new_prompt_keys_defaults_and_ranges(tmp_path):
    p = PromptConfig()
    assert (p.knowledge_max_entries, p.knowledge_entry_tokens, p.knowledge_shown_tokens) == (200, 60, 600)
    assert (p.reflection_interval, p.reflection_max_tokens, p.reflection_transcript_tokens) == (40, 600, 1500)
    assert p.reflection_knowledge_tokens == 2000
    for key in ("knowledge_max_entries", "reflection_interval", "reflection_max_tokens"):
        with pytest.raises(ConfigError, match=f"prompt.{key}"):
            parse_config({"prompt": {key: 0}})
        with pytest.raises(ConfigError, match=f"prompt.{key}"):
            parse_config({"prompt": {key: "5"}})


def test_knowledge_config_round_trips(tmp_path):
    cfg = parse_config({"help": {"notes": False, "knowledge_base": True, "reflection": True},
                        "prompt": {"reflection_interval": 7}}, base_dir=tmp_path)
    write_config(cfg, tmp_path / "c.toml")
    text = (tmp_path / "c.toml").read_text()
    assert "knowledge_base = true" in text and "reflection = true" in text and "reflection_interval = 7" in text
    assert load_config(tmp_path / "c.toml") == cfg


def test_example_config_documents_the_new_keys():
    from tests.test_config import CONFIGS
    example = load_config(CONFIGS / "example.toml")
    assert example.help.knowledge_base is False and example.help.reflection is False and example.help.overridden == ()
    assert example.prompt == PromptConfig()
    text = (CONFIGS / "example.toml").read_text()
    for key in ("knowledge_base", "reflection", "knowledge_max_entries", "knowledge_entry_tokens", "knowledge_shown_tokens",
                "reflection_interval", "reflection_max_tokens", "reflection_transcript_tokens", "reflection_knowledge_tokens"):
        assert f"\n{key} = " in text, key


def test_old_run_folders_read_with_both_switches_off(tmp_path):
    cfg = parse_config({"help": {"preset": "baseline"}}, base_dir=tmp_path)
    write_config(cfg, tmp_path / "config.toml")
    lines = (tmp_path / "config.toml").read_text().splitlines()
    old = [l for l in lines if not l.startswith(("knowledge_base", "reflection", "knowledge_", "reflection_"))]
    (tmp_path / "config.toml").write_text("\n".join(old) + "\n")
    back = read_run_config(tmp_path)
    assert back.help.knowledge_base is False and back.help.reflection is False
    assert back.help.overridden == () and back.prompt == PromptConfig()
    # a run that used the knowledge base reads back as it was
    on = parse_config({"help": {"notes": False, "knowledge_base": True, "reflection": True}}, base_dir=tmp_path)
    (tmp_path / "b").mkdir()
    write_config(on, tmp_path / "b" / "config.toml")
    assert read_run_config(tmp_path / "b").help.reflection is True


# ---- model client -------------------------------------------------------------------


def test_model_client_max_tokens_override():
    client = ModelClient(Config().model)
    messages = [{"role": "user", "content": "hi"}]
    assert client.build_request(messages, seed=1)["max_tokens"] == 300
    assert client.build_request(messages, seed=1, max_tokens=600)["max_tokens"] == 600
    from harness.core.model_client import ModelError
    with pytest.raises(ModelError):
        client.build_request(messages, seed=1, max_tokens=0)


def test_more_memory_writes_than_the_limit_are_cut_and_the_answer_stands():
    """Until Nov 29, 2026 a sixth ``remember`` item refused the whole answer (``too_many_writes``);
    three reflections of one Gemma run, one of them an escalation's, lost their goals to it."""
    from harness.core.prompt import ReflectionReason, _reason_text
    from harness.core.reply import parse_reflection

    six = [{"name": f"n{i}", "text": "t"} for i in range(6)]
    parsed = parse_reply(body(remember=six, goals=["a"]), knowledge=True)
    assert [w.name for w in parsed.remember] == ["n0", "n1", "n2", "n3", "n4"]
    assert parsed.writes_cut == (6, 5) and parsed.goals == ("a",)
    assert parse_reply(body(remember=six[:5]), knowledge=True).writes_cut is None
    looked = parse_reflection(json.dumps({"reasoning": "r", "goals": ["b"], "remember": six}))
    assert looked.writes_cut == (6, 5) and looked.goals == ("b",) and len(looked.remember) == 5


def test_a_notice_carried_into_another_place_says_where_it_was_made():
    from dataclasses import replace
    from harness.core.config import HelpConfig
    from harness.core.prompt import ReflectionReason, _reason_text

    on = HelpConfig(ram_facts=True, loop_detection=True, exploration_map=True)
    here = ReflectionReason(event=None, milestone=False, interval=False, turns=12, first=False, area=12,
                            untried="The sign at (7,1) has not been read.")
    assert _reason_text(here, on).endswith("may be wrong. The sign at (7,1) has not been read.")
    left = replace(here, untried_place="Town - Lab")
    assert ("This was noted in Town - Lab, where you were then (you have left it since; the coordinates are of "
            "Town - Lab): The sign at (7,1) has not been read.") in _reason_text(left, on)
    assert "Town - Lab" not in _reason_text(left, replace(on, ram_facts=False))


def test_an_entry_is_stamped_with_the_place_its_coordinates_point_at():
    """A reflection runs after the act: an entry about the lab's (3,11), written when the player had
    walked out, was shown as "(written in Pallet Town, ...)" (Nov 29, 2026)."""
    k = KnowledgeBase()
    about = lambda text: "Town - Lab" if "(3,11)" in text else None
    k.apply(None, [MemoryWrite("Aide", "He stands at (3,11)."), MemoryWrite("Mom", "She said to go next door.")],
            turn=7, place="Town", about=about)
    places = {e.name: e.place for e in k.entries}
    assert places == {"Aide": "Town - Lab", "Mom": "Town"}
