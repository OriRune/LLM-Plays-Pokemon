"""Fix pack 3, messages, notices, replies and the goal menu (WP8.59; the audits of Dec 12 to 13, 2026).

States and records are built by ``tools/build_wp859_fixtures.py`` from the Terra, Luna and small-model games."""
import json
import re
import shutil
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from harness.core.config import StuckConfig
from harness.core.interfaces import Choose, WalkAround
from harness.core.stuck import StuckDetector
from harness.gen3.facts import fingerprint

FIX = Path(__file__).parent / "fixtures" / "wp859"


def wp859_old_words(text):
    """A result, note or explored text of this package in the words of the runs logged before it."""
    if not isinstance(text, str):
        return text
    text = re.sub(r"(already at \(-?\d+,-?\d+\)(?: in [^(,.]+(?:\([^()]*part\))?)?) "
                  r"\((?:open ground|tall grass|stairs or an entrance|stairs|an exit mat)(?:: press [A-Z]+ to use it)?\)",
                  r"\1", text)
    text = re.sub(r"(is (?:stairs|an exit mat)): stand on (?:this tile|it) and press [A-Z]+\.", r"\1.", text)
    text = re.sub(r" in the next place(?:: press [A-Z]+ to cross into it)?\.", ".", text)
    text = re.sub(r"nothing changed, because B deletes the last letter and none is typed \([^)]*\)", "nothing changed", text)
    return re.sub(r"(you stand at \(\d+,\d+\)): [A-Z]+ crosses it", r"\1", text)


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
def test_rom_the_number_owned_at_the_start_is_no_news(adapter):
    """A save from before the ``owned:`` token: each resume from it had counted as meeting something new (found by
    ``continue_from.py fidelity``: turns_since_novelty 105 in the log, 2 in the replay)."""
    from harness.gen3.scenarios import find_scenario
    adapter.start(find_scenario("S5"), 0)
    first = adapter.observe()
    owned = adapter.executor.facts()[0].snapshot.dex_owned
    assert owned and first.novelty and not any(t.startswith("owned:") for t in first.novelty)
    adapter._owned_before -= 1                  # one fewer when the game was taken up
    adapter._on_reading(adapter.executor.facts()[0], None)
    assert f"owned:{owned}" in adapter._novelty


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


# ---- item 62: what is at a place note's coordinates; what the tile already stood on is -------------------------------

LAB_NOTE = "The lab exit door at (16,13) leads back to Pallet Town"


def test_a_place_note_says_what_is_at_its_coordinates_under_goal_check(tmp_path):
    from harness.core.memory import KnowledgeBase
    from harness.core.prompt import build_prompt
    from tests.test_prompt import M_LOC, make_config, make_history, observation
    kb = KnowledgeBase()
    kb.add_place_note(M_LOC, LAB_NOTE, 231)
    kb.add_place_note(M_LOC, "Nobody here sells anything.", 232)
    for check in (True, False):
        config = make_config("full", knowledge_base=True, notes=False, place_notes=True, goal_check=check)
        text = build_prompt(config, "", observation(), "", make_history(config), None, knowledge=kb,
                            place_spots={LAB_NOTE: "Here in X, (16,13) is open ground."}).text
        lines = f"1. {LAB_NOTE} (turn 231)\n     (Here in X, (16,13) is open ground.)\n2. Nobody here sells anything. (turn 232)"
        assert (lines in text) is check and LAB_NOTE in text


@pytest.mark.rom
def test_rom_a_wrong_place_note_and_the_tile_already_stood_on(adapter, tmp_path):
    """Ornith 9B wrote the note on Route 1 at T231, saw it on 35 prompts and walked 38 steps to that tile."""
    seen = _resume(adapter, tmp_path, "ornith_route1")
    assert adapter.spot_of(LAB_NOTE, about=None, written=seen.location, reach=True) == (
        "In Pallet Town, (16,13) is a door to Pallet Town - Professor Oak's Lab, used 65 times. "
        "Here in Route 1, (16,13) is where you are standing.")
    result = _act(adapter, [{"walk_to": [16, 13]}, {"button": "A"}])
    assert result.feedback == "You are already at (16,13) in Route 1 (tall grass), then nothing changed."
    assert wp859_old_words(result.feedback) == "You are already at (16,13) in Route 1, then nothing changed."


