"""Fix pack of the Dec 10 to 12, 2026 audits (WP7.74), item A1: a lesson about TMs is not a restatement.

The facts are those of Terra's game (``runs/20261210-222413_gpt-6.1-terra_resume_full``) at turns 12865 and
12946, where the TM compatibility notes below were refused as "it repeats what you are shown every turn"."""
import json
import shutil
from pathlib import Path

import pytest

from harness.core.memory import KnowledgeBase
from harness.core.reply import MemoryWrite

FIX = Path(__file__).parent / "fixtures" / "wp774"
FACTS = json.loads((FIX / "terra_facts.json").read_text())


@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)


def _resume(adapter, tmp_path, name):
    """A fixture of ``tools/build_wp774_fixtures.py``, resumed with its exploration memory."""
    state = tmp_path / f"{name}.state"
    shutil.copy(FIX / f"{name}.state", state)
    shutil.copy(FIX / f"{name}.state.adapter.json", f"{state}.adapter.json")
    adapter.resume(state, keep_memory=True)
    return adapter.observe()

TM_NOTES = {
    "12865": "Venusaur and Lapras could not learn TM40 Aerial Ace or TM46 Thief, while Pidgeotto, Beedrill, "
             "Butterfree, and CH'DING could learn both. None of the current party could learn TM28 Dig or TM01 Focus Punch.",
    "12946": "Venusaur and Lapras cannot learn TM31 Brick Break; Beedrill can.",
}


def test_tm_compatibility_seen_on_the_teach_screen_is_kept():
    for turn, text in TM_NOTES.items():
        k = KnowledgeBase(restate_share=0.5)
        [c] = k.apply(None, [MemoryWrite("TM compatibility", text, "saw")], turn=int(turn), shown=FACTS[turn])
        assert c.kind == "added", (turn, c)


def test_a_status_copy_with_the_same_facts_is_still_refused():
    k = KnowledgeBase(restate_share=0.5)
    copy = "Lapras Lv 46, HP 183/183, Surf 15/15, Ice Beam 10/10; Venusaur Lv 89, HP 255/255."
    [c] = k.apply(None, [MemoryWrite("party", copy)], turn=12946, shown=FACTS["12946"])
    assert (c.kind, c.reason) == ("refused", "restates")
    # a code name next to real numbers does not exempt a copy either
    copy = "Venusaur Lv 89, HP 255/255, Frustration 20/20, Strength 15/15; TM28 in the bag."
    [c] = k.apply(None, [MemoryWrite("party", copy)], turn=12946, shown=FACTS["12946"])
    assert (c.kind, c.reason) == ("refused", "restates")


# ---- A2: a lost battle names the trainer and the foe that won ------------------------------------------------------

def test_a_lost_trainer_battle_names_the_trainer_and_every_foe_met():
    """Terra T12479: Lorelei's fourth, Lapras Lv 54, won; the event named only the three it beat, as "a trainer's"."""
    from tests.test_events import EventLog, Game, _act
    log, game = EventLog(), Game()
    game.party = {1: "Venusaur", 2: "Lapras"}
    game.see(log)
    names = iter(["ELITE FOUR LORELEI"])

    def see(log_):
        return log_.see(game.facts(), bytes(game.flags), bytes(game.vars), trainer=lambda: next(names))
    game.see = see

    def foe(species, level):
        def change():
            game.mode, game.detail, game.trainer, game.text = "battle", "battle_action_menu", True, "What will?"
            game.foes = [(species, level)]
        return change

    def fall():
        game.hp = {1: 0, 2: 0}
    _act(log, game, (), foe("Dewgong", 52), foe("Cloyster", 51), foe("Slowbro", 52), foe("Lapras", 54), fall,
         lambda: setattr(game, "outcome", "lost") or game.say(None))
    assert log.events[0].facts == ["you lost a battle against ELITE FOUR LORELEI (Dewgong Lv 52, Cloyster Lv 51, "
                                   "Slowbro Lv 52 and Lapras Lv 54 met; Lapras Lv 54 was on the field at the end): "
                                   "your Venusaur and Lapras fainted"]


