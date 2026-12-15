"""WP7.93 (fix pack 6, Terra's audit 25 and the Qwen 4 coach notes, items 162 to 167, Dec 15, 2026): an area notice
after a go_to trip counted the turns before it, an escalation quoted a repeat made in another place without saying where,
the learn-move question inside the evolution scene ran to the settle cap and then read as "a battle started", a wild
Pokémon that fled before the chosen move read as the battle ending and a ball's escape came after the flight, the "Other
places" line counted twice, and a failed go_to named its stairs without where they lead. Each was reproduced on the
logs first (Terra ``runs/20261214-200616_gpt-6.1-terra_resume_full``, Qwen 4
``runs/20261214-225418_Qwen4-35B-A3B-UD-Q4_K_M_resume_full``); the fixtures in ``tests/fixtures/wp793/`` are built by
``tools/build_wp793_fixtures.py``."""
from __future__ import annotations

import gzip
import re
import shutil
from pathlib import Path

import pytest

from harness.core.config import StuckConfig
from harness.core.interfaces import Button, Press, WalkAround
from harness.core.prompt import escalation_facts, mirror_text
from harness.core.stuck import AREA, Escalation, StuckDetector, find_repeats
from harness.gen3.explore import MAX_OTHER_NAMES, Explorer, MapMemory

FIX = Path(__file__).parent / "fixtures" / "wp793"

_XY = r"\(\d+,\d+\)"
_WP793 = (
    # 165: a wild Pokémon that fled before the chosen move came up
    (re.compile(r"chose ([^,:]+), but the wild [^,;:!?]+? fled before it was used: the battle ended"),
     r"chose \1: the battle ended: the wild Pokémon fled"),
    # 165: a ball that did not hold, then the flight, in that order; the ball's sentence came after the bag's
    (re.compile(r"the wild ([^,;:!?]+?) broke free, then fled: the battle ended([^.]*\.)((?: Bag lost [^.]*\.)?)"),
     lambda m: f"the battle ended: the wild Pokémon fled{m.group(2)}{m.group(3)} The wild {m.group(1)} broke free."),
    # 165: the species that fled
    (re.compile(r"the battle ended: the wild (?!Pokémon fled)[^,;:!?]+? fled"), "the battle ended: the wild Pokémon fled"),
    # 167: where the stairs of a failed go_to lead
    (re.compile(r"the known way there is this place's (.+?), leading to .+?, on ground that no way you have used"),
     r"the known way there goes by the \1 of this place, on ground that no way you have used"),
)


def wp793_old_words(feedback: str) -> str:
    """A feedback line in the words it had before WP7.93, for the tests that replay logs made before it: "the wild
    Pokémon fled" without the species, before the move or after the ball; the ball's "The wild X broke free." after the
    bag's sentence; a failed go_to's stairs without where they lead. Not undone: the evolution scene's yes/no (it ran to
    the settle cap and a press of A there read "a battle started (...)"; now "the battle screen came back" where the
    mode turns to a battle under way)."""
    for pattern, old in _WP793:
        feedback = pattern.sub(old, feedback)
    return feedback


def test_old_words_map_the_new_sentences_back():
    assert wp793_old_words("Chose FIGHT: the move list opened, then chose SLEEP POWDER, but the wild Entei fled before "
                           "it was used: the battle ended.") == (
        "Chose FIGHT: the move list opened, then chose SLEEP POWDER: the battle ended: the wild Pokémon fled.")
    assert wp793_old_words("Chose USE: the wild Entei broke free, then fled: the battle ended. Bag lost Ultra Ball x1.") \
        == "Chose USE: the battle ended: the wild Pokémon fled. Bag lost Ultra Ball x1. The wild Entei broke free."
    assert wp793_old_words("Chose RUN: the battle ended: the wild Mr. Mime fled.") == (
        "Chose RUN: the battle ended: the wild Pokémon fled.")
    assert wp793_old_words(
        "No way to Pokémon Mansion - B1F is known from here: the known way there is this place's stairs (9,3), press "
        "RIGHT, leading to Pokémon Mansion - 3F (east part), on ground that no way you have used reaches from here.") == (
        "No way to Pokémon Mansion - B1F is known from here: the known way there goes by the stairs (9,3), press RIGHT "
        "of this place, on ground that no way you have used reaches from here.")


# ---- 162: the area window starts again after a trip ----------------------------------------------------------------

