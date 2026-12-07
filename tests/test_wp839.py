"""WP8.39: a clue at a blocker. Earlier texts the player saw that share a rare word in capitals with the text
of what blocks the way (``harness.core.clues``, ``harness.gen3.clue_watch``, the ``clues`` switch).

The real case (Qwen 4's long game, Dec 6, 2026): at turn 7418 a sailor on the S.S. Anne said "Our CAPTAIN is
a sword master. He's awesome at using CUT. They say he even teaches CUT to POKéMON!"; at turn 7695 the
Vermilion Gym's tree said "This tree looks like it can be CUT down!". ``fixtures/wp839/qwen4_index_t7694.json``
is the index rebuilt from that game's logs up to turn 7694 (``tools/clues_from_log.py --to-turn 7694
--index-json``; acts are turns), and ``qwen4_turn7700.state`` its turn-7700 checkpoint in Vermilion City with a
sidecar cut down to what a load needs.
"""
import dataclasses
import json
import shutil
from pathlib import Path

import pytest

from harness.core.clues import REPEAT_ACTS, ClueIndex, caps_runs, flat, match, note, quote
from harness.core.config import ConfigError, HelpConfig
from harness.gen3.clue_watch import IGNORE_TERMS, ClueWatch, battle_box, blocking_sentences
from harness.gen3.explore import Explorer, MapMemory, Person, StopInfo
from tests.test_loop import RIGHT, CorridorGame, last_user_text, run_game

FIX = Path(__file__).parent / "fixtures" / "wp839"

TREE = "This tree looks like it can be CUT\ndown!"
SAILOR = "Our CAPTAIN is a sword master. He's awesome at using CUT. They say he even teaches CUT to POKéMON!"


def index(*texts, ignore=IGNORE_TERMS):
    ix = ClueIndex(ignore=ignore)
    for act, (text, place) in enumerate(texts, start=1):
        ix.add(text, place, act)
    return ix


FILLER = [(f"Welcome to the {w} GYM! The {w} CENTER is near.", "Town") for w in
          ("RED", "BLUE", "GREEN", "PINK", "GOLD", "GRAY", "TEAL", "LIME")]


# --- key terms ---------------------------------------------------------------------------------------

def test_runs_are_the_names_in_capitals():
    runs = caps_runs("Our CAPTAIN is here. He's using CUT. RED put the OLD ROD in the KEY ITEMS POCKET. "
                     "Welcome to the S.S. ANNE! MT. MOON is north of ROUTE 4. I am OK.", IGNORE_TERMS)
    assert runs[("captain",)] == "CAPTAIN"
    assert runs[("cut",)] == "CUT"               # the full stop after CUT ends the run
    assert ("old", "rod") in runs and ("key", "items", "pocket") in runs
    assert runs[("s", "s", "anne")] == "S.S. ANNE"
    assert runs[("mt", "moon")] == "MT. MOON"
    assert ("route_4",) in runs                  # a numbered name is one word
    assert ("ok",) not in runs and ("i",) not in runs and ("he",) not in runs


def test_card_key_never_matches_the_pocket_every_item_names():
    ix = index(("RED put the OLD ROD in the KEY ITEMS POCKET.", "Vermilion City"),
               ("This is your TRAINER CARD.", "Pallet Town"), *FILLER)
    found = ix.find(["You need a CARD KEY to open this door."], 100, "door", "test")
    assert found["rare"] == ["CARD KEY"] and found["candidates"] == []


def test_a_longer_name_holds_the_shorter():
    ix = index(("TEAM ROCKET GRUNT would like to steal the FOSSIL.", "Mt. Moon"), *FILLER)
    found = ix.find(["Only TEAM ROCKET may pass."], 100, "x", "test")
    assert [c["shared"] for c in found["candidates"]] == [["TEAM ROCKET"]]


# --- matching ---------------------------------------------------------------------------------------

def test_the_sailor_is_found_for_the_tree_and_the_tree_itself_is_not():
    ix = index(("This tree looks like it can be CUT down!", "Cerulean City"),       # another tree: the same text
               (SAILOR, "S.S. Anne - 3F Corridor"),
               ("A fainted POKéMON can still use moves like CUT outside of battle.", "Route 2 - House"),
               *FILLER)
    found = ix.find([TREE], 50, "obj:5.1:3", "checked")
    assert found["rare"] == ["CUT"]
    assert all("tree looks like" not in c["text"] for c in found["candidates"])
    assert found["shown"][0]["text"] == SAILOR                 # CAPTAIN points somewhere: it ranks first
    line = note(found, 50)
    assert line.startswith('Something you saw earlier that mentions CUT: in S.S. Anne - 3F Corridor (48 turns ago): '
                           '"Our CAPTAIN is a sword master.')
    assert "teaches CUT to POKéMON!" in line


