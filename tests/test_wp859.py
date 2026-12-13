"""Fix pack 3, messages, notices, replies and the goal menu (WP8.59; the audits of Dec 12 to 13, 2026).

States and records are built by ``tools/build_wp859_fixtures.py`` from the Terra, Luna and small-model games."""
import json
import shutil
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from harness.core.config import StuckConfig
from harness.core.interfaces import Choose, WalkAround
from harness.core.stuck import StuckDetector
from harness.gen3.facts import fingerprint

FIX = Path(__file__).parent / "fixtures" / "wp859"


@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)


def _resume(adapter, tmp_path, name):
    state = tmp_path / f"{name}.state"
    shutil.copy(FIX / f"{name}.state", state)
    shutil.copy(FIX / f"{name}.state.adapter.json", f"{state}.adapter.json")
    adapter.resume(state, keep_memory=True)
    return adapter.observe()


def _act(adapter, actions):
    from harness.core.reply import _parse_item
    items = [y for i, x in enumerate(actions)
             for y in _parse_item(x, i, pathfinder=True, menu_choice=True, explore=True, naming=True)]
    return adapter.act(items, auto_advance_text=True, walk_around=WalkAround())


# ---- items 38 and 39: a repeat that changed something is no repeat ---------------------------------------------------

def _facts_of(r):
    """The facts ``fingerprint`` reads, from a record of ``safari_records.json``."""
    battle = None if r["battlers"] is None else NS(battlers=[
        NS(**{k: b[k] for k in ("side", "battler", "species_id", "level", "hp", "max_hp", "status")},
           moves=[NS(pp=n) for n in b["pp"]]) for b in r["battlers"]])
    return NS(mode_state=NS(mode=r["mode"], detail=r["detail"], text=r["text"], text_printing=False,
                            waiting_for=r["waiting_for"]),
              snapshot=NS(map_group=r["map"][0], map_num=r["map"][1], x=r["x"], y=r["y"], facing=r["facing"],
                          dex_owned=r["owned"]),
              battle=battle, progress=frozenset(r["progress"]), data={"safari": r["safari"]} if r["safari"] else {})


def _replay(records):
    det, last, out = StuckDetector(StuckConfig()), None, []
    for r in records:
        s = det.observe(r["turn"], fingerprint(_facts_of(r)), r["progress"], actions=last, novelty=None,
                        place=r["location"])
        last = [json.dumps(r["actions"])]
        out.append(s)
    return out


def test_safari_balls_thrown_are_no_stuck_repeat():
    """Terra T17485 and T17490: the third ball at a Parasect at full HP was told "You have been in this exact
    situation 3 times recently ... Try something different", and the model threw a rock."""
    records = json.loads((FIX / "safari_records.json").read_text())
    assert [r["turn"] for r in records if r["nudge"]] == [17485, 17490]     # as the run was told
    assert not any(s.nudge for s in _replay(records))
    # the same menu with no ball thrown between is still one
    same = [dict(records[7], turn=i) for i in range(1, 4)]
    assert [bool(s.nudge) for s in _replay(same)] == [False, False, True]


def _overworld(**kw):
    r = dict(map=[3, 19], x=5, y=5, facing="up", mode="overworld", detail="free", text=None, waiting_for="free",
             battlers=None, progress=["exp:100", "bag:a", "tile:3.19:5,5"], owned=3, safari=None)
    r.update(kw)
    return fingerprint(_facts_of(r))


def test_the_situation_holds_what_a_repeat_can_have_changed():
    base = _overworld()
    assert base == _overworld()
    assert base != _overworld(progress=["exp:120", "bag:a", "tile:3.19:5,5"])      # a battle won
    assert base != _overworld(progress=["exp:100", "bag:b", "tile:3.19:5,5"])      # an item used
    assert base != _overworld(owned=4)
    a, b = (_overworld(safari={"balls": 20, "steps": n}) for n in (400, 392))
    assert a != b
    # money, flags and vars are not part of it: the Strength flag is set and cleared at every boulder
    assert base == _overworld(progress=["exp:100", "bag:a", "tile:3.19:5,5", "flags:9", "money:1", "vars:x"])


def test_a_menu_the_reader_cannot_list_is_told_apart_by_its_picture():
    """Terra T21657: the ferry's list in the island harbours reads only its question, on every page of the list."""
    from PIL import Image
    r = dict(map=[32, 5], x=8, y=6, facing="up", mode="overworld", detail="multichoice", waiting_for="menu",
             text="Ahoy, there!\nWhere do you want to sail?", battlers=None, progress=["exp:1"], owned=3, safari=None)
    one, two = (Image.new("RGB", (240, 160), c) for c in ((0, 0, 0), (200, 200, 200)))
    assert fingerprint(_facts_of(r), one) != fingerprint(_facts_of(r), two)
    r["text"] += "\n> SEVEN ISLAND\n  OTHER"
    assert fingerprint(_facts_of(r), one) == fingerprint(_facts_of(r), two)