def _turns(det, start, n, quiet=False, novel=()):
    out = []
    for t in range(start, start + n):
        kw = {"quiet": True} if quiet else {}
        out.append(det.observe(t, f"fp{t}", set(), actions=["A"], novelty={f"n{t}"} if t in novel else set(),
                               place="P", result="Done.", **kw))
    return out


def test_a_notice_after_a_trip_needs_a_whole_window_of_its_own():
    """Terra T34033: the window was 33974, 33987 to 33991 and 34028 to 34033, across a 41-turn trip; the notice said "For
    the last 12 turns". Now the counting turns after a trip start the window again."""
    det = StuckDetector(StuckConfig())
    det.observe(0, "fp0", set(), novelty={"first"})                  # the first token: the window is armed
    before = _turns(det, 1, 6)                                       # six counting turns, nothing new
    trip = _turns(det, 7, 40, quiet=True)                            # a go_to trip: quiet turns
    after = _turns(det, 47, 13)
    assert not any(AREA in s.events for s in before + trip)
    assert not any(AREA in s.events for s in after[:11])             # 11 turns after the trip: not yet a window
    assert AREA in after[11].events and "For the last 12 turns" in after[11].nudge
    # without the trip the six turns before it count: the notice comes on the sixth counting turn after it
    det = StuckDetector(StuckConfig())
    det.observe(0, "fp0", set(), novelty={"first"})
    plain = _turns(det, 1, 6) + _turns(det, 47, 13)
    assert [i for i, s in enumerate(plain) if AREA in s.events] == [11]
    # a battle (no novelty set) in between is no trip: the window goes on over it
    det = StuckDetector(StuckConfig())
    det.observe(0, "fp0", set(), novelty={"first"})
    _turns(det, 1, 6)
    for t in range(7, 47):
        det.observe(t, f"fp{t}", set(), novelty=None)
    assert [i for i, s in enumerate(_turns(det, 47, 13)) if AREA in s.events] == [5]


def test_the_calm_count_waits_while_the_window_refills():
    det = StuckDetector(StuckConfig(area_turns=3, area_min_new=1))
    det.observe(0, "fp0", set(), novelty={"first"})
    _turns(det, 1, 3, novel={1, 2, 3})                              # three new things: calm
    calm = det._calm
    _turns(det, 4, 2, quiet=True)
    _turns(det, 6, 1)                                                # the window starts again: one entry
    assert det._calm == calm                                         # not reset by the short window


# ---- 163: a repeat made in another place says where ----------------------------------------------------------------

SUMMIT, VERMILION = "Mt. Ember - Summit", "Vermilion City"
WALK = "walk to (9,12), A"
SAID = ("Walked 2 steps to (9,13), next to (9,12), facing up, then a dialog opened. The text was advanced for you "
        "(1 box), and now a question is waiting")


def _stretch(here_repeat=False):
    """Stretch entries ``(digest, place, actions, from, result, novel, sent)``: the walk sent twice on the summit, then
    turns in Vermilion City (and, with ``here_repeat``, START sent twice there)."""
    e = [("s1", SUMMIT, "UP", "s0", "Moved.", False, 1),
         ("s2", SUMMIT, WALK, "s1", SAID, False, 2),
         ("s1", SUMMIT, "LEFT", "s2", "Moved.", False, 3),
         ("s2", SUMMIT, WALK, "s1", SAID, False, 4),
         ("v1", VERMILION, "go to Vermilion City", "s2", "Walked.", False, 5)]
    if here_repeat:
        e += [("v2", VERMILION, "START", "v1", "Pressed START.", False, 6),
              ("v1", VERMILION, "B", "v2", "Pressed B.", False, 7),
              ("v2", VERMILION, "START", "v1", "Pressed START.", False, 8)]
    return e


def _esc(entries):
    return Escalation(number=1, notices=3, span=25, turns=30, same_turns=4, situations=2, places=(SUMMIT, VERMILION),
                      place_changes=1, actions=(), repeats=find_repeats(entries, here=entries[-1][1]),
                      place=entries[-1][1])