def test_a_common_word_is_no_key_term():
    gyms = [(f"The {c} GYM is the toughest around.", c.title()) for c in
            ("PEWTER", "CERULEAN", "VERMILION", "CELADON", "FUCHSIA", "SAFFRON")]
    ix = index(*gyms, *FILLER)
    found = ix.find(["The GYM's doors are locked…"], 100, "door", "stop")
    assert found["terms"]["gym"] >= 6 and found["rare"] == [] and found["shown"] == []


def test_the_blockers_own_texts_and_this_acts_are_never_offered():
    ix = ClueIndex(ignore=IGNORE_TERMS)
    ix.add("The guard said: ask about the SECRET KEY first.", "Gate", 5, source="obj:1.1:2")
    ix.add("Someone dropped a SECRET KEY in the river.", "Bridge", 9, source="obj:2.2:1")
    ix.add("I lost my SECRET KEY today!", "House", 20)                  # this act
    found = ix.find(["You need a SECRET KEY to pass."], 20, "obj:1.1:2", "stop", sources={"obj:1.1:2"})
    assert [c["place"] for c in found["candidates"]] == ["Bridge"]


def test_nothing_is_said_without_a_shared_rare_term():
    ix = index((SAILOR, "S.S. Anne"), *FILLER)
    assert note(ix.find(["Oh, wait there, the road's closed."], 100, "x", "stop"), 100) is None
    assert note(ix.find(["You can pass here only if you have the CASCADEBADGE."], 100, "y", "stop"), 100) is None


def test_the_same_clue_once_per_twenty_acts_for_the_same_blocker_and_never_a_weaker_one_instead():
    ix = index((SAILOR, "S.S. Anne - 3F Corridor"),
               ("Small trees can be chopped down using the move CUT. CUT is an HM technique.", "S.S. Anne - 2F"),
               ("If that SLOWBRO wasn't there, you could CUT down the small tree.", "Cerulean City"),
               *FILLER)
    first = ix.find([TREE], 100, "tree", "checked")
    assert len(first["shown"]) == 2
    assert ix.find([TREE], 101, "tree", "checked")["held"] == []     # matching alone records nothing (WP8.42)
    ix.commit("tree", first["shown"], 100)                          # the model was shown them
    again = ix.find([TREE], 100 + REPEAT_ACTS - 1, "tree", "checked")
    assert again["shown"] == [] and len(again["held"]) == 2        # SLOWBRO's line does not take their place
    other = ix.find([TREE], 101, "another tree", "checked")
    assert len(other["shown"]) == 2                                # another blocker: shown there too
    later = ix.find([TREE], 100 + REPEAT_ACTS, "tree", "checked")
    assert [s["text"] for s in later["shown"]] == [s["text"] for s in first["shown"]]


def test_the_quote_is_the_sentence_with_the_term_and_what_fits_around_it():
    long = ("Hello there! I am the sailor of this ship and I have a long story to tell you about the sea. "
            "Our CAPTAIN is a sword master. He's awesome at using CUT. The kitchen is downstairs, by the way. "
            "The weather has been fine all week long and the passengers are happy.")
    q = quote(long, {"cut"})
    assert "He's awesome at using CUT." in q and q.startswith("... ") and q.endswith(" ...")
    assert len(q) <= 130


def test_the_index_survives_a_save_and_merges():
    ix = index((SAILOR, "S.S. Anne - 3F Corridor"), *FILLER)
    ix.commit("tree", ix.find([TREE], 30, "tree", "checked")["shown"], 30)
    data = json.loads(json.dumps(ix.to_json()))
    back = ClueIndex(ignore=IGNORE_TERMS)
    back.add(SAILOR, "Somewhere else", 0)      # seen earlier than the saved sighting
    back.load_json(data)
    assert len(back.entries) == len(ix.entries)
    assert back.entries[next(iter(k for k in back.entries if "captain" in k))].place == "S.S. Anne - 3F Corridor"
    assert back.find([TREE], 35, "tree", "checked")["shown"] == []          # the repeat record came along


