"""Item 174 (Dec 16, 2026; the Qwen 4 game's coach note at T20828): a press into a boulder said "Strength is not in use
here", then the same act used STRENGTH from the Pokémon list, and that note stood at the end of the result as if it were
the state when the act ended. With Strength in use at the act's end the note says it was not in use then and is now.

The fixture is the Qwen 4 game (``runs/20261216-003044_Qwen4-35B-A3B-UD-Q4_K_M_resume_full``) at ``event_020804_stall``
played on through T20827 with its logged actions (``tests/fixtures/item174/``)."""
import gzip
import shutil
from pathlib import Path

import pytest

from harness.core.interfaces import WalkAround
from harness.gen3.actions import STRENGTH_NOW_ON, STRENGTH_OFF

FIX = Path(__file__).parent / "fixtures" / "item174"


def test_the_words_replaced_are_the_ones_the_map_writes():
    from harness.gen3 import tilemap
    src = Path(tilemap.__file__).read_text(encoding="utf-8")
    assert STRENGTH_OFF in src.replace('"\n            f"', "").replace("\"\n                     else \"", "")
    assert "in use now" in STRENGTH_NOW_ON


@pytest.mark.rom
def test_strength_used_later_in_the_act_rewrites_the_blocked_note(rom_path, tmp_path):
    from harness.core.reply import _parse_item
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    state = tmp_path / "s.state"
    shutil.copy(FIX / "qwen4_t20828.state", state)
    Path(f"{state}.adapter.json").write_bytes(gzip.decompress((FIX / "qwen4_t20828.state.adapter.json.gz").read_bytes()))
    a = Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)
    a.resume(state, keep_memory=True)
    a.observe()
    actions = [{"button": "UP", "count": 1}, {"button": "START", "count": 1}, {"choose": "POKéMON"},
               {"choose": "BLASTOISE"}, {"choose": "STRENGTH"}]
    items = [y for i, x in enumerate(actions)
             for y in _parse_item(x, i, pathfinder=True, menu_choice=True, explore=True, naming=True)]
    r = a.act(items, auto_advance_text=True, walk_around=WalkAround())
    assert r.blocked_note == ("A boulder is in the way at (7,18): Strength was not in use then, so that press did not "
                              "move it; it is in use now, so a press toward it pushes it.")
    assert "could not move from (7,19) into (7,18)" in r.feedback