@pytest.mark.rom
def test_rom_the_loss_to_lorelei_names_her_and_her_lapras(adapter, tmp_path):
    """The run's turn 12478 from the replayed checkpoint (``terra_lorelei_12477``): POISON STING, then the loss."""
    from harness.core.interfaces import Choose, WalkAround
    _resume(adapter, tmp_path, "terra_lorelei_12477")
    adapter.act([Choose("FIGHT"), Choose("POISON STING")], auto_advance_text=True, walk_around=WalkAround())
    o = adapter.observe()
    # review #4: the battle record is saved with the checkpoint, so a resume mid-battle names every foe met
    assert ("you lost a battle against ELITE FOUR LORELEI (Dewgong Lv 52, Cloyster Lv 51, Slowbro Lv 52 and Lapras Lv "
            "54 met; Lapras Lv 54 was on the field at the end): your Lapras, Butterfree, Venusaur, Pidgeotto, Farfetch'd "
            "and Beedrill fainted") in o.events_text
    # A6 (T12479): the player had ridden the Seagallop and flown; "only follows ways you have already used" was false
    from harness.core.interfaces import GoTo
    r = adapter.act([GoTo("Route 21 - North")], auto_advance_text=True, walk_around=WalkAround())
    # WP7.76: the reason itself: a walking way used is known, and boulders standing again close it
    assert r.feedback == ("No way to Route 21 - North is known from here: on the ways you have used, the boulder at "
                          "(35,13) and the boulder at (19,15) in Victory Road - 3F and the boulder at (8,7) in Victory "
                          "Road - 2F stand in the way."), r.feedback


# ---- A3: a note about a person the player has talked to since ------------------------------------------------------

NOTE = "An islander said Lostelle went toward Bond Bridge."


def _kb_with_note():
    k = KnowledgeBase()
    k.apply_place("Three Island", NOTE, 10023)
    return k


def test_a_place_note_naming_a_person_talked_to_since_gets_their_last_words_under_the_switch():
    from harness.core.claims import ClaimChecker
    from harness.core.prompt import _place_notes_section
    asked = []

    def person(text, acts_since, quote=True):
        asked.append((text, acts_since, quote))
        return 'The little girl "LOSTELLE" at (3,4) in Three Island - House 1 was talked to 45 turns ago.'
    clocks = {10023: 10020}        # the act clock at the prompt of the turn the note was written
    for show in (False, True):
        claims = ClaimChecker(None, person=person, person_show=show, now=10334, clocks=clocks, clock=10330,
                              person_quote=show)
        _, body = _place_notes_section(_kb_with_note(), "Three Island", claims)
        assert ("(The little girl \"LOSTELLE\"" in body) is show, body
        assert claims.persons[0]["shown"] is show and claims.persons[0]["turn"] == 10023
    assert asked[0] == (NOTE, 10330 - 10020, False) and asked[1][2] is True
    claims = ClaimChecker(None, person=person, person_show=True, now=10334, clocks=clocks, clock=10330)
    assert claims.person_line("entry", "Rival Blue: BLUE fought RED", 3000) == "" and not claims.persons
    # review #5: a note whose turn has no clock (written before this process kept one) gets no line
    claims = ClaimChecker(None, person=person, person_show=True, now=10334, clocks={}, clock=10330)
    assert claims.person_line("place_note", NOTE, 10023) == ""


def test_person_check_needs_the_knowledge_base_and_ram_facts():
    from harness.core.config import ConfigError, HelpConfig
    assert HelpConfig(knowledge_base=True, notes=False, person_check=True).person_check
    with pytest.raises(ConfigError, match="person_check"):
        HelpConfig(person_check=True)