# --- the real game: the CUT case ------------------------------------------------------------------------

def real_index() -> ClueIndex:
    ix = ClueIndex(ignore=IGNORE_TERMS)
    ix.load_json(json.loads((FIX / "qwen4_index_t7694.json").read_text(encoding="utf-8")))
    return ix


def test_the_real_tree_brings_back_the_captain_and_the_hm():
    ix = real_index()
    found = ix.find([TREE], 7695, "obj:tree", "checked", skip={"red", "blue", "blastoise"})
    assert found["rare"] == ["CUT"]
    shown = [s["place"] for s in found["shown"]]
    assert shown == ["S.S. Anne - 2F Room 3", "S.S. Anne - 3F Corridor"]
    line = note(found, 7695)
    assert ('in S.S. Anne - 3F Corridor (277 turns ago): "Our CAPTAIN is a sword master. He\'s awesome at using CUT. '
            'They say he even teaches CUT to POKéMON!"') in line
    assert "CUT is an HM technique" in line
    assert all("tree looks like" not in c["text"] for c in found["candidates"])


def test_real_blockers_that_share_nothing_rare_say_nothing():
    ix = real_index()
    for words in (["Oh, wait there, the road's closed."],              # the gate guards: "thirsty" is no name
                  ["VIRIDIAN GYM's doors are locked…"],                 # VIRIDIAN, GYM: in dozens of texts
                  ["I absolutely forbid you from going through here!"]):
        assert note(ix.find(words, 7700, "x", "stop", skip={"red"}), 7700) is None


def test_held_out_clue_the_badge_guard_after_misty():
    found = real_index().find(["You can pass here only if you have the CASCADEBADGE."], 7700, "guard", "stop",
                              skip={"red", "blue", "blastoise"})
    assert [s["place"] for s in found["shown"]] == ["Cerulean City - Gym"]


# --- the Gen 3 triggers ------------------------------------------------------------------------------

def test_blocking_sentences_are_strict():
    assert blocking_sentences([TREE]) == ["This tree looks like it can be CUT down!"]
    assert blocking_sentences(["I'm on guard duty. Gee, I'm thirsty, though!", "Oh, wait there, the road's closed."]) \
        == ["Oh, wait there, the road's closed."]
    assert blocking_sentences(["You can pass here only if you have the CASCADEBADGE."])
    for ordinary in ("But, SQUIRTLE can't learn more than four moves.", "All your item needs fulfilled! POKéMON MART",
                     "The TRAINER blocked the BALL!", "I need a rest.", "Hey! Wait! Don't go out!",
                     "You need 30 kinds if you want the ITEMFINDER.", "Welcome to the S.S. ANNE!"):
        assert blocking_sentences([ordinary]) == [], ordinary


def test_battle_boxes_are_known():
    for box in ("Wild ZUBAT appeared!", "Go! BLASTOISE!", "Foe STARMIE used RECOVER!", "BLASTOISE fainted!",
                "BLASTOISE gained 120 EXP. Points!", "But, BLASTOISE can't learn more than four moves."):
        assert battle_box(box), box
    assert not battle_box(TREE) and not battle_box(SAILOR)


def explorer_with(*, tree=False, stop=None, talk=None):
    ex = Explorer()
    ex.acts = 50
    m = ex.maps["5.1"] = MapMemory("5.1", "Vermilion City", 40, 30)
    m.people[3] = Person("small tree", "thing", 19, 24, True)
    m.people[4] = Person("sailor", "person", 10, 4, True)
    if tree:
        ex.talks_begun = [("5.1", 3)]
    if talk is not None:
        ex.talks_begun = [("5.1", talk)]
    if stop is not None:
        m.stops[stop] = ex.acts
        m.stop_info[stop] = StopInfo("Oh, wait there", 1)
    return ex


def watch_with_filler(start: int = 11) -> ClueWatch:
    w = ClueWatch()
    for i, (text, place) in enumerate(FILLER):
        w.add(text, place, start + i)
    return w


def matched(w: ClueWatch, trigger):
    """What the loop does with an act's trigger (``harness.core.clues.match``)."""
    return match(ClueIndex(), w.rows(), trigger)


