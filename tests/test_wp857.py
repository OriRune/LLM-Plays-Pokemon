"""WP8.57: the operator's pinned goals whole, a done that names one, requests that end, notes in the goal's place.

From the GPT-6 Luna game of Dec 9 to 10, 2026 (``runs/20261209-195004_*`` and ``runs/20261210-085814_*``),
steered by a coach through the operator queue:

1. Pinned goals were cut like the model's own entries, at about 240 characters and mid-word ("Go through the
   op...", T20177; all three at T23256). Now a pinned goal is kept whole up to ``PINNED_GOAL_CHARS`` (600),
   a longer one cut after a whole sentence and marked "(cut)", and both the command line and the loop's
   answer say which goal was cut.
2. ``done`` naming a pinned goal in other words answered "it is not one of your goals" (T17335). Now it says
   the person running the game set it and only they take it off.
3. The asked line held a request while any key item handed over in its scene was in the bag: Cinnabar's
   "deliver this METEORITE to him" stood 2,000 turns after the Meteorite was delivered (the Tri-Pass and
   Town Map stayed), and the Fishing House's "Now, I have a request." 736+ turns on the Super Rod. Now a key
   item holds a request only when the asking box names it, or asks to carry something somewhere.
4. Goal notes described another place's tile of the same numbers ("In Silph Co. - 3F, (15,3) is a tile that
   can be looked at with A" under a Victory Road goal, T23357). Now a goal's coordinates are read in the place
   its words name (a part of a label too: "Mansion B1F", "Victory Road") or where it was written.

Without the ROM: 1 to 3 (3 from the runs' event logs, ``tests/fixtures/wp857/luna_asked.json``). With the
ROM (marked ``rom``): 4, on three checkpoints of the second run with its exploration memory of turn 23350
(the maps the old notes named, ``luna_memory_t23350.json``).
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from harness.core.loop import GOAL_LISTS
from harness.core.memory import PINNED_CUT_MARK, PINNED_GOAL_CHARS, KnowledgeBase, cut_pinned, pinned_cuts
from harness.core.operator import pinned_notes, read_commands
from harness.gen3 import events as ev

FIX = Path(__file__).resolve().parent / "fixtures" / "wp857"

# The coach's third pinned goal of T20177, as far as the prompt showed it, ended as it went on.
ROUTE = ("Take the 1F east stairs at (25,27) to B1F. From the landing at (34,29), do not press RIGHT or detour to "
         "the item ball at (6,21). If the east passage at x=33–35, y=20–21 is closed, use the statue from (24,30), "
         "facing UP. Go through the open gate and get the Secret Key.")
SABRINA = ("Defeat Sabrina at Saffron City Gym, just east of the Fighting Dojo on the north side of town, and earn "
           "the Marsh Badge.")


# ---- 1. pinned goals whole -------------------------------------------------------------------------------------

def test_a_pinned_goal_of_268_characters_is_kept_whole():
    k = KnowledgeBase()            # entry_tokens 60: the model's own entries are still cut at about 240
    [c] = GOAL_LISTS["pinned"](k, ["Stay on 2F.", ROUTE], 20177)
    assert len(ROUTE) == 268 and k.pinned == ("Stay on 2F.", ROUTE)       # before: "... Go through the op..."
    assert not c.cut and c.notice is None and "(cut" not in c.line()
    assert pinned_cuts(["Stay on 2F.", ROUTE]) == [] and pinned_notes(f"Stay on 2F.\n{ROUTE}") == []


def test_a_pinned_goal_over_the_cap_is_cut_after_a_whole_sentence_and_the_answer_says_which():
    long = " ".join([ROUTE] * 3)
    kept, cut = cut_pinned(long)
    assert cut and len(kept) <= PINNED_GOAL_CHARS and kept.endswith(f"Secret Key. Take the 1F east stairs at (25,27) to B1F. {PINNED_CUT_MARK}")
    one_sentence = "word " * 200                          # no sentence end: cut at a word, never mid-word
    kept, cut = cut_pinned(one_sentence.strip())
    assert cut and kept.endswith(f"word {PINNED_CUT_MARK}")
    k = KnowledgeBase()
    [c] = GOAL_LISTS["pinned"](k, ["Stay on 2F.", long], 22628)
    assert k.pinned[1].endswith(PINNED_CUT_MARK) and c.cut
    assert c.line().endswith("(goal 2 was over 600 characters and is shown cut after its last whole sentence, "
                             "marked (cut))")
    [note] = pinned_notes(f"Stay on 2F.\n{long}")
    assert note.startswith(f"pinned goal 2 is {len(long)} characters, over the 600 kept: it will be shown as ")
    assert note.endswith(f'to B1F. {PINNED_CUT_MARK}"')


def test_the_command_line_answers_with_the_cut(tmp_path, capsys):
    from harness.__main__ import main

    trial = tmp_path / "run" / "trial_1"
    (trial / "operator").mkdir(parents=True)
    long = " ".join([ROUTE] * 3)
    assert main(["operator", str(tmp_path / "run"), "pinned", "Stay on 2F.", long]) == 0
    out = capsys.readouterr().out
    assert "note: pinned goal 2 is 806 characters, over the 600 kept" in out and "sent pinned to" in out
    [cmd] = read_commands(trial / "operator")
    assert cmd.kind == "pinned" and cmd.text == f"Stay on 2F.\n{long}"           # the words go as written
    assert main(["operator", str(tmp_path / "run"), "pinned", "Stay on 2F.", ROUTE]) == 0
    assert "note:" not in capsys.readouterr().out


def test_the_prompt_shows_the_pinned_goal_whole():
    from harness.core.prompt import _pinned_section

    k = KnowledgeBase()
    k.set_pinned([ROUTE], 1)
    [(name, text)] = _pinned_section(k)
    assert name == "pinned" and f"1. {ROUTE}\n" in text


# ---- 2. done naming a pinned goal --------------------------------------------------------------------------------

def test_done_in_other_words_of_a_pinned_goal_says_who_takes_it_off():
    k = KnowledgeBase()
    k.set_pinned(["Silph Co. is finished: the 2F grunt and Giovanni are defeated.", SABRINA], 17000)
    k.apply(["Explore Pokémon Tower and find the way forward"], [], turn=17335)
    [c] = k.finish(["Defeat Sabrina at Saffron City Gym and earn the Marsh Badge"], 17335)
    assert c.kind == "refused" and c.reason == "pinned"                         # before: reason no_goal,
    assert "not one of your goals" not in c.notice                              # "it is not one of your goals"
    assert c.notice == ('"Defeat Sabrina at Saffron City Gym and earn the Marsh Badge" is a goal the person running '
                        'this game set ("Defeat Sabrina at Saffron City Gym, just east of the Fighting Dojo on the '
                        'north…"); only they take it off.')
    assert k.pinned[1] == SABRINA and k.goals == ("Explore Pokémon Tower and find the way forward",)
    # the same words: as since WP8.30; a goal of the model's own the done names: taken off as before
    [c] = k.finish([SABRINA], 17336)
    assert c.reason == "pinned" and "was set by the person running this game; only they can take it off" in c.notice
    [c] = k.finish(["Explore Pokemon Tower and find the way forward"], 17337)
    assert c.kind == "goals" and c.reason == "done" and k.goals == ()
    [c] = k.finish(["Buy a bicycle in Cerulean City"], 17338)
    assert c.reason == "no_goal" and "it is not one of your goals" in c.notice


def test_the_model_copy_of_a_pinned_goal_is_still_what_done_takes_off():
    k = KnowledgeBase()
    k.set_pinned([SABRINA], 1)
    k.apply([SABRINA, "Heal at the Pokémon Center"], [], turn=2)
    changes = k.finish(["Defeat Sabrina at Saffron City Gym and earn the Marsh Badge"], 3)
    # a rewording of the copy: the copy goes (the generic match), the pinned goal stays
    assert k.pinned == (SABRINA,) and SABRINA not in k.goals and not any(c.kind == "refused" for c in changes)


# ---- 3. requests that end ---------------------------------------------------------------------------------------

def _log(turn: int) -> ev.EventLog:
    data = json.loads((FIX / "luna_asked.json").read_text(encoding="utf-8"))[str(turn)]
    log = ev.EventLog()
    log.load_json(data["events"])
    items: dict[int, str] = {}
    for pocket, names in data["bag"].items():
        for name in names:
            items[len(items) + 1] = name
            if pocket == "Key Items":
                log._keys.add(name)
            elif pocket == "TM Case":
                log._to_use.add(name)
    log._keys.add("Meteorite")            # read in Key Items while held (at turn 22900 it is gone)
    log._base = ev._Base(items=items, party=None, badges=(), flags=b"", vars=b"")
    return log


METEORITE = ('in Cinnabar Island: "We keep in touch, being fellow maniacs. So, can I get you to deliver this '
             'METEORITE to him?"')


def test_the_meteorite_request_stands_on_the_meteorite_alone_and_ends_when_it_is_delivered():
    held = _log(21150)                                # the Meteorite, Tri-Pass and Town Map in the bag
    assert held.asked_text() == f"281 turns ago, {METEORITE} You were given Meteorite, which is still in your bag."
    gone = _log(22900)                                # delivered at T21187; the Tri-Pass and Town Map kept
    assert gone.asked_text() is None                  # before: "... You were given Tri-Pass and Town Map, ..."
    e = next(e for e in gone.events if "the bag gained Meteorite" in e.facts)
    assert gone._for_errand(e) == ["Meteorite"] and set(e.handed) == {"Meteorite", "Tri-Pass", "Town Map"}


def test_a_request_with_a_kept_key_item_it_does_not_name_lapses():
    log = _log(19350)                                 # 1,716 turns after the Fishing House; the Super Rod kept
    e = next(e for e in log.events if e.place == "Route 12 - Fishing House")
    assert e.handed == ["Super Rod"] and "Super Rod" in log._keys
    assert log._for_errand(e) == []                   # "Now, I have a request." names no item, carries nothing
    assert log.asked_text() is None                   # before: "... You were given Super Rod, which is still ..."


def test_a_key_item_held_up_only_a_request_that_names_it_or_asks_to_carry_something():
    def event(texts, items):
        return ev.Event(act=10, place="Somewhere", facts=[f"the bag gained {x}" for x in items],
                        kinds=["item_gained"] * len(items), texts=texts, open=False)

    log = ev.EventLog()
    log._keys |= {"Oak's Parcel", "Tri-Pass", "Town Map", "Meteorite", "Super Rod"}
    parcel = event(["His order came in.\nCan I get you to take it to him?"], ["Oak's Parcel"])
    assert log._for_errand(parcel) == ["Oak's Parcel"]                      # carrying: names nothing, holds all
    named = event(["So, can I get you to deliver\nthis METEORITE to him?"], ["Meteorite", "Tri-Pass", "Town Map"])
    assert log._for_errand(named) == ["Meteorite"]                          # the item named, and no other
    kept = event(["Take this and fish, young friend!", "Now, I have a request."], ["Super Rod"])
    assert log._for_errand(kept) == []
    assert ev._names_item(ev._fold("Bring OAK’S PARCEL to him"), "Oak's Parcel")
    assert not ev._names_item(ev._fold("the TOWN MAPS"), "Town Map")


# ---- 4. goal notes in the goal's place ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path))


def _at(adapter, tmp_path: Path, name: str):
    """The run's checkpoint ``name`` with the turn-23350 exploration memory (the maps the old notes named)."""
    heads = json.loads((FIX / "luna_heads.json").read_text(encoding="utf-8"))
    state = tmp_path / name
    shutil.copy(FIX / name, state)
    memory = json.loads((FIX / "luna_memory_t23350.json").read_text(encoding="utf-8"))
    Path(f"{state}.adapter.json").write_text(json.dumps({**heads[name], "exploration": memory}), encoding="utf-8")
    adapter.resume(state, keep_memory=True)
    return adapter.observe()