@pytest.mark.rom
def test_rom_lostelle_talked_to_at_home_after_the_note(adapter, tmp_path):
    """Terra T10289 talked to LOSTELLE at home; the Three Island note of T10023 still sent her toward Bond Bridge
    on the prompts of T10288 to T11285."""
    _resume(adapter, tmp_path, "terra_lostelle_10290")
    line = adapter.person_evidence(NOTE, 10290 - 10023)
    assert line == ('The little girl "LOSTELLE" at (3,4) in Three Island - House 1 was talked to 2 turns ago, after '
                    'this was written, and said "Hi, RED! You\'re always so cool!".')
    # review #2: without dialog_text, only where and when
    assert adapter.person_evidence(NOTE, 10290 - 10023, quote=False) == (
        'The little girl "LOSTELLE" at (3,4) in Three Island - House 1 was talked to 2 turns ago, after this was '
        'written.')
    assert adapter.person_evidence(NOTE, 1) is None              # written after the talk: nothing
    assert adapter.act_clock() == 10290
    assert adapter.person_evidence("Talk to the nurse in the Pokémon Center", 300) is None


# ---- A4a: a pushed boulder that is loaded is where it stands now ---------------------------------------------------

@pytest.mark.rom
def test_rom_parts_use_the_live_tile_of_a_pushed_boulder(adapter, tmp_path):
    """Terra T7774: at (19,15), the boulder just pushed to (19,16). The parts read its template (19,15): "Location:
    Victory Road - 3F (south part)" and "the north part is joined to this one only past the boulder at (19,15)".
    A boulder that has left the screen is put back at its template by the game (checked from the T7029 replay:
    walking back west, it spawned at (19,15)), so only a loaded boulder is read live."""
    o = _resume(adapter, tmp_path, "terra_vr3f_7773")
    assert "Location: Victory Road - 3F (north part)" in o.facts_text
    line = next(x for x in o.explored_reach_text.splitlines() if x.startswith("This place is"))
    assert "(19,15)" not in line and "you are in the north part" in line, line


# ---- A4b, c, d: Victory Road's switch gate, its reset, and the switches' state -------------------------------------

@pytest.mark.rom
def test_rom_a_failed_walk_names_the_closed_switch_gate_first(adapter, tmp_path):
    """Luna T34571 (and T29663, T32850, T35276, T36083): "the boulder at (4,12) closes the way, and pushing it cannot
    clear it" while the way north was the gate (12,14..15), closed again; the boulder is the other way."""
    from harness.core.interfaces import WalkAround, WalkTo
    o = _resume(adapter, tmp_path, "luna_vr1f_34570")
    assert "on a floor switch." in o.map_text and "pressed" not in o.map_text      # review #3: RAM, not the map
    assert "Floor switches on the screen: (20,16) not pressed." in o.facts_text
    r = adapter.act([WalkTo(20, 14), WalkTo(20, 11)], auto_advance_text=True, walk_around=WalkAround())
    assert ("then no way to (20,11) was found from here: (12,14..15) are blocked now and close the way (the ground "
            "there changed); another way is closed too: the boulder at (4,12) closes the way, and no run of up "
            "to 4 pushes from where you can walk opens it.") in r.feedback, r.feedback


@pytest.mark.rom
def test_rom_leaving_victory_road_for_route_23_says_the_scene_values_went_back(adapter, tmp_path):
    """Luna T35584: pret's Route23_OnTransition sets Victory Road's switch vars to 0; the result said only that the
    player entered Route 23, and on the way back "Since you were last here, (12,14..15) are blocked now"."""
    from harness.core.interfaces import Choose, WalkAround, WalkTo
    _resume(adapter, tmp_path, "luna_vr1f_35583")
    r = adapter.act([Choose("RUN"), WalkTo(11, 20)], auto_advance_text=True, walk_around=WalkAround())
    assert r.feedback.endswith("went through it into Route 23. When you entered Route 23, the game set its scene "
                               "values for Victory Road - 1F back to 0."), r.feedback


# ---- A5: no Surf facing fast water ----------------------------------------------------------------------------------

@pytest.mark.rom
def test_rom_a_walk_never_says_to_surf_onto_fast_water(adapter, tmp_path):
    """Qwen T15593 and T15621, Seafoam B4F: "the way to (12,15) goes on over the water at (12,13) ... press A to
    Surf", and the game answered "The current is much too fast! SURF can't be used here" (pret
    ``GetInteractedWaterScript``: MB_FAST_WATER)."""
    from harness.core.interfaces import WalkAround, WalkTo
    _resume(adapter, tmp_path, "qwen_seafoam_15592")
    r = adapter.act([WalkTo(12, 15)], auto_advance_text=True, walk_around=WalkAround())
    assert "Surf" not in r.feedback and "(12,13)" not in r.feedback, r.feedback