def test_checking_the_tree_triggers_and_a_sailors_words_are_kept_with_who_said_them():
    w = ClueWatch()
    assert w.after_act(explorer_with(talk=4), [SAILOR], {SAILOR: "overworld"}, "S.S. Anne - 3F Corridor", "5.1",
                       None, 10) is None                          # an ordinary conversation: no trigger
    assert w.rows() == [(SAILOR, "Vermilion City", 10, "a sailor said", "obj:5.1:4")]
    for i, (text, place) in enumerate(FILLER):
        w.add(text, place, 11 + i)
    trigger = w.after_act(explorer_with(tree=True), [TREE], {TREE: "other"}, "Vermilion City", "5.1", None, 50)
    assert trigger["kind"] == "checked" and trigger["blocker"] == "obj:5.1:3" and trigger["now"] == 50
    assert trigger["sources"] == ["obj:5.1:3"] and "pokemon" in trigger["skip"]
    line, found = matched(w, trigger)
    assert found["blocker"] == "obj:5.1:3"
    assert line.startswith('Something you saw earlier that mentions CUT: in Vermilion City (40 turns ago), a sailor said '
                           '"Our CAPTAIN')


def test_walking_into_a_checked_tree_triggers_from_its_text():
    w = watch_with_filler(6)
    w.add(SAILOR, "S.S. Anne", 5, "a sailor said", "obj:9.9:1")
    w.after_act(explorer_with(tree=True), [TREE], {}, "Vermilion City", "5.1", None, 40)
    trigger = w.after_act(explorer_with(), [], {}, "Vermilion City", "5.1",
                          "An object (small tree) is in the way at (19,24): face it and press A to check it.", 60)
    assert trigger["kind"] == "blocked" and trigger["words"] == ["This tree looks like it can be CUT down!"]
    assert "CAPTAIN" in matched(w, trigger)[0]
    unknown = w.after_act(explorer_with(), [], {}, "Vermilion City", "5.1",
                          "An object (small tree) is in the way at (3,3): face it and press A to check it.", 61)
    assert unknown is None                                       # a tree never checked: no text of its own


def test_a_stop_triggers_only_on_its_blocking_sentence():
    w = watch_with_filler(4)
    w.add("Did you bring the TEA for the guards?", "Celadon City", 3)
    boxes = ["I'm on guard duty. Gee, I'm thirsty, though!", "Oh, wait there, the road's closed."]
    trigger = w.after_act(explorer_with(stop=(4, 7)), boxes, {}, "Route 5 - South Entrance", "5.1", None, 40)
    assert trigger["kind"] == "stop" and trigger["words"] == ["Oh, wait there, the road's closed."]
    assert matched(w, trigger)[0] is None                        # "thirsty" is no name: nothing to match
    boxes = ["You can't go through here without the TEA."]
    trigger = w.after_act(explorer_with(stop=(4, 7)), boxes, {}, "Route 5 - South Entrance", "5.1", None, 41)
    assert trigger["kind"] == "stop" and "Celadon City" in matched(w, trigger)[0]
    boxes = ["Hey! Wait! Don't go out!", "It's unsafe! Wild POKéMON live in tall grass!"]
    assert w.after_act(explorer_with(stop=(4, 7)), boxes, {}, "Pallet Town", "5.1", None, 42) is None


def test_ordinary_acts_trigger_nothing_and_battle_text_is_not_kept():
    w = ClueWatch()
    acts = [["Welcome to our POKéMON CENTER!"], ["Wild ZUBAT appeared!", "Go! BLASTOISE!"],
            ["BLASTOISE is trying to learn a new move."], ["All your item needs fulfilled! POKéMON MART"],
            ["RED found one GREAT BALL!", "RED put the GREAT BALL in the POKé BALLS POCKET."], []]
    for n, boxes in enumerate(acts):
        modes = {b: "battle" for b in boxes if "ZUBAT" in b or "BLASTOISE" in b}
        assert w.after_act(explorer_with(), boxes, modes, "Somewhere", "5.1", None, n) is None
    texts = " ".join(row[0] for row in w.rows())
    assert "ZUBAT" not in texts and "BLASTOISE" not in texts and "GREAT BALL" in texts


def test_the_party_and_the_players_names_are_no_key_terms():
    w = watch_with_filler(2)
    w.add("BLASTOISE looks strong. RED is a fine trainer.", "Town", 1)
    w.names(["RED", "BLUE", "BLASTOISE"])
    assert w.after_act(explorer_with(), ["BLASTOISE can't go through here, RED."], {}, "Gate", "5.1", None, 30) is None