def _walk(places):
    """The detector over a walk through ``places`` (a name per turn; each place one situation)."""
    det = StuckDetector(StuckConfig())
    return [bool(det.observe(i, p, {"p"}, actions=["A"], novelty=None, place=p).nudge)
            for i, p in enumerate(places, 1)]


def test_trips_to_different_places_are_no_repeat_but_a_door_is():
    assert _walk(["hall", "room 1", "hall", "room 2", "hall", "room 3", "hall"])[:7] == [False] * 7
    # in and out of one door: told on the fifth turn, as before
    assert _walk(["lab", "town"] * 3) == [False, False, False, False, True, False]
    assert _walk(["hall", "hall", "room 1", "hall"])[3]     # stayed once, left once: three times the same


def test_the_windows_places_survive_a_save():
    det = StuckDetector(StuckConfig())
    for i, p in enumerate(["hall", "room 1", "hall", "room 2"], 1):
        det.observe(i, p, {"p"}, novelty=None, place=p)
    state = json.loads(json.dumps(det.state()))
    assert not StuckDetector.from_state(StuckConfig(), state).observe(5, "hall", {"p"}, place="hall").nudge
    del state["window_places"]          # a save from before WP8.59
    old = StuckDetector.from_state(StuckConfig(), state)
    assert old.observe(5, "hall", {"p"}, place="hall").nudge


def test_a_species_newly_owned_is_something_new():
    from harness.gen3.explore import novelty_tokens
    from tests.test_explore import _facts
    assert novelty_tokens(_facts(owned=45), None, None) - novelty_tokens(_facts(owned=44), None, None) == {"owned:45"}


@pytest.mark.rom
def test_rom_a_ball_thrown_changes_the_situation(adapter, tmp_path):
    _resume(adapter, tmp_path, "terra_safari_17484")
    before = adapter.fingerprint()
    assert before == adapter.fingerprint()
    r = _act(adapter, [{"choose": "BALL"}])
    facts, _ = adapter.executor.facts()
    if facts.battle is None:
        pytest.skip("the ball held: " + r.feedback)
    assert "25," in adapter.fingerprint().split("safari:")[1]
    assert before != adapter.fingerprint()


# ---- item 54: L, R and menu names sent as buttons --------------------------------------------------------------------

NOTICE = "It's a posted notice…\n\nIf you're confused, ask for HELP!\nPress the L or R Button!"
NO_LR = "(There is no L or R button here: you have only A, B, UP, DOWN, LEFT, RIGHT, START and SELECT.)"


def _prompt(preset="full", feedback="Read the sign.", **kw):
    from harness.core.prompt import build_prompt
    from tests.test_prompt import make_config, make_history, observation
    config = make_config(preset)
    return build_prompt(config, "ADAPTER", observation(dialog_text=kw.pop("dialog", None)), feedback,
                        make_history(config), **kw).text


def test_a_text_that_names_the_l_or_r_button_says_once_there_is_none():
    """Qwen3.5 9B, Dec 13, 2026 (game 20261213-034143): the bedroom's notice, and the goal "Clear the sign at
    (11,1) by pressing L or R" from T16 to T300."""
    shown = _prompt(dialog=NOTICE, seen_text=(NOTICE,))
    assert shown.count(NO_LR) == 1 and f"Press the L or R Button!\n{NO_LR}" in shown
    gone_by = _prompt(seen_text=(NOTICE,))
    assert gone_by.count(NO_LR) == 1 and gone_by.index(NO_LR) < gone_by.index("## Dialog")
    assert NO_LR not in _prompt(dialog="Press the A Button. Let the ball button be.")
    assert NO_LR not in _prompt("pixels_only", dialog=NOTICE, seen_text=(NOTICE,))      # the text is not shown


def _raw(actions):
    return json.dumps({"reasoning": "go", "actions": actions})


def test_a_skip_for_a_button_names_it_and_the_allowed_ones():
    from harness.core.reply import InvalidReply, parse_reply, skip_reason, skipped_turn_text
    sent = _raw([{"walk_to": [11, 2]}, {"button": "L"}])
    text = skipped_turn_text("bad_button", reply=sent)
    assert text == ("Your last reply could not be used: action 2 has button 'L'; allowed buttons are A, B, UP, DOWN, "
                    "LEFT, RIGHT, START, SELECT, so nothing was pressed.")
    assert skipped_turn_text(skip_reason("bad_button", sent), history=True) == text.replace("Your last", "Your", 1)
    with pytest.raises(InvalidReply) as e:
        parse_reply(_raw([{"button": "FIGHT"}]), menu_choice=True)
    assert e.value.message.endswith('an entry of a menu is picked with {"choose": "FIGHT"}')
    for raw, choice in (("FIGHT", False), ("OK", True), ("L", True)):       # no such action, a key, a button
        with pytest.raises(InvalidReply) as e:
            parse_reply(_raw([{"button": raw}]), menu_choice=choice)
        assert "choose" not in e.value.message


