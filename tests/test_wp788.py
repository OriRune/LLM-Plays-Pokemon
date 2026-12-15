"""The Hall of Fame and the end credits (item 152), choose on the main menu (153), a move never used because the
player's Pokémon fainted first (154) and members healed by a white-out told as revived (155): WP7.88, Terra's game of
Dec 14, 2026 (``runs/20261214-133249_gpt-6.1-terra_resume_full``), T31962 to T32218.

Item 152: after the Champion (T32143) the Hall of Fame read as ``unknown`` and the credits' scenery maps as places
entered ("Pressed A: entered Viridian City", "The game moved you from (18,16) to (31,29)"), about 70 turns of A, B
and START, notices and an escalation."""
import gzip
import shutil
from pathlib import Path

import pytest

from harness.core.interfaces import WalkAround
from harness.core.reply import _parse_item

FIX = Path(__file__).resolve().parent / "fixtures" / "wp788"


# ---- words, without the game ------------------------------------------------------------------------------------------

def test_the_mode_line_says_when_the_credits_are_over():
    from harness.gen3.facts import mode_words
    from harness.gen3.mode import ModeState
    rolling = ModeState("other", "credits", False, None, "x", False, {}, None)
    over = ModeState("other", "credits", True, "menu", "x", False, {}, None)
    assert mode_words(rolling) == "the end credits are rolling"
    assert mode_words(over) == "the end credits are over: THE END is on the screen"
    assert mode_words(ModeState("other", "hall_of_fame", False, None, "x", False, {}, None)) == "the Hall of Fame is shown"


def test_auto_advance_never_presses_a_through_the_ending():
    from harness.gen3.actions import _AUTO_ENDINGS, auto_stop
    from harness.gen3.mode import ModeState
    for detail in ("hall_of_fame", "credits"):
        ms = ModeState("other", detail, True, "menu", "x", False, {}, None)
        assert auto_stop(ms, "idle", True) == detail and detail in _AUTO_ENDINGS


def test_the_main_menu_is_a_menu_to_choose_from():
    from harness.gen3.actions import MENU_DETAILS, kind, MENU_KIND
    from harness.gen3.mode import ModeState
    assert "main_menu" in MENU_DETAILS
    assert kind(ModeState("other", "main_menu", True, "menu", "> CONTINUE\n  NEW GAME", False, {}, None)) == MENU_KIND


# ---- on the game ------------------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def bridge(rom_path):
    from harness.emu.bridge import MgbaBridge
    return MgbaBridge(rom_path)


@pytest.fixture
def play(bridge, tmp_path):
    def start(name):
        from harness.gen3.adapter import Gen3Adapter
        adapter = Gen3Adapter(bridge, map_style="rays", menu_choice=True)
        state = tmp_path / "start.state"
        shutil.copy(FIX / f"{name}.state", state)
        Path(f"{state}.adapter.json").write_bytes(gzip.decompress((FIX / f"{name}.state.adapter.json.gz").read_bytes()))
        adapter.resume(state, keep_memory=True)
        return adapter, adapter.observe()
    return start


def act(adapter, *items):
    parsed = [y for i, x in enumerate(items) for y in _parse_item(x, i, pathfinder=True, menu_choice=True)]
    result = adapter.act(parsed, auto_advance_text=True, walk_around=WalkAround())
    return result, adapter.observe()


def memory(adapter):
    ex = adapter.explorer
    return sorted(ex.maps), list(ex.crossings), {k: repr(v) for k, v in ex.stays.items()}


@pytest.mark.rom
def test_the_hall_of_fame_and_the_credits_are_told_as_what_they_are(play):
    """From the Hall of Fame right after the Champion: its A runs the whole credits in one act, to THE END; none of
    their scenery maps is a place entered or remembered; A at THE END restarts the game from its title screen."""
    adapter, obs = play("hof_32144")
    assert obs.location == "Pokémon League - Hall of Fame"
    assert "Mode: the Hall of Fame is shown" in obs.facts_text
    assert obs.dialog_text.startswith("The Hall of Fame: the game is entering your team")
    r, obs = act(adapter, {"button": "A", "count": 1})
    assert r.feedback == "Pressed A: the Hall of Fame went on, and now it waits for A.", r.feedback
    assert obs.dialog_text.endswith("A goes on.")
    before = memory(adapter)
    r, obs = act(adapter, {"button": "A", "count": 1})
    assert r.feedback == "Pressed A: the end credits began, and now THE END is on the screen.", r.feedback
    assert r.details["settles"][-1][0] == "idle"
    assert obs.location == "the end credits" and obs.novelty is None and obs.explored_text is None
    assert obs.facts_text.startswith("Location: none: these are the end credits, and the places they show are scenery")
    assert "Mode: the end credits are over: THE END is on the screen" in obs.facts_text
    assert obs.dialog_text.startswith("The end credits are over: THE END is on the screen. A closes it")
    assert memory(adapter) == before
    r, obs = act(adapter, {"button": "A", "count": 1})
    assert r.feedback.startswith("Pressed A: the end credits ended, and the game restarted from its title screen")
    assert obs.location == "the title screen" and memory(adapter) == before