def test_kept_texts_survive_a_save_and_merge_by_latest_sighting():
    w = ClueWatch()
    w.add(SAILOR, "S.S. Anne - 3F Corridor", 9, "a sailor said", "obj:1.2:3")
    back = ClueWatch()
    back.add(SAILOR, "Somewhere else", 4)
    back.add(TREE, "Vermilion City", 12)
    back.load_json(json.loads(json.dumps(w.to_json())))
    assert back.rows() == [(SAILOR, "S.S. Anne - 3F Corridor", 9, "a sailor said", "obj:1.2:3"),
                           (flat(TREE), "Vermilion City", 12, None, None)]


# --- the switch and the loop -----------------------------------------------------------------------

def test_the_switch_is_opt_in_and_needs_the_texts_and_the_result_line():
    assert not HelpConfig().clues and not HelpConfig(preset="full").clues
    assert HelpConfig(clues=True).clues
    with pytest.raises(ConfigError):
        HelpConfig(clues=True, dialog_text=False)
    with pytest.raises(ConfigError):
        HelpConfig(clues=True, action_feedback=False)


CLUE = ('Something you saw earlier that mentions CUT: in S.S. Anne - 3F Corridor (1 turn ago), a sailor said '
        '"Our CAPTAIN is a sword master. He\'s awesome at using CUT. They say he even teaches CUT to POKéMON!".')


class ClueGame(CorridorGame):
    """Keeps the sailor's words, and its second act checks a tree (a ``clue_trigger``)."""

    def __init__(self):
        super().__init__(20)
        self.acts = 0

    def seen_texts(self):
        return [(text, place, 0, None, None) for text, place in FILLER] + \
            [(SAILOR, "S.S. Anne - 3F Corridor", 1, "a sailor said", "obj:1.1:1")]

    def act(self, presses, *, auto_advance_text=False):
        self.acts += 1
        result = super().act(presses, auto_advance_text=auto_advance_text)
        if self.acts == 2:
            return dataclasses.replace(result, clue_trigger={
                "kind": "checked", "words": [flat(TREE)], "blocker": "obj:2.2:3", "sources": ["obj:2.2:3"],
                "own_texts": [flat(TREE)], "skip": sorted(IGNORE_TERMS), "now": 2})
        return result


def test_the_loop_shows_the_clue_once_with_the_result_only_under_the_switch(tmp_path):
    on, trial_on = run_game(tmp_path / "on", ClueGame(), [RIGHT], budget=4, overrides={"help": {"clues": True}})
    assert CLUE not in last_user_text(on.calls[1])
    third = last_user_text(on.calls[2])
    assert f"## Result of your last action\nNow at x=2. {CLUE}" in third
    assert third.count(CLUE) == 1                                      # not in the history line of turn 2
    assert CLUE not in last_user_text(on.calls[3])
    off, trial_off = run_game(tmp_path / "off", ClueGame(), [RIGHT], budget=4)
    plain, _ = run_game(tmp_path / "plain", CorridorGame(20), [RIGHT], budget=4)
    for a, b in zip(off.calls, plain.calls):
        assert a["messages"] == b["messages"]                          # off: byte for byte the prompts without it
    for trial, shown in ((trial_on, True), (trial_off, False)):
        records = [json.loads(line) for line in (trial.path / "turns.jsonl").read_text().splitlines()]
        clues = records[1]["extra"]["clues"]
        assert clues["note"] == CLUE and clues["kind"] == "checked" and clues["candidates"][0]["text"] == SAILOR
        assert clues["shown_to_model"] is shown
        assert "clues" not in records[0]["extra"]


def test_a_game_without_seen_texts_logs_the_trigger_and_shows_nothing(tmp_path):
    class Bare(ClueGame):
        seen_texts = None
    model, trial = run_game(tmp_path, Bare(), [RIGHT], budget=3, overrides={"help": {"clues": True}})
    records = [json.loads(line) for line in (trial.path / "turns.jsonl").read_text().splitlines()]
    assert records[1]["extra"]["clues"]["kind"] == "checked" and records[1]["extra"]["clues"]["note"] is None
    assert "Something you saw earlier" not in last_user_text(model.calls[2])