# ---- item 60: what a cut-off reply was long with ---------------------------------------------------------------------

def test_a_cut_off_reply_is_told_what_was_long():
    from harness.core.reply import InvalidReply, cut_off_problem, retry_message, skip_reason, skipped_turn_text
    up = ", ".join(['{"button": "UP", "count": 4}'] * 35)
    repeated = '{"comment": "Back north.", "reasoning": "I head north.", "actions": [' + up + ', {"button": "UP"'
    assert skipped_turn_text("truncated", reply=repeated) == (      # Ornith 9B, 20261213-051337 T203
        'Your last reply was cut off before it finished, so nothing was pressed: the "actions" list repeated UP x4 35 '
        "times. One answer takes at most 12 presses.")
    one = _raw([{"button": "A"}])
    assert cut_off_problem(f"{one}\n\n{one}\n{one[:40]}").startswith("it held 2 JSON objects one after the other")
    assert cut_off_problem("", "I should think about it. " * 60).startswith("your thinking before it took up the room")
    assert cut_off_problem('{"comment": "ok", "reasoning": "' + "Wait, the door. " * 80).startswith('"reasoning" was long')
    assert cut_off_problem("I am stuck in the lab. " * 60).startswith("there was text before the JSON object")
    old = "Your last reply was cut off before it finished, so nothing was pressed. Keep the reasoning short."
    assert skipped_turn_text("truncated") == old == skipped_turn_text("truncated", reply="")
    assert "repeated UP x4" in skipped_turn_text(skip_reason("truncated", repeated), history=True)
    retry = retry_message(InvalidReply("truncated", "cut"), reply="", thinking="Let me see. " * 100)
    assert "your thinking before it took up the room" in retry and "reasoning to one or two" not in retry


# ---- item 61: the rules' own examples are never kept -----------------------------------------------------------------

BAKERY = "Try the green door next to the bakery"


def test_an_example_of_the_rules_is_not_kept_as_a_goal_an_entry_or_a_note(tmp_path):
    """Ornith 9B held it as a side goal from T217 to T246 (20261130 and the games of Dec 13, 2026)."""
    from harness.core.prompt import rules_text, without_examples
    from harness.core.reply import parse_reflection, parse_reply
    assert BAKERY in rules_text(False, knowledge=True, side_goals=True)
    flags = dict(knowledge=True, side_goals=True, place_notes=True, intent=True, rescue=True)
    real = "Find PROF. OAK's house in Pallet Town"
    body = {"reasoning": "go", "actions": [{"button": "A"}], "goals": [real], "side_goals": [BAKERY + ".", real],
            "remember": [{"name": "bakery", "text": None}, {"name": "door", "text": "The lab door opens."}]}
    kept, out, told = without_examples(parse_reply(json.dumps(body), **flags))
    assert kept.goals == (real,) and kept.side_goals == (real,) and len(kept.remember) == 2 and out == [BAKERY + "."]
    assert told == (f'"{BAKERY}." is an example from the rules, not something in your game, so it was not kept.')
    alone, _, _ = without_examples(parse_reply(json.dumps({**body, "side_goals": [BAKERY]}), **flags))
    assert alone.side_goals is None                                       # the list held before stays
    note = "The stairs at the back lead to a locked room and nothing else."
    reflected = parse_reflection(json.dumps({
        "reasoning": "x", "place_note": note, "remember": [{"name": "bakery", "text":
            "It was closed when I came. The woman in the blue house said it opens in the morning."}]}), place_notes=True)
    kept, out, told = without_examples(reflected)
    assert kept.place_note is None and kept.remember == () and "are examples from the rules" in told
    same = parse_reply(json.dumps({**body, "side_goals": ["Try the door next to the Mart"]}), **flags)
    assert without_examples(same) == (same, [], None)


def test_the_loop_tells_the_model_an_example_was_not_kept(tmp_path):
    from tests.test_knowledge_loop import RIGHT, kb_reply, kb_run, last_user_text, records
    morning = "Come back to the bakery in the morning"
    turns = [kb_reply(goals=["reach the end"]), kb_reply(goals=["reach the end", morning]), RIGHT]
    reflected = json.dumps({"reasoning": "x", "goals": [morning], "remember": []})
    _, _, model, trial = kb_run(tmp_path, turns, [reflected], budget=6, prompt={"reflection_interval": 3})
    recs = records(trial)
    assert recs[1].extra["knowledge"]["examples_dropped"] == [morning] and not recs[1].extra["knowledge"]["changes"]
    assert f'"{morning}" is an example from the rules' in last_user_text(model.of("turn")[2])
    assert recs[2].extra["reflection"]["examples_dropped"] == [morning]
    assert json.loads(trial.knowledge_path.read_text())["goals"] == ["reach the end"]