@pytest.mark.rom
def test_rom_a_right_place_note_is_read_where_it_was_written(adapter, tmp_path):
    here = _resume(adapter, tmp_path, "ornith_pallet_edge").location
    note = adapter.spot_of("The door at (16,13) leads to Route 1", about=None, written=here, reach=True)
    assert here == "Pallet Town" and "it is a door to" in note and "In Route 1" not in note


# ---- items 45 and 58: stairs and the edge of a place say the press that uses them ------------------------------------

@pytest.mark.rom
def test_rom_a_facing_stairs_says_how_they_are_used(adapter, tmp_path):
    """Gemma E4B pressed A at them on 14 turns and was told only "... (10,2), is stairs."."""
    _resume(adapter, tmp_path, "e4b_stairs")
    note = _act(adapter, [{"button": "A"}]).blocked_note
    assert note == ("Nothing to interact with: the tile in front of you, (10,2), is stairs: stand on this tile and press "
                    "RIGHT.")
    assert wp859_old_words(note) == "Nothing to interact with: the tile in front of you, (10,2), is stairs."


@pytest.mark.rom
def test_rom_on_an_edge_that_leads_on_the_press_that_crosses_it_is_said(adapter, tmp_path):
    """Ornith 9B, T288 and T295 to T300: on (12,0), told nothing of UP."""
    seen = _resume(adapter, tmp_path, "ornith_pallet_edge")
    edge = "- north edge at x=12..13: leads to Route 1, used 14 times; you stand at (12,0)"
    assert f"{edge}: UP crosses it\n" in seen.explored_reach_text + "\n"
    assert f"{edge}\n" in wp859_old_words(seen.explored_reach_text) + "\n"
    note = _act(adapter, [{"button": "A"}]).blocked_note
    assert note == ("Nothing to interact with: the tile in front of you, (12,-1), is tall grass in the next place: press "
                    "UP to cross into it.")
    assert wp859_old_words(note) == "Nothing to interact with: the tile in front of you, (12,-1), is tall grass."
    assert "crossing into Route 1" in _act(adapter, [{"button": "UP"}]).feedback


# ---- item 44: a small room's floor is no goal while there is another -------------------------------------------------

def test_the_goal_menu_offers_a_rooms_floor_only_when_nothing_else_is():
    """Gemma E4B, T51 (20261213-012202): offered and took "Go to (4,3) in ... your house 2F", and stayed upstairs."""
    from harness.core.goal_menu import Candidate, choose_candidates
    from harness.gen3.goal_menu import goal_candidates, is_small_room
    room = "Pallet Town - your house 2F"
    target = "Ground you have not walked: (4,3), 10 steps from here (west of you)."
    untried = ("How far this place goes to the south has not been seen. Elsewhere, nearest first: in Pallet Town (through "
               "2 exits): 3 signs not read, the north, south and east not seen.")
    town = "Go to Pallet Town: 3 signs not read, the north, south and east not seen"
    floor = [f"Go to (4,3) in {room}: ground you have not walked", f"Find how far {room} goes to the south"]

    def offered(untried, **kw):
        prompt = f"{target}\n{untried}"
        items = goal_candidates(target=target, asked=None, untried=untried, location=room, prompt_text=prompt,
                                reach_text=True, **kw)
        kept, dropped = choose_candidates([Candidate.from_json(i) for i in items], prompt, [])
        return [c.text for c in kept], {d["why"] for d in dropped}

    assert offered(untried) == ([floor[0], town, floor[1]], set())
    assert offered(untried, small_room=True) == ([town], {"offered only when nothing else is"})
    assert offered("", small_room=True)[0] == floor[:1]          # nothing else: the floor it is
    four = {"up", "down", "left", "right"}
    assert is_small_room(12, 9, four) and not is_small_room(12, 9, {"up"})          # a room; a small route
    assert not is_small_room(40, 20, four)                                          # a floor of Silph Co.