class LookClueGame(ClueGame):
    """Every act checks the same tree (the act clock is ``now``), and the game can be put back (WP8.36)."""

    def seen_texts(self):
        return [(text, place, 0, None, None) for text, place in FILLER] + \
            [(SAILOR, "S.S. Anne - 3F Corridor", 0, "a sailor said", "obj:1.1:1")]

    def act(self, presses, *, auto_advance_text=False):
        self.acts += 1
        result = CorridorGame.act(self, presses, auto_advance_text=auto_advance_text)
        return dataclasses.replace(result, clue_trigger={
            "kind": "checked", "words": [flat(TREE)], "blocker": "obj:2.2:3", "sources": ["obj:2.2:3"],
            "own_texts": [flat(TREE)], "skip": sorted(IGNORE_TERMS), "now": self.acts})

    def snapshot(self):
        return {"x": self.x, "reached": list(self.reached), "acts": self.acts}

    def restore(self, snap):
        self.x, self.reached, self.acts = snap["x"], list(snap["reached"]), snap["acts"]
        return {"restored": True, "checks": {}, "tries": 1}


def test_a_look_around_leaves_the_models_clue_alone(tmp_path):
    """WP8.42: the operator checks the tree in the sandbox; the model's own check after the put-back still
    shows the clue (matching wrote the repeat record before, and the sandbox's check held the model's back)."""
    from tests.test_operator import play
    look = [("inspect_start", ""), ("inspect_press", "A"), ("inspect_end", ""), ("resume", "")]
    _, game, model, trial, _ = play(tmp_path, [RIGHT], [look], game=LookClueGame(), budget=3,
                                    overrides={"help": {"clues": True}})
    records = [json.loads(line) for line in (trial.path / "turns.jsonl").read_text().splitlines()]
    assert records[0]["extra"]["clues"]["held"] == [] and records[0]["extra"]["clues"]["shown_to_model"]
    assert "Something you saw earlier that mentions CUT" in last_user_text(model.calls[1])
    second = records[1]["extra"]["clues"]                                   # shown once: the repeat limit holds now
    assert second["note"] is None and len(second["held"]) == 1


def test_with_the_switch_off_no_clue_is_held(tmp_path):
    """WP8.42: nothing is shown with the switch off, so nothing is held back for later."""
    _, trial = run_game(tmp_path, LookClueGame(), [RIGHT], budget=3)
    records = [json.loads(line) for line in (trial.path / "turns.jsonl").read_text().splitlines()]
    for r in records:
        assert r["extra"]["clues"]["held"] == [] and r["extra"]["clues"]["note"] is not None
        assert r["extra"]["clues"]["shown_to_model"] is False


def test_the_final_box_is_kept_once_with_who_showed_it():
    """WP8.42: the box an act ends on (left out of its seen texts) is kept, with the conversation's source; an
    act that ends on it again keeps nothing; a later box of a conversation begun earlier keeps its source."""
    w = watch_with_filler()
    w.add(SAILOR, "S.S. Anne", 5, "a sailor said", "obj:9.9:1")
    trigger = w.after_act(explorer_with(tree=True), [], {}, "Vermilion City", "5.1", None, 50,
                          final=(TREE, "other"))
    assert trigger["kind"] == "checked" and "CAPTAIN" in matched(w, trigger)[0]
    tree = [r for r in w.texts.values() if r[0] == flat(TREE)]
    assert len(tree) == 1 and tree[0][4] == "a small tree showed" and tree[0][5] == "obj:5.1:3" and tree[0][6] == 1
    assert w.after_act(explorer_with(), [], {}, "Vermilion City", "5.1", None, 51, final=(TREE, "other")) is None
    assert tree[0][6] == 1 and tree[0][2] == 50                          # still on screen: no second sighting
    ex = explorer_with()
    ex._conv = ("5.1", 4, ["Ahoy!"])                                     # the sailor's talk, begun in an act before
    w.after_act(ex, [], {}, "Vermilion City", "5.1", None, 52, final=("I'm off to the S.S. ANNE now.", "other"))
    assert w.rows()[-1] == ("I'm off to the S.S. ANNE now.", "Vermilion City", 52, "a sailor said", "obj:5.1:4")
    assert w.after_act(explorer_with(), [], {}, "Gym", "5.1", None, 53, final=("Wild ZUBAT appeared!", "battle")) is None
    assert all("ZUBAT" not in r[0] for r in w.rows())


# --- in the emulator ----------------------------------------------------------------------------------

