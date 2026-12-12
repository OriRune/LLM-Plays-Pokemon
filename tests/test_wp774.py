"""Fix pack of the Dec 10 to 12, 2026 audits (WP7.74), item A1: a lesson about TMs is not a restatement.

The facts are those of Terra's game (``runs/20261210-222413_gpt-6.1-terra_resume_full``) at turns 12865 and
12946, where the TM compatibility notes below were refused as "it repeats what you are shown every turn"."""
import json
from pathlib import Path

from harness.core.memory import KnowledgeBase
from harness.core.reply import MemoryWrite

FIX = Path(__file__).parent / "fixtures" / "wp774"
FACTS = json.loads((FIX / "terra_facts.json").read_text())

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