# ---- A7: the League after a loss; B10: what a white-out and a healing item restored --------------------------------

@pytest.mark.rom
def test_rom_whiting_out_at_the_league_says_the_defeat_flags_were_cleared_and_all_was_healed(adapter, tmp_path):
    """Terra T8742: lost to the Champion; pret's DoWhiteOut runs EventScript_ResetEliteFour. The result said only
    "Your party's HP is full again", and the League's doors were later "(6,2) is blocked now"."""
    from harness.core.interfaces import Choose, WalkAround
    _resume(adapter, tmp_path, "terra_champion_8741")
    r = adapter.act([Choose("FIGHT"), Choose("BULLET SEED")], auto_advance_text=True, walk_around=WalkAround())
    assert "Your party is fully healed again (HP and PP are full, no status conditions): Venusaur 230/230" in r.feedback
    assert r.feedback.endswith("The game cleared its flags that you had defeated LORELEI, BRUNO, AGATHA and LANCE.")


@pytest.mark.rom
def test_rom_a_closed_league_door_is_named_as_closed(adapter, tmp_path):
    """Terra T8755 (and T9032, T9114, T9359, T9880): go_to blamed "a person (woman with glasses) at (6,5)" and the
    exits list gave the closed door (6,2) a step count."""
    from harness.core.interfaces import GoTo, WalkAround
    o = _resume(adapter, tmp_path, "terra_lorelei_room_8754")
    assert ("- stairs or entrance (6,2): leads to Pokémon League - Bruno's Room; blocked now, so it cannot be used "
            "as it is") in o.explored_reach_text
    r = adapter.act([GoTo("Pokémon League - Champion's Room")], auto_advance_text=True, walk_around=WalkAround())
    assert r.feedback == ("No way was found from here to the stairs or entrance (6,2), toward Pokémon League - Bruno's "
                          "Room on the way to Pokémon League - Champion's Room: it is blocked now, so it cannot be "
                          "used as it is.")


def _mon(pp, hp=50, status=0):
    from types import SimpleNamespace
    move = SimpleNamespace(pp=pp, max_pp=10)
    return SimpleNamespace(usable=True, personality=7, hp=hp, max_hp=50, status=status, moves=(move,))


def _facts(mon, elixirs):
    from types import SimpleNamespace
    stack = SimpleNamespace(item_id=1, name="Max Elixir", quantity=elixirs)
    return SimpleNamespace(mode="overworld", party=(mon,),
                           snapshot=SimpleNamespace(bag={"Items": (stack,) if elixirs else ()}))


def test_a_full_heal_after_an_item_names_the_item():
    """Terra T11382: "Your party is fully healed" after a Max Elixir read as a nurse's healing."""
    from harness.gen3.actions import HEALED, _healed_sentence
    assert _healed_sentence([], _facts(_mon(2), 1), _facts(_mon(10), 0)) == (
        "After the Max Elixir you used, your party is fully healed: HP and PP are full and no status conditions are "
        "left.")
    assert _healed_sentence([], _facts(_mon(2), 1), _facts(_mon(10), 1)) == HEALED     # the nurse: nothing used


# ---- B9: battle and menu results ----------------------------------------------------------------------------------

def _act(adapter, *items):
    from harness.core.interfaces import WalkAround
    return adapter.act(list(items), auto_advance_text=True, walk_around=WalkAround())


@pytest.mark.rom
def test_rom_a_choose_that_frees_the_player_goes_on_to_the_walk(adapter, tmp_path):
    """Terra T8098: "Chose NO: the dialog closed and you can move. The screen changed after NO, so the action you sent
    after it was not run." """
    from harness.core.interfaces import Choose, WalkTo
    _resume(adapter, tmp_path, "terra_vr3f_no_8097")
    r = _act(adapter, Choose("NO"), WalkTo(34, 9))
    assert r.feedback.startswith("Chose NO: the dialog closed and you can move, then walked "), r.feedback
    assert "not run" not in r.feedback