@pytest.mark.rom
def test_rom_the_vermilion_tree_brings_back_the_captain(rom_path, tmp_path):
    from harness.core.interfaces import WalkAround
    from harness.core.reply import action_from_json
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    state = tmp_path / "t7700.state"
    shutil.copy(FIX / "qwen4_turn7700.state", state)
    side = json.loads((FIX / "qwen4_turn7700.state.adapter.json").read_text(encoding="utf-8"))
    side["clues"] = {"texts": json.loads((FIX / "qwen4_index_t7694.json").read_text(encoding="utf-8"))["entries"]}
    (tmp_path / "t7700.state.adapter.json").write_text(json.dumps(side), encoding="utf-8")
    adapter = Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True, choice_types=False)
    adapter.resume(state)
    adapter.observe()

    def do(*items):
        r = adapter.act([action_from_json(x, "actions") for x in items], auto_advance_text=True,
                        walk_around=WalkAround(2.0, 4))
        adapter.observe()
        return r

    index = ClueIndex()                         # the loop's, as ``_with_clue`` uses it
    walk = do({"walk_to": [19, 24]})
    assert "next to (19,24), facing down" in walk.feedback
    assert walk.clue_trigger is None                                   # the tree was never checked: nothing to match
    check = do({"button": "A", "count": 1})
    assert check.clue_trigger["kind"] == "checked" and check.clue_trigger["now"] == adapter.events.acts
    line, found = match(index, adapter.seen_texts(), check.clue_trigger)
    assert found["rare"] == ["CUT"]
    assert "Our CAPTAIN is a sword master. He's awesome at using CUT." in line
    assert "S.S. Anne - 3F Corridor" in line and "CUT is an HM technique" in line
    index.commit(found["blocker"], found["shown"], check.clue_trigger["now"])   # the loop, once a prompt shows it
    again = do({"button": "A", "count": 1})
    line, found = match(index, adapter.seen_texts(), again.clue_trigger)
    assert line is None and len(found["held"]) == 2                     # the repeat limit
    blocked = do({"button": "DOWN", "count": 1})                        # walking into it: its text is known now
    assert blocked.clue_trigger["kind"] == "blocked"
    saved = tmp_path / "again.state"
    adapter.save_checkpoint(saved)
    data = json.loads((tmp_path / "again.state.adapter.json").read_text(encoding="utf-8"))
    tree = [e for e in data["clues"]["texts"] if e[0].startswith("This tree")]
    assert tree and tree[0][4] == "a small tree showed" and tree[0][5].startswith("obj:")


@pytest.mark.rom
def test_rom_the_tree_checked_with_auto_advance_off_still_brings_back_the_captain(rom_path, tmp_path):
    """WP8.42: with ``auto_advance_text`` off the tree's one box is still on screen when the A act ends, so it is
    in no act's seen texts; the box the act ends on is kept and matched all the same, and only once."""
    from harness.core.reply import action_from_json
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    state = tmp_path / "t7700.state"
    shutil.copy(FIX / "qwen4_turn7700.state", state)
    side = json.loads((FIX / "qwen4_turn7700.state.adapter.json").read_text(encoding="utf-8"))
    side["clues"] = {"texts": json.loads((FIX / "qwen4_index_t7694.json").read_text(encoding="utf-8"))["entries"]}
    (tmp_path / "t7700.state.adapter.json").write_text(json.dumps(side), encoding="utf-8")
    adapter = Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True, choice_types=False)
    adapter.resume(state)
    adapter.observe()

    def do(*items):
        r = adapter.act([action_from_json(x, "actions") for x in items], auto_advance_text=False)
        adapter.observe()
        return r

    def tree_row():
        return adapter.clues.texts[next(k for k in adapter.clues.texts if k.startswith("this tree"))]

    index = ClueIndex()
    do({"walk_to": [19, 24]})
    check = do({"button": "A", "count": 1})
    assert not any("tree looks like" in t for t in check.seen_text)      # the box is still on screen
    assert check.clue_trigger["kind"] == "checked"
    line, found = match(index, adapter.seen_texts(), check.clue_trigger)
    assert found["rare"] == ["CUT"] and "Our CAPTAIN is a sword master." in line
    assert tree_row()[4] == "a small tree showed" and tree_row()[5].startswith("obj:")
    times = tree_row()[6]
    close = do({"button": "A", "count": 1})
    assert close.clue_trigger is None                                   # closing it is no second sighting
    assert tree_row()[6] == times