@pytest.mark.rom
def test_rom_a_victory_road_goal_is_read_in_victory_road(adapter, tmp_path):
    obs = _at(adapter, tmp_path, "luna_turn_023350.state")
    assert obs.location == "Victory Road - 1F"
    silph = next(m for m in adapter.explorer.maps.values() if m.name == "Silph Co. - 3F")
    assert (15, 3) in silph.looks                  # what the old note read: the only other place holding (15,3)
    goal = "Inspect the Victory Road boulder at (15,3) and determine how it relates to the requested route."
    assert adapter.spot_of(goal, written="Victory Road - 1F") == "Here in Victory Road - 1F, (15,3) is off screen now."
    # with no stamp (a goal from before WP8.16): the words still name Victory Road
    assert adapter.spot_of(goal) == "Here in Victory Road - 1F, (15,3) is off screen now."


@pytest.mark.rom
def test_rom_a_goal_written_and_read_in_the_gym_names_no_other_place(adapter, tmp_path):
    obs = _at(adapter, tmp_path, "luna_event_021592_stall.state")
    assert obs.location == "Viridian City - Gym"
    goal = "Go to (5,21) in Viridian City - Gym: ground you have not walked"
    gym = "Viridian City - Gym"
    # before: "... is off screen now. In Route 24, (5,21) is where you last saw CAMPER SHANE (camper)."
    assert adapter.spot_of(goal, about=gym, written=gym) == "Here in Viridian City - Gym, (5,21) is off screen now."


