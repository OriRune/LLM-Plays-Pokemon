"""Item 176 (Dec 16, 2026; the Qwen 4 game's coach note at T22042): at T22038 a walk_to ended below the stairs (34,9) of
Victory Road 2F and UP only turned the player, starting a wild battle; the stairs then read "tried, did not lead
anywhere" until the model used them at T22045 and reached 3F. A press counts as a try of an exit only when the reading
after it has the player free.

The fixture is that game (``runs/20261216-003044_Qwen4-35B-A3B-UD-Q4_K_M_resume_full``) at ``event_022032_stall``
played on through T22037 with its logged actions (``tests/fixtures/item176/``)."""
import gzip
import shutil
from pathlib import Path

import pytest

from harness.core.interfaces import WalkAround

FIX = Path(__file__).parent / "fixtures" / "item176"


@pytest.mark.rom
def test_a_turn_that_starts_a_battle_does_not_mark_the_stairs_tried(rom_path, tmp_path):
    from harness.core.reply import _parse_item
    from harness.emu.bridge import MgbaBridge
    from harness.gen3.adapter import Gen3Adapter
    state = tmp_path / "s.state"
    shutil.copy(FIX / "qwen4_t22038.state", state)
    Path(f"{state}.adapter.json").write_bytes(gzip.decompress((FIX / "qwen4_t22038.state.adapter.json.gz").read_bytes()))
    a = Gen3Adapter(MgbaBridge(rom_path), map_style="rays", menu_choice=True)
    a.resume(state, keep_memory=True)
    a.observe()

    def act(*actions):
        items = [y for i, x in enumerate(actions)
                 for y in _parse_item(x, i, pathfinder=True, menu_choice=True, explore=True, naming=True)]
        return a.act(items, auto_advance_text=True, walk_around=WalkAround()), a.observe()

    r, _ = act({"walk_to": [34, 10]}, {"button": "UP", "count": 1})
    assert "then turned up, then a battle started" in r.feedback
    _, o = act({"choose": "FIGHT"}, {"choose": "WATER PULSE"})
    line = next(x for x in o.explored_reach_text.split("\n") if "(34,9)" in x)
    assert "tried" not in line and "not used yet" in line