@pytest.mark.rom
def test_rom_a_send_out_after_a_faint_claims_no_turn(adapter, tmp_path):
    """Terra T10219: "sent out BUTTERFREE in place of BEEDRILL, who had fainted, and the turn played out"."""
    from harness.core.interfaces import Choose
    _resume(adapter, tmp_path, "terra_faint_10218")
    r = _act(adapter, Choose("BUTTERFREE"), Choose("SEND OUT"), Choose("FIGHT"), Choose("SLEEP POWDER"))
    assert "sent out BUTTERFREE in place of BEEDRILL, who had fainted." in r.feedback, r.feedback
    assert "turn played out" not in r.feedback


@pytest.mark.rom
def test_rom_after_no_the_battle_menu_is_named(adapter, tmp_path):
    """Terra T12264: NO, the foe sent out its next Pokémon, and "The screen changed after NO"."""
    from harness.core.interfaces import Choose
    _resume(adapter, tmp_path, "terra_no_12263")
    r = _act(adapter, Choose("NO"), Choose("FIGHT"), Choose("SHOCK WAVE"))
    assert r.feedback.endswith("The battle menu was open again after NO, so the 2 actions you sent after it were not "
                               "run: send them again now."), r.feedback


@pytest.mark.rom
def test_rom_the_foes_protect_is_told(adapter, tmp_path):
    """Terra T12492: "chose SHOCK WAVE and the turn played out", "protected itself!" only in the text seen."""
    from harness.core.interfaces import Choose
    _resume(adapter, tmp_path, "terra_protect_12491")
    r = _act(adapter, Choose("FIGHT"), Choose("SHOCK WAVE"))
    assert "then chose SHOCK WAVE, but the foe's Wartortle protected itself, and the turn played out" in r.feedback


@pytest.mark.rom
def test_rom_after_a_field_swap_the_buttons_sent_run(adapter, tmp_path):
    """Terra T13163: B and a walk after a SWITCH were cut "after the screen changed"."""
    from harness.core.interfaces import Button, Choose, Press, WalkTo
    _resume(adapter, tmp_path, "terra_reorder_13162")
    r = _act(adapter, Choose("SWITCH"), Choose("LAPRAS"), Press(Button.B), WalkTo(6, 5), Press(Button.A))
    assert "VENUSAUR and LAPRAS changed places" in r.feedback and "The screen changed" not in r.feedback, r.feedback
    assert "then went back to the start menu" in r.feedback


@pytest.mark.rom
def test_rom_shift_in_a_double_battle_says_the_switch_is_chosen_and_whose_menu_is_next(adapter, tmp_path):
    """Qwen T15938: "Chose SHIFT: went back to the battle menu."; the model chose the switch again until "BLASTOISE has
    already been selected." (the coordinator's item of Dec 12, 2026)."""
    from harness.core.interfaces import Choose
    _resume(adapter, tmp_path, "qwen_double_15937")
    r = _act(adapter, Choose("SHIFT"))
    assert r.feedback.startswith("Chose SHIFT: the switch to BLASTOISE is chosen for this turn, and the battle menu "
                                 "opened for CH'DING"), r.feedback


# ---- B14: someone behind a counter --------------------------------------------------------------------------------

@pytest.mark.rom
def test_rom_walk_to_a_clerk_behind_a_counter_names_the_counter(adapter, tmp_path):
    """Terra T8743, T11494, T12573: walk_to (0,7), the Indigo Plateau clerk's tile, read "that tile can be stood on,
    but nothing on this map connects it to where you are" (the clerk was off the screen, at their template tile)."""
    from harness.core.interfaces import Button, Choose, Press, WalkTo
    _resume(adapter, tmp_path, "terra_champion_8741")
    _act(adapter, Choose("FIGHT"), Choose("BULLET SEED"))           # the loss: taken to the Pokémon Center
    r = _act(adapter, WalkTo(0, 7), Press(Button.A))
    assert r.feedback.startswith("No way to (0,7) was found from here: someone stands there behind the counter at "
                                 "(0,8); walk to (0,9), face the counter and talk across it."), r.feedback
    r = _act(adapter, WalkTo(0, 9), Press(Button.UP), Press(Button.A))
    assert r.feedback.endswith("then a choice menu appeared."), r.feedback