def test_a_repeat_from_another_place_names_it():
    """Terra T34178 in Vermilion City: 'You sent "walk to (9,12), A" from the same spot twice in the last 30 turns',
    sent on Mt. Ember's summit (T34156, T34164)."""
    e = _esc(_stretch())
    [r] = e.repeats
    assert (r.actions, r.place, r.turns) == (WALK, SUMMIT, (2, 4))
    assert mirror_text(e) == (f'You sent "{WALK}" from the same spot in {SUMMIT} twice in the last 30 turns. Each time '
                              f'the result was: "{SAID}". Those turns met nothing new.')
    assert f"in {SUMMIT}" not in escalation_facts(e, False)           # place labels only under ram_facts
    assert r.to_dict()["place"] == SUMMIT and e.to_dict()["place"] == VERMILION


def test_a_repeat_from_the_place_the_player_is_in_comes_first():
    e = _esc(_stretch(here_repeat=True))
    first, second = e.repeats
    assert (first.actions, first.place, second.place) == ("START", VERMILION, SUMMIT)
    text = mirror_text(e)
    assert text.startswith('You sent "START" from the same spot twice in the last 30 turns.')
    assert f'You sent "{WALK}" from the same spot in {SUMMIT} twice.' in text


def test_the_detector_gives_each_repeat_its_place():
    det = StuckDetector(StuckConfig(escalation_notices=2, escalation_turns=12, level1_window=4, level1_count=2,
                                    area_turns=50))
    out = []
    for i in range(12):           # on the summit: UP and DOWN between two tiles, then off to Vermilion City
        place = SUMMIT if i < 10 else VERMILION
        fp = "far" if i >= 10 else ("a" if i % 2 == 0 else "b")
        out.append(det.observe(i, fp, set(), actions=None if i == 0 else [Press(Button.UP if i % 2 else Button.DOWN)],
                               place=place, result="Moved."))
    escs = [s.escalation for s in out if s.escalation is not None]
    assert escs and all(r.place == SUMMIT for r in escs[-1].repeats if r.actions in ("UP", "DOWN"))


# ---- 166: the "Other places" line counts once ----------------------------------------------------------------------

def test_the_places_not_named_are_not_a_second_count():
    """Terra T35040: "and 444 more: <20 names>, and 424 more"."""
    ex = Explorer()
    for i in range(MAX_OTHER_NAMES + 9):
        m = MapMemory(f"1.{i}", f"Place {i}", 10, 10, seen={(0, 0)}, visit=i)
        ex.maps[m.key] = m
    line = ex.text("1.0", 0, 0).splitlines()[-1]
    rest = MAX_OTHER_NAMES + 8 - 5
    assert f"; and {rest} more: Place 23, " in line
    assert line.endswith(f"Place 4; the other {rest - MAX_OTHER_NAMES} are not named here.")
    assert ", and 3 more" not in line


# ---- through act, on the runs' saves --------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def adapter(rom_path):
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    return Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)


def _resume(adapter, tmp_path, name):
    from harness.gen3.adapter import Gen3Adapter
    adapter = Gen3Adapter(adapter.bridge, map_style="rays", menu_choice=True)
    state = tmp_path / f"{name}.state"
    shutil.copy(FIX / f"{name}.state", state)
    Path(f"{state}.adapter.json").write_bytes(gzip.decompress((FIX / f"{name}.state.adapter.json.gz").read_bytes()))
    adapter.resume(state, keep_memory=True)
    return adapter, adapter.observe()


def _act(adapter, *actions):
    from harness.core.reply import _parse_item
    items = [y for i, x in enumerate(actions)
             for y in _parse_item(x, i, pathfinder=True, menu_choice=True, explore=True, naming=True, turn_action=True)]
    return adapter.act(items, auto_advance_text=True, walk_around=WalkAround()), adapter.observe()


def _to_the_question(adapter, tmp_path):
    a, o = _resume(adapter, tmp_path, "evo_35193")
    assert o.facts["mode_detail"] == "battle_action_menu"
    r, o = _act(a, {"choose": "FIGHT"}, {"choose": "ICE BEAM"})
    return a, r, o