@pytest.mark.rom
def test_a_save_in_the_middle_of_the_credits(play):
    """Turn 32200's checkpoint, on Fuchsia City's scenery: no place, nothing remembered, no "entered" or "moved you"."""
    adapter, obs = play("credits_32200")
    assert obs.location == "the end credits" and obs.novelty is None and obs.map_text is None
    assert obs.dialog_text.startswith("The end credits are rolling. The game plays them by itself")
    before = memory(adapter)
    r, obs = act(adapter, {"button": "START", "count": 1})
    assert r.feedback == "Pressed START: the end credits went on, and now THE END is on the screen.", r.feedback
    assert memory(adapter) == before


@pytest.mark.rom
def test_choose_on_the_main_menu(play):
    """T32218: 'Could not choose "CONTINUE" because no menu the harness can read is open.'"""
    adapter, obs = play("main_menu_32218")
    assert obs.location == "the game's main menu"
    r, _ = act(adapter, {"choose": "MYSTERY GIFT"})
    assert "The entries are: CONTINUE, NEW GAME." in r.feedback, r.feedback
    r, obs = act(adapter, {"choose": "CONTINUE"})
    assert r.feedback.startswith("Chose CONTINUE. The game replayed earlier moments of your journey"), r.feedback
    assert obs.location == "the replay of earlier moments (Previously on your quest)"


# T31962 to T31973 as logged: Lance's Aerodactyl, BUTTERFREE out
LANCE = (
    ({"choose": "FIGHT"}, {"choose": "SLEEP POWDER"}),
    ({"choose": "VENUSAUR"}, {"choose": "SEND OUT"}),
    ({"choose": "FIGHT"}, {"choose": "FRUSTRATION"}),
    ({"choose": "BEEDRILL"}, {"choose": "SEND OUT"}),
    ({"choose": "BAG"}, {"choose": "REVIVE"}, {"choose": "USE"}, {"choose": "VENUSAUR"}),
    ({"choose": "VENUSAUR"}, {"choose": "SEND OUT"}),
    ({"choose": "FIGHT"}, {"choose": "STRENGTH"}),
    ({"choose": "FIGHT"}, {"choose": "STRENGTH"}),
    ({"choose": "LAPRAS"}, {"choose": "SEND OUT"}, {"choose": "FIGHT"}, {"choose": "SURF"}),
    ({"choose": "FIGHT"}, {"choose": "SURF"}),
    ({"choose": "TOGEPI"}, {"choose": "SEND OUT"}),
    ({"choose": "FIGHT"}, {"choose": "METRONOME"}),
)


@pytest.mark.rom
def test_a_move_never_used_because_the_pokemon_fainted_first(play):
    """T31962: "chose SLEEP POWDER and battle text appeared" while the foe's ANCIENTPOWER knocked BUTTERFREE out first;
    also T31964, T31971, T31973. T31969 (STRENGTH used, then the foe's move) stays as it was. T31973's white-out healed
    the party, and its members read "(revived)" as after a Revive (item 155); T31966's Revive still does."""
    adapter, _ = play("lance_31962")
    said = [act(adapter, *items)[0] for items in LANCE]
    feedback = [r.feedback for r in said]
    for i, who in ((0, "SLEEP POWDER, but BUTTERFREE"), (2, "FRUSTRATION, but VENUSAUR"), (9, "SURF, but LAPRAS"),
                   (11, "METRONOME, but TOGEPI")):
        assert f"chose {who} fainted before it could move, and battle text appeared" in feedback[i], feedback[i]
        assert said[i].details["not_used"][-1]["why"] == "fainted"
    for i in (6, 7):
        assert "chose STRENGTH" in feedback[i] and "before it could move" not in feedback[i], feedback[i]
    assert "Venusaur (not on the field) HP 0→143/286 (revived)." in feedback[4]
    assert "You whited out and were taken to Indigo Plateau - Pokémon Center 1F, and the loss cost you ¥" in feedback[11]
    assert "Venusaur (not on the field) HP 0→286/286." in feedback[11] and "(revived)" not in feedback[11]