@pytest.mark.rom
def test_rom_the_adapter_knows_a_small_room(adapter, tmp_path):
    here = _resume(adapter, tmp_path, "e4b_stairs").location
    target = "Ground you have not walked: (4,3), 10 steps from here (west of you)."
    ask = dict(target=target, asked=None, untried=None, prompt_text=target, reach_text=True)
    assert [c.get("last") for c in adapter.goal_candidates(location=here, **ask)] == [True]
    assert [c.get("last") for c in adapter.goal_candidates(location="Route 1", **ask)] == [None]


# ---- items 37, 32 and 40: what a later press of the act made of it ---------------------------------------------------

@pytest.mark.rom
def test_rom_an_earlier_as_note_is_dropped_when_a_later_a_opened_something(adapter, tmp_path):
    """Terra T16250: the fifth A found an Ultra Ball at (15,22); the note was of (17,21), where the model then
    stored the ball."""
    _resume(adapter, tmp_path, "terra_beach")
    press = [{"button": b} for b in ("DOWN", "A", "LEFT", "A", "LEFT", "A", "UP", "A", "LEFT", "A")]
    _, result = _resume(adapter, tmp_path, "terra_beach"), _act(adapter, press)
    assert "Bag gained Ultra Ball x1." in result.feedback and result.blocked_note is None
    _resume(adapter, tmp_path, "terra_beach")
    assert "(17,21), is open ground" in _act(adapter, press[:8]).blocked_note     # nothing opened: the note stays


@pytest.mark.rom
def test_rom_the_press_that_surfs_is_not_asked_for_again(adapter, tmp_path):
    """Luna T42516: "DOWN, A" at the water, the question up, and the note said "press A to Surf"."""
    _resume(adapter, tmp_path, "luna_shore")
    result = _act(adapter, [{"button": "DOWN"}, {"button": "A"}])
    assert "a yes/no question appeared" in result.feedback
    assert result.blocked_note == "Water is in the way at (10,79): it cannot be walked on."
    _resume(adapter, tmp_path, "luna_shore")
    assert _act(adapter, [{"button": "DOWN"}]).blocked_note.endswith("You face it now: press A to Surf.")


@pytest.mark.rom
def test_rom_a_choose_whose_text_led_to_another_place_ends_the_act(adapter, tmp_path):
    """Terra T17563: YES at the Safari Zone's desk, then a walk_to a tile of the room just left ran in the Zone."""
    _resume(adapter, tmp_path, "terra_gate")
    result = _act(adapter, [{"choose": "YES"}, {"walk_to": [4, 1]}])
    assert result.feedback.startswith(
        "Answered YES, then the text was advanced for you (5 boxes) and entered Safari Zone - Center.")
    assert result.feedback.endswith("The place changed after YES, so the action you sent after it was not run.")
    assert result.stop_event == "map_changed" and result.details["not_run"] == 1 and "walks" not in result.details


# ---- item 43: an event's quote is cut between words ------------------------------------------------------------------

def test_a_quote_too_long_is_cut_at_a_word():
    """Ornith 9B, T140: "... ...o you want to give a nickname to this BULBASAUR?"."""
    from harness.gen3.events import HISTORY_QUOTE_TOKENS, quote
    boxes = ["RED received the BULBASAUR from PROF. OAK!", "Do you want to give a nickname to this BULBASAUR?"]
    assert quote(boxes, budget=HISTORY_QUOTE_TOKENS) == "... you want to give a nickname to this BULBASAUR?"
    for budget in range(4, 14):
        words = quote(boxes, budget=budget).removeprefix("... ")
        assert f" {words}" in f" {boxes[1]}"