@pytest.mark.rom
def test_rom_mansion_b1f_is_the_pokemon_mansion_and_the_east_gate_is_not_safari_zone_east(adapter, tmp_path):
    obs = _at(adapter, tmp_path, "luna_turn_020400.state")
    assert obs.location.startswith("Pokémon Mansion - 2F")
    goal = ("Return to Mansion B1F and reopen the east gate from (24,30): face UP and choose YES once; leave the "
            "switch alone afterward")
    # before: "In Safari Zone - East, (24,30) is a tile you have seen. ..."
    assert adapter.spot_of(goal, written="Cinnabar Island") == (
        "In Pokémon Mansion - B1F, (24,30) is ground you have walked on. You are in Pokémon Mansion - 2F now.")
    assert adapter.spot_of("Return to Pokémon Mansion B1F and go to (24,30)", written="Cinnabar Island") == (
        "In Pokémon Mansion - B1F, (24,30) is ground you have walked on. You are in Pokémon Mansion - 2F now.")
    # a goal that names no place and was written here: read here, no other place guessed
    here = obs.location.split(" (")[0]
    assert adapter.spot_of("Go to (24,30)", written=here).startswith("Here in Pokémon Mansion - 2F, (24,30) is ")
    assert "Safari" not in adapter.spot_of("Go to (24,30)", written=here)