@pytest.mark.rom
def test_rom_164_the_evolution_scenes_learn_move_question_is_read(adapter, tmp_path):
    """Terra T35194 to T35197: the question "Delete a move to make room for SAND TOMB?" read as the scene running (the
    settle hit its cap), a choose of YES was refused ("text is on the screen"), A read "a battle started (wild Golbat
    Lv 55)" and the move chosen to forget "the battle ended: you won, then an evolution started"."""
    a, r, o = _to_the_question(adapter, tmp_path)
    assert "along the way the battle ended: you won, then an evolution started, and now a question is waiting" in r.feedback
    assert not r.details["cap_hits"]
    assert (o.facts["mode"], o.facts["mode_detail"], o.facts["idle"]) == ("other", "yes_no", True)
    assert o.facts["mode_text"] == "Delete a move to make\nroom for SAND TOMB?\n> YES\n  NO"
    r, o = _act(a, {"choose": "YES"})
    assert r.feedback == "Answered YES." and r.stop_event != "choice_failed"
    assert (o.facts["mode"], o.facts["mode_detail"]) == ("other", "forget_move")     # not a battle's
    assert "battle" not in r.feedback
    r, o = _act(a, {"choose": "GROWL"})
    assert "battle" not in r.feedback and "evolution started" not in r.feedback
    assert r.feedback.endswith("and you can move again. Dugtrio learned Sand Tomb, forgetting Growl.")
    assert o.facts["mode"] == "overworld"


@pytest.mark.rom
def test_rom_164_a_and_b_on_the_question_and_stop_learning(adapter, tmp_path):
    a, _, _ = _to_the_question(adapter, tmp_path)
    r, o = _act(a, {"button": "A"})
    assert r.feedback == "Pressed A: answered YES." and o.facts["mode_detail"] == "forget_move"
    r, o = _act(a, {"button": "B"})                                  # B on the move list: "Stop learning X?"
    assert r.feedback == "Pressed B: a yes/no question appeared."
    assert o.facts["mode_text"] == "Stop learning\nSAND TOMB?\n> YES\n  NO"
    r, o = _act(a, {"button": "DOWN"})
    assert r.feedback == "Pressed DOWN: cursor is now on NO." and o.facts["mode_text"].endswith("  YES\n> NO")
    r, o = _act(a, {"choose": "YES"})
    assert r.feedback == "Answered YES. The text was advanced for you (1 box), and you can move again."
    assert r.seen_text == ("DUGTRIO did not learn\nSAND TOMB.",)


@pytest.mark.rom
def test_rom_165_the_wild_pokemon_fled_before_the_move(adapter, tmp_path):
    """Terra T35050: "Chose FIGHT: the move list opened, then chose SLEEP POWDER: the battle ended: the wild Pokémon
    fled." The only text was "Wild ENTEI fled!": Sleep Powder was never used."""
    a, o = _resume(adapter, tmp_path, "entei_35049")
    assert o.facts["mode_detail"] == "battle_action_menu"
    r, _ = _act(a, {"choose": "FIGHT"}, {"choose": "SLEEP POWDER"})
    assert r.feedback == ("Chose FIGHT: the move list opened, then chose SLEEP POWDER, but the wild Entei fled before it "
                          "was used: the battle ended.")
    assert r.seen_text == ("Wild ENTEI fled!",)


@pytest.mark.rom
def test_rom_165_a_ball_broke_free_then_the_wild_pokemon_fled(adapter, tmp_path):
    """Terra T34775: "Chose USE: the battle ended: the wild Pokémon fled. Bag lost Ultra Ball x1. The wild Entei broke
    free." """
    a, o = _resume(adapter, tmp_path, "entei_34774")
    assert o.facts["mode_detail"] == "bag_submenu"
    r, _ = _act(a, {"choose": "USE"})
    assert r.feedback == "Chose USE: the wild Entei broke free, then fled: the battle ended. Bag lost Ultra Ball x1."
    assert wp793_old_words(r.feedback) == ("Chose USE: the battle ended: the wild Pokémon fled. Bag lost Ultra Ball x1. "
                                           "The wild Entei broke free.")


@pytest.mark.rom
def test_rom_167_a_failed_go_to_says_where_its_stairs_lead(adapter, tmp_path):
    """Qwen 4 T16999, Pokémon Mansion 2F: "the known way there goes by the stairs (9,3), press RIGHT of this place, on
    ground that no way you have used reaches from here." The exit line says those stairs lead to 3F's east part."""
    a, o = _resume(adapter, tmp_path, "mansion_16998")
    assert o.location.startswith("Pokémon Mansion - 2F")
    assert "- stairs (9,3), press RIGHT, in the north-west part: leads to Pokémon Mansion - 3F (east part)" in o.explored_text
    r, _ = _act(a, {"go_to": "Pokémon Mansion - B1F"})
    assert r.feedback == ("No way to Pokémon Mansion - B1F is known from here: the known way there is this place's stairs "
                          "(9,3), press RIGHT, leading to Pokémon Mansion - 3F (east part), on ground that no way you have "
                          "used reaches from here.")