# ---- B16: the exits list and a walk_to agree --------------------------------------------------------------------

@pytest.mark.rom
def test_rom_the_exits_list_and_walk_to_agree_about_a_tile_on_another_level(adapter, tmp_path):
    """Qwen T15513, Seafoam B3F: walk_to (24,9) "nothing on this map connects it ... a walk from here leads into the
    north part", while the exits list said "12 steps from here to (24,9)": the ways read for Surf let a walker on
    level-4 land step down to level 3 as a surfer lands."""
    from harness.core.interfaces import WalkTo
    o = _resume(adapter, tmp_path, "qwen_seafoam_15512")
    assert "- stairs or entrance (24,8), in the north part: leads to Seafoam Islands - B4F; no way found from here" \
        in o.explored_reach_text
    r = _act(adapter, WalkTo(24, 9))
    assert "a walk from here leads into the north part" not in r.feedback
    assert r.feedback.endswith("(24,9) is in the north part of this place: the north part is 2 exits away by ways you "
                               "have used."), r.feedback


# ---- B13: the Move Deleter's screen ------------------------------------------------------------------------------

@pytest.mark.rom
def test_rom_the_move_deleters_screen_lists_no_move_to_learn(adapter, tmp_path):
    """Terra T9823: the screen read "choose a move to forget" with a fifth row "- (new)"."""
    from harness.core.interfaces import Choose
    _resume(adapter, tmp_path, "terra_deleter_9821")
    _act(adapter, Choose("VENUSAUR"))
    o = adapter.observe()
    from tests.test_tm_case import _no_about
    assert "\nDOUBLE TEAM PP 15/15: TYPE NORMAL, POWER ---, ACCURACY ---. The user creates" in o.dialog_text   # WP7.91
    assert _no_about(o.dialog_text).startswith("VENUSAUR Lv84: choose a move to forget\nCUT PP 30/30\nFRUSTRATION PP 20/20\n"
                                    "STRENGTH PP 15/15\nDOUBLE TEAM PP 15/15\nCANCEL\nSend"), o.dialog_text   # review #6: CANCEL row
    assert "(new)" not in o.dialog_text
    r = _act(adapter, Choose("CANCEL"))                 # the row can be chosen: the cursor goes up to it
    assert "CANCEL" in r.feedback and "not an entry" not in r.feedback, r.feedback


# ---- B12: holes -----------------------------------------------------------------------------------------------------

@pytest.mark.rom
def test_rom_a_hole_is_named_as_a_hole(adapter, tmp_path):
    """Terra T8286: Victory Road 3F's hole (34,18) was listed and told as "stairs or entrance" and "went through the
    entrance at (34,18)"; the model called it "the southern stairs that loop back"."""
    from harness.core.interfaces import Choose, WalkTo
    _resume(adapter, tmp_path, "terra_hole_8285")
    _act(adapter, Choose("RUN"))
    o = adapter.observe()
    assert "- hole (34,18), in the west part:" in o.explored_reach_text
    assert "hole (34,18)" in o.map_text and "up (34,18) hole" in o.map_text      # review #9: the map says so too
    assert "stairs or entrance (34,18)" not in o.map_text
    r = _act(adapter, WalkTo(34, 18))
    assert r.feedback.startswith("Went through the hole at (34,18) into Victory Road - 2F"), r.feedback


# ---- B11: the Vs Seeker -----------------------------------------------------------------------------------------

@pytest.mark.rom
def test_rom_a_vs_seeker_use_names_the_trainers_ready_again(adapter, tmp_path):
    """Terra T12212 (ten uses in all): "chose USE: the menu closed and you can move", and the people kept "trainer,
    already beaten" (SaveBlock1.trainerRematches holds who is ready)."""
    from harness.core.interfaces import Button, Choose, Press
    _resume(adapter, tmp_path, "terra_vsseeker_12211")
    r = _act(adapter, Press(Button.RIGHT), Press(Button.START), Choose("BAG"), Choose("VS SEEKER"), Choose("USE"))
    assert r.feedback.endswith("Ready for a rematch now: BIRD KEEPER ROGER (rocker) at (42,9)."), r.feedback
    o = adapter.observe()
    assert "BIRD KEEPER ROGER (rocker) (42,9) trainer, already beaten, ready for a rematch" in o.explored_reach_text


