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
    assert "you lost a battle against ELITE FOUR LORELEI (Lapras Lv 54 met): your Beedrill fainted" in o.events_text