# ---- B8: screens that were not read ---------------------------------------------------------------------------------

@pytest.mark.rom
def test_rom_the_item_swap_question_of_give_is_read(adapter, tmp_path):
    """Terra T12768: GIVE to a holder, "Would you like to switch the two items?", read as "a screen the harness cannot
    read" (party_menu.c's Task_HandleSwitchItemsFromBagYesNoInput)."""
    from harness.core.interfaces import Choose
    _resume(adapter, tmp_path, "terra_give_12767")
    r = _act(adapter, Choose("IAPAPA BERRY"), Choose("GIVE"), Choose("VENUSAUR"))
    assert r.feedback.endswith("and now a question is waiting."), r.feedback
    o = adapter.observe()
    assert o.dialog_text.startswith("Would you like to switch the\ntwo items?\nYES\nNO"), o.dialog_text


@pytest.mark.rom
def test_rom_the_poke_flute_from_the_bag_settles_on_its_message(adapter, tmp_path):
    """Terra T9143 to T9146: the flute's fanfare read as an unknown screen; three turns of "nothing changed"."""
    from harness.core.interfaces import Choose
    _resume(adapter, tmp_path, "terra_flute_9142")
    r = _act(adapter, Choose("POKé FLUTE"), Choose("USE"))
    assert "chose USE: a message appeared. The text was advanced for you (2 boxes), and now the bag is open." \
        in r.feedback, r.feedback


@pytest.mark.rom
def test_rom_the_seagallop_ride_settles_at_the_harbor(adapter, tmp_path):
    """Terra T11126 (ten rides): "now a screen the harness cannot read is open", then one A to arrive."""
    from harness.core.interfaces import Choose
    _resume(adapter, tmp_path, "terra_ferry_11125")
    r = _act(adapter, Choose("TWO ISLAND"))
    assert "entered Two Island - Harbor, and you can move again." in r.feedback, r.feedback


# ---- the end credits ---------------------------------------------------------------------------------------------

@pytest.mark.rom
def test_rom_the_end_credits_and_the_title_screen_after_them_do_not_crash_an_act(adapter, tmp_path):
    """Terra T14438: during the credits after the Hall of Fame the trial ended with "ValueError: cannot read 33600
    bytes at 0x00000004" (``act_watch._boxes`` through a cleared ``gPokemonStoragePtr`` once the game is back at
    the title screen), and a resume from that checkpoint failed the same way before its first turn."""
    from harness.core.interfaces import Button, Press
    from harness.gen3.act_watch import read_watch
    _resume(adapter, tmp_path, "terra_credits_14438")
    for _ in range(3):
        _act(adapter, Press(Button.A))
        adapter.observe()
    w = read_watch(adapter.bridge, adapter.profile)
    assert w is None or isinstance(w.boxes, dict)


# ---- the review of Dec 12, 2026 (astra) ---------------------------------------------------------------------------

@pytest.mark.rom
def test_rom_review1_a_choose_that_changes_the_map_never_goes_on(adapter):
    """Review #1: YES to Dig, then UP: the act must stop at the map change, not walk in Celadon City."""
    from harness.core.interfaces import Button, Choose, Press
    from tests.test_wp227 import DIG, _adapter as wp227_adapter
    a = wp227_adapter(adapter.bridge, DIG)
    a.act([Press(Button.START), Choose("POKéMON"), Choose("DIGLETT"), Choose("DIG")], auto_advance_text=True)
    r = a.act([Choose("YES"), Press(Button.UP)], auto_advance_text=True)
    assert r.feedback.startswith("Chose YES: entered Celadon City."), r.feedback
    assert "moved" not in r.feedback and [str(x) for x in r.executed] == ["Choose(name='YES')"], r.executed


def test_review10_capital_status_codes_are_still_restatements():
    """Review #10: the code-name exemption had also stripped "LV46" and "HP183"."""
    k = KnowledgeBase(restate_share=0.5)
    [c] = k.apply(None, [MemoryWrite("party", "Lapras LV46 HP183, Venusaur LV89 HP255.")], turn=12946,
                  shown=FACTS["12946"])
    assert (c.kind, c.reason) == ("refused", "restates")


def test_review12_identical_foes_are_each_counted():
    """Review #12: a trainer's six Magikarp Lv 27 were one entry; foes are told apart by personality."""
    from types import SimpleNamespace
    from tests.test_events import EventLog, Game, _act
    log, game = EventLog(), Game()
    game.see(log)

    def foe(pid):
        def change():
            game.mode, game.detail, game.trainer, game.text = "battle", "battle_action_menu", True, "What will?"
            game.foes = [("Magikarp", 27)]
            game._pid = pid
        return change
    facts = game.facts

    def with_pid():
        f = facts()
        if f.battle is not None:
            f.battle.opponents = tuple(SimpleNamespace(absent=o.absent, species=o.species, level=o.level,
                                                       personality=getattr(game, "_pid", 0)) for o in f.battle.opponents)
        return f
    game.facts = with_pid
    _act(log, game, (), foe(1), foe(1), foe(2), foe(3), lambda: setattr(game, "outcome", "lost") or game.say(None))
    assert log.events[0].facts[0].startswith("you lost a battle against a trainer's Magikarp Lv 27, Magikarp Lv 27 and "
                                             "Magikarp Lv 27")


@pytest.mark.rom
def test_rom_review7_the_current_maps_layout_counts_as_held_for_fast_water(adapter, tmp_path):
    """Review #7: the fast-water rule applied to another map's parts only when its blocks differed from the layout;
    the current map and maps seen as their layout are held too (``ObjectState.held``)."""
    from harness.gen3.parts import ObjectState
    _resume(adapter, tmp_path, "qwen_seafoam_15592")
    objects = ObjectState(adapter.bridge, adapter.profile)
    key = "%d.%d" % adapter._flags.map_id()
    assert objects.held(key) and objects.live(key) is None       # Seafoam B4F as its layout: held all the same
    assert not objects.held("3.0")                               # a map not seen in this process


def test_review8_only_the_gate_that_opens_the_way_alone_is_named():
    """Review #8: two separate barriers; only the one on the way is named (each stretch tried alone, at its level)."""
    from harness.gen3.ground import _runs
    from harness.gen3.pathfind import opens_way
    from tests.test_pathfind import TextTerrain

    class Cached(TextTerrain):
        def __init__(self, rows):
            super().__init__(rows)
            self._cache = {}

        def tile(self, x, y, elevation):
            hit = self._cache.get((x, y, elevation))
            return hit if hit is not None else super().tile(x, y, elevation)

    t = Cached(["#######",
                "#@..#.#",
                "#.#####",
                "#.....#",
                "#######"])
    gate = [(3, 2), (5, 2)]                      # two closed stretches; only (5,2) leads to (5,1)
    second = [(5, 2)]
    target = (5, 1)
    assert opens_way(t, t.start(), 3, target, gate)
    alone = [x for run in _runs(gate) if opens_way(t, t.start(), 3, target, run) for x in run]
    assert alone == second


def test_review11_a_counter_side_someone_stands_on_is_not_offered():
    """Review #11: the tile to talk from must be one a walk ends on, not one someone stands on."""
    from harness.gen3.actions import _across_counter
    from harness.gen3.pathfind import Body
    from tests.test_pathfind import TextTerrain
    rows = ["#######",
            "#..P..#",            # the clerk at (3,1)
            "#..C..#",            # the counter at (3,2)
            "#..@..#",
            "#######"]
    t = TextTerrain([r.replace("C", "C") for r in rows])
    t.rows[2] = t.rows[2]
    free = _across_counter(t, (3, 3), 3, (3, 1))
    assert free is not None and free.near == (3, 3) and free.blockers == ((3, 2),)
    t.bodies = t.bodies + (Body((3, 3), (3, 3), 3),)                  # someone on the side to talk from
    taken = _across_counter(t, (1, 3), 3, (3, 1))
    assert taken is None or taken.near != (3, 3)
