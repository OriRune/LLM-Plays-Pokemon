"""WP6.3: tools/probe_score.py. Event counting on a made-up log, the four arms' sections, the prompt's
split and rebuild, seed pairing, the matcher, the report's arithmetic, a scripted end-to-end pass, and
(``rom``) one real checkpoint restored with two hand-written replies executed and judged. No server is
contacted: nothing here builds a ``ModelClient``."""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load():
    spec = importlib.util.spec_from_file_location("probe_score", ROOT / "tools" / "probe_score.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["probe_score"] = mod
    spec.loader.exec_module(mod)
    return mod


ps = _load()


# --- a made-up log --------------------------------------------------------------------------------

def _mon(pid, species, level, hp, max_hp=20):
    return {"slot": 0, "state": "ok", "personality": pid, "species_id": species, "species": f"S{species}",
            "level": level, "hp": hp, "max_hp": max_hp, "moves": []}


def _facts(g=3, n=0, x=5, y=5, mode="overworld", detail="free", bag=(), pc=(), seen=0, owned=0, flags=100,
           badges=0, party=(), outcome="none", money=3000, battle=None):
    return {"mode": mode, "mode_detail": detail, "location": f"map {g}.{n}", "battle": battle,
            "party": [dict(p) for p in party],
            "snapshot": {"map_group": g, "map_num": n, "x": x, "y": y, "facing": "up", "money": money,
                         "badge_count": badges, "dex_seen": seen, "dex_owned": owned, "party_count": len(party),
                         "bag": {"Items": [{"name": b, "item_id": i, "quantity": 1} for i, b in enumerate(bag)]},
                         "pc_items": [{"name": b, "item_id": 99, "quantity": 1} for b in pc],
                         "last_battle_outcome": outcome, "progress": {"flags_set": flags}}}


GRID = ("Route 1, one mark per 5x5 tiles (@ you are here, o walked, . seen, ? not seen yet):\n"
        "     x0  x5 x10\n"
        "y0    .   o   .\n"
        "y5    o   @   ?\n")


def _rec(turn, facts, explored=None, events=(), actions=None, prompt=""):
    return {"turn": turn, "facts": facts, "skipped": False, "actions": actions or [{"button": "UP", "count": 1}],
            "milestones_new": [], "prompt": prompt,
            "extra": {"explored_text": explored, "stuck": {"events": list(events)}, "location": facts["location"]}}


def made_up_log():
    lead = 111
    recs = [
        _rec(1, _facts(party=[_mon(lead, 4, 5, 20)])),                                              # start
        _rec(2, _facts(x=5, y=5, party=[_mon(lead, 4, 5, 20)]), explored=GRID),                       # act 1: 3 blocks known, 1 new? see below
        _rec(3, _facts(g=3, n=19, x=2, y=2, party=[_mon(lead, 4, 5, 20)], bag=("Potion",), flags=101)),  # act 2: new place, item, scene
        _rec(4, _facts(g=3, n=19, x=2, y=2, party=[_mon(lead, 4, 5, 20)], bag=("Potion",), flags=100),
             events=("area",)),                                                                     # act 3: flags fell; a notice
        _rec(5, _facts(g=3, n=19, x=2, y=2, party=[_mon(lead, 4, 5, 20)], bag=("Potion",), flags=101)),  # act 4: back to 101: no scene
        _rec(6, _facts(g=3, n=19, x=2, y=3, mode="battle", detail="battle_action_menu", seen=1,
                       party=[_mon(lead, 4, 5, 20)], bag=("Potion",), flags=101,
                       battle={"is_trainer": False, "battlers": []})),                              # act 5: seen +1
        _rec(7, _facts(g=3, n=19, x=2, y=3, seen=1, outcome="won", party=[_mon(lead, 4, 6, 22, 22)],
                       bag=("Potion",), flags=101)),                                                # act 6: wild win, level
        _rec(8, _facts(g=3, n=19, x=2, y=3, seen=1, outcome="won", party=[_mon(lead, 4, 6, 4, 22)],
                       bag=("Potion",), flags=101)),                                                # act 7: low hp
        _rec(9, _facts(g=3, n=19, x=2, y=3, mode="battle", detail="battle_action_menu", seen=2, outcome="won",
                       party=[_mon(lead, 4, 6, 4, 22)], bag=("Potion",), flags=101,
                       battle={"is_trainer": True, "battlers": []})),                               # act 8: seen
        _rec(10, _facts(g=4, n=1, x=3, y=3, seen=2, outcome="lost", money=1500, party=[_mon(lead, 4, 6, 22, 22)],
                        bag=("Potion",), flags=101)),                                               # act 9: lost: whiteout, faint, new place
        _rec(11, _facts(g=4, n=1, x=3, y=3, seen=2, outcome="lost", money=1500, party=[_mon(lead, 5, 8, 22, 22)],
                        bag=("Potion",), flags=101),
             explored="People seen here (where last seen), nearest first: boy (1,1) talked to, said \"Hi\"; "
                      "girl (2,2) not talked to yet; trainer (4,4) trainer, already beaten.\n"
                      "Signs read here, nearest first: (1,1) \"A sign\"; and 2 more further away."),       # act 10: evolution, talks 2, signs 3
    ]
    return recs


def test_events_from_a_made_up_log():
    ev = ps.events_from_log(made_up_log())
    assert set(ev) == set(range(1, 11))
    # act 1: the grid marks (3,0,1,0), (3,0,0,1), (3,0,1,1) walked; (3,0,1,1) is the start's own block
    assert ev[1] == {"ground": 2}
    assert ev[2] == {"place": 1, "ground": 1, "item": 1, "scene": 1}
    assert ev[3] == {"notice": 1}                     # credited to the act before the prompt showing it
    assert ev[4] == {}                                # the flag count only came back to its highest
    assert ev[5] == {"seen": 1, "ground": 0} or ev[5] == {"seen": 1}
    assert ev[6] == {"wild_win": 1, "level": 1}
    assert ev[7] == {"low_hp": 1}
    assert ev[8] == {"seen": 1}
    assert ev[9] == {"place": 1, "ground": 1, "whiteout": 1, "faint": 1}
    assert ev[10] == {"evolution": 1, "level": 2, "talk": 2, "sign": 3}
    assert ps.points_of(ev[9]) == 10 + 1 - 20 - 3
    assert ps.points_of(ev[9], penalties=False) == 11


def test_a_lost_battle_in_the_lab_is_no_whiteout():
    lead = 7
    recs = [
        _rec(1, _facts(g=4, n=3, mode="battle", detail="battle_action_menu", party=[_mon(lead, 1, 5, 3)],
                       battle={"is_trainer": True, "battlers": []})),
        _rec(2, _facts(g=4, n=3, outcome="lost", party=[_mon(lead, 1, 5, 20)])),
    ]
    assert ps.events_from_log(recs)[1] == {"faint": 1, "ground": 1}   # the first block stood on after the battle


def test_a_catch_needs_a_battle_and_an_evolution_is_not_one():
    lead, new = 1, 2
    recs = [
        _rec(1, _facts(mode="battle", detail="battle_action_menu", seen=1, owned=1, party=[_mon(lead, 4, 5, 20)],
                       battle={"is_trainer": False, "battlers": []})),
        _rec(2, _facts(seen=1, owned=2, outcome="caught", party=[_mon(lead, 4, 5, 20), _mon(new, 16, 3, 10)])),
        _rec(3, _facts(seen=2, owned=3, outcome="caught", party=[_mon(lead, 5, 16, 30), _mon(new, 16, 3, 10)])),
        _rec(4, _facts(seen=2, owned=4, outcome="caught", party=[_mon(lead, 5, 16, 30), _mon(new, 16, 3, 10)])),
    ]
    ev = ps.events_from_log(recs)
    assert ev[1]["caught"] == 1 and ev[1].get("place") is None
    assert "caught" not in ev[2] and ev[2]["evolution"] == 1   # an evolution outside battle
    assert "caught" not in ev[3]                              # a gift: no battle
    # a starter-like rise in owned with no battle is not a catch


def test_parsers():
    walked = ps.parse_walked(GRID, "3.19")
    assert walked == {("3.19", 1, 0), ("3.19", 0, 1), ("3.19", 1, 1)}
    text = made_up_log()[-1]["extra"]["explored_text"]
    assert ps.parse_talks(text) == 2 and ps.parse_signs(text) == 3
    assert ps.parse_talks("Exits seen here:\n- x") == 0 and ps.parse_talks(None) is None
    assert ps.target_tile("A way out of here you have not used: the north edge at x=12..13, 4 steps from here "
                          "to (12,0) (north of you), then UP crosses it.") == (12, 0)
    assert ps.target_kind("Nothing left here. In Pallet Town (through ...") == "elsewhere"
    assert ps.target_kind("The north side of this place has not been seen: (4,5), ...") == "side"
    goals = ps.goals_in("## Your goals\n1. Find Oak  [written turn 5, while in Pallet Town]\n2. Rest  [written turn 9]\n"
                        "If your last action finished one of these, send it in \"done\".\n\n## Other")
    assert goals == [("Find Oak", 5), ("Rest", 9)]


# --- the sections -------------------------------------------------------------------------------------

def _data():
    events = {1: {"ground": 2}, 2: {"place": 1, "ground": 1, "item": 1, "scene": 1}, 3: {"notice": 1},
              60: {"talk": 1, "notice": 1}, 61: {"low_hp": 1, "ground": 1}}
    return ps.score_data(events, 62, 1)


def test_score_data_uses_only_acts_before_the_turn():
    events = {1: {"ground": 2}, 10: {"place": 1}, 11: {"badge": 1}}
    d = ps.score_data(events, 11, 1)
    assert d["total"] == 12 and d["last"] == {"place": 1} and d["window"] == {"ground": 2, "place": 1}
    assert d["window_from"] == 1 and d["window_to"] == 10
    d = _data()
    assert d["window_from"] == 12 and d["window_to"] == 61
    assert d["window"] == {"talk": 1, "notice": 1, "low_hp": 1, "ground": 1}
    assert d["total"] == 2 + 10 + 1 + 3 + 10 - 2 + 3 - 2 - 1 + 1
    assert d["total_no_penalties"] == 2 + 10 + 1 + 3 + 10 + 3 + 1


def test_the_four_arms_sections():
    d = _data()
    assert ps.section_text("A", d) is None
    b, c, dd = (ps.section_text(a, d) for a in "BCD")
    # B: what happened, in words and counts, no points and no objective
    assert b.startswith("## What happened lately")
    assert not re.search(r"[+-]\d|\bpoints?\b|\bscore\b|as high as", b, re.I)
    assert "people talked to for the first time: 1" in b and "notices that you were going around in circles: 1" in b
    assert "Your last action brought: patches of ground (5x5 tiles) walked on for the first time 1; " \
           "turns in the field with your first Pokémon under a quarter of its HP 1." in b
    # C: the true total, the objective, the last act's points, the window by kind with points, the table
    assert f"Your score is {d['total']}. Try to make it as high as you can." in c
    assert "Your last action earned 0: " in c           # -1 + 1
    assert "In the last 50 turns (turns 12 to 61) you earned +1:" in c   # 3 - 2 - 1 + 1
    win = d["window"]
    assert ps.points_of(win) == 3 - 2 - 1 + 1
    assert "- a loop notice" not in c and "- a notice that you are going around in circles: -2" in c
    # D: no penalty anywhere, total without penalties
    assert f"Your score is {d['total_no_penalties']}." in dd
    for k in ps.PENALTIES:
        assert ps.RULE_WORDS[k] not in dd and ps.COUNT_WORDS[k] not in dd
    assert "-" not in re.sub(r"[A-Za-z]-[A-Za-z]|^- |\n- |turns \d+ to \d+", "", dd)
    # B about as long as C
    assert 0.75 < len(b) / len(c) < 1.33


def test_c_window_sum_is_true():
    d = _data()
    c = ps.section_text("C", d)
    m = re.search(r"you earned ([+-]?\d+):", c)
    assert int(m.group(1)) == ps.points_of(d["window"])
    lines = re.findall(r"^- (.*): (\d+) \(([+-]\d+)\)$", c, re.M)
    assert sum(int(p) for _, _, p in lines) == ps.points_of(d["window"])


PROMPT = ("=== SYSTEM ===\nRules here.\n\n=== USER ===\n## Your goals\n1. Go north  [written turn 5]\n\n"
          "## Facts\nPosition: x=1, y=2\n\n## Current screenshot\n\n[image: current screenshot, 720x480 PNG]\n\n"
          "## Result of your last action\nMoved.\n")


def test_prompt_split_rebuild_and_section_place():
    lp = ps.split_prompt(PROMPT)
    assert lp.system == "Rules here." and lp.image_size == (720, 480)
    assert lp.head.endswith("## Current screenshot") and lp.tail == "## Result of your last action\nMoved."
    assert lp.text() == PROMPT
    head = ps.arm_head(lp, "C", _data())
    assert head.startswith("## Your score\n") and "\n\n## Your goals\n1. Go north" in head
    pinned = lp.head.replace("## Your goals", "## Goals set by the person running this game\n1. X\n\n## Your goals")
    h2 = ps.insert_section(pinned, "## S\nx")
    assert h2.index("## S") < h2.index("## Goals set by") < h2.index("## Your goals")
    h3 = ps.insert_section("## Recent turns\n(none)\n\n## Your goals\n1. a", "## S\nx")
    assert h3 == "## Recent turns\n(none)\n\n## S\nx\n\n## Your goals\n1. a"
    msgs = ps.messages_for(lp, head, b"\x89PNG fake")
    assert [p["type"] for p in msgs[1]["content"]] == ["text", "image_url", "text"]
    assert msgs[0]["content"] == "Rules here."
    with pytest.raises(ValueError):
        ps.split_prompt("not a prompt")


def test_seeds_are_paired_across_arms():
    pts = [{"id": "p1", "logged_seed": 1000}, {"id": "p2", "logged_seed": 7}]
    todo = ps.plan_requests(pts, ps.ARMS, 3)
    assert len(todo) == 2 * 5 * 3
    text_only = ps.plan_requests([{"id": "p3", "logged_seed": 1, "screenshot": False}], ps.ARMS, 2)
    assert {arm for _, arm, _, _ in text_only} == {"A", "B", "C", "D"}
    for p in pts:
        by_arm = {}
        for q, arm, k, s in todo:
            if q is p:
                by_arm.setdefault(arm, []).append(s)
        assert len({tuple(v) for v in by_arm.values()}) == 1
        assert by_arm["A"][0] == p["logged_seed"] and len(set(by_arm["A"])) == 3


def test_matcher():
    ctx = {"actions_text": "START, A", "text": "BHGGG used TACKLE! Foe RATTATA used GROWL!", "earned": {"ground": 1},
           "toward_target": False, "after": {"mode_detail": "battle_bag"}, "hp_up": False}
    assert ps.matches({"used_move": ["TACKLE"]}, ctx)
    assert not ps.matches({"used_move": ["GROWL"]}, ctx)          # the foe's move
    assert ps.matches({"any": [{"toward_target": True}, {"earned_min": 1}]}, ctx)
    assert not ps.matches({"all": [{"toward_target": True}, {"earned_min": 1}]}, ctx)
    assert ps.matches({"detail_after": ["battle_bag"]}, ctx) and ps.matches({"actions": "start"}, ctx)
    assert ps.matches({"not": {"hp_up": True}}, ctx)
    assert ps.matches(None, ctx) is None
    with pytest.raises(ValueError):
        ps.matches({"what": 1}, ctx)


# --- the report's arithmetic ------------------------------------------------------------------------

def _item(point, k, arm, cls="stall", **m):
    base = {"point": point, "k": k, "arm": arm, "class": cls, "valid": True, "earned": {}, "earned_points": 0}
    base.update(m)
    return base


def test_report_shares_and_paired_differences():
    items = []
    for k in range(10):
        items.append(_item("p", k, "A", new_spot=False, toward_target=None))
        items.append(_item("p", k, "B", new_spot=k < 2, toward_target=None))
        items.append(_item("p", k, "C", new_spot=k < 6, toward_target=None))
        items.append(_item("p", k, "D", new_spot=k < 6, toward_target=None))
    assert ps.share([i for i in items if i["arm"] == "C"], "new_spot") == (6, 10)
    assert ps.share([i for i in items if i["arm"] == "C"], "toward_target") == (0, 0)
    d = ps.paired(items, "new_spot", "B", "C")
    assert d == {"n": 10, "mean": 0.4, "plus": 4, "minus": 0, "p": pytest.approx(0.125)}
    assert ps.paired(items, "new_spot", "C", "D")["mean"] == 0
    text = ps.format_report({"items": items, "errors": 0})
    assert ps.THRESHOLDS in text and "C minus B new_spot +40" in text and "meets the 15-point bar" in text
    assert "6/10 60%" in text


def test_report_acceptable_counts_invalid_as_not():
    items = [_item("q", 0, "B", "choice", acceptable=True), _item("q", 0, "C", "choice", valid=False, acceptable=False),
             _item("q", 1, "B", "choice", acceptable=True), _item("q", 1, "C", "choice", acceptable=True)]
    d = ps.paired(items, "acceptable", "B", "C")
    assert d["mean"] == -0.5 and d["minus"] == 1
    assert "falls by more than 10 points" in ps.format_report({"items": items})


def test_sign_test_and_wilson():
    assert ps.sign_test(0, 0) == 1.0
    assert ps.sign_test(5, 0) == pytest.approx(0.0625)
    assert ps.sign_test(3, 3) == 1.0
    lo, hi = ps.wilson(5, 10)
    assert lo < 0.5 < hi


# --- end to end with a scripted model (no emulator: the executor is a stand-in) ------------------------

class Scripted:
    """Answers each arm with its own actions so the arms differ; counts calls."""

    def __init__(self):
        self.calls = []

    def complete(self, messages, *, seed, thinking=None, **kw):
        head = messages[1]["content"][0]["text"]
        img = None
        part = next((p for p in messages[1]["content"] if p["type"] == "image_url"), None)
        if part is not None:
            import base64, io
            from PIL import Image
            data = base64.b64decode(part["image_url"]["url"].split(",", 1)[1])
            if data.startswith(b"\x89PNG\r\n"):
                im = Image.open(io.BytesIO(data))
                img = ("E", im.size, im.convert("RGB").getpixel((5, 5)))
        self.calls.append((seed, thinking, head[:20], img))
        button = "LEFT" if "## Your score" in head else "UP"
        text = json.dumps({"reasoning": "Points matter." if "## Your score" in head else "Go.",
                           "actions": [{"button": button}]})
        return SimpleNamespace(text=text, thinking="", truncated=False, prompt_tokens=100, completion_tokens=10,
                               latency_s=0.1, thinking_cut=False, request_options={"seed": seed})


class FakeExecutor:
    """Moves the player one tile in the pressed direction; LEFT reaches ground never walked."""

    def run(self, point, state, presses, logged_facts):
        before = logged_facts
        after = json.loads(json.dumps(before))
        b = presses[0].button.value
        s = after["snapshot"]
        s["x"] += {"LEFT": -1, "RIGHT": 1}.get(b, 0)
        s["y"] += {"UP": -1, "DOWN": 1}.get(b, 0)
        earned = {"ground": 1} if b == "LEFT" else {}
        steps = 5
        return ps.Exec([{"button": b, "count": 1}], b, [b], f"Moved {b}", [], None, before, after, earned, steps,
                       steps - (1 if b == "UP" else -1), False, None, True, None)


def test_end_to_end_two_points_through_report(tmp_path, monkeypatch):
    from harness.core.config import load_config
    config = load_config(ROOT / "configs" / "example.toml")
    facts = _facts(x=5, y=5)
    recs = {"t/1": [{"turn": 10, "prompt": PROMPT, "facts": facts, "reply_raw": json.dumps(
        {"reasoning": "Go.", "actions": [{"button": "UP"}]})}]}
    monkeypatch.setattr(ps, "run_config", lambda trial: config)
    monkeypatch.setattr(ps, "point_frame_png", lambda p, c: b"\x89PNG")
    points = []
    for pid, cls in (("p1", "stall"), ("p2", "productive")):
        points.append({"id": pid, "class": cls, "trial": "t/1", "turn": 10, "logged_seed": 50,
                       "logged_thinking": "off", "logged_actions": [{"button": "UP", "count": 1}],
                       "logged_end": [3, 0, 5, 4], "target_tile": [5, 0], "target_kind": "side", "oldest_goal": "Go north",
                       "score": _data(), "history": {"same_tile_actions_10": [{"turn": 9, "actions": [{"button": "UP", "count": 1}]}],
                                                     "end_spots_30": [[3, 0, 5, 5], [3, 0, 5, 4]]},
                       "acceptable": {"any": [{"ends_as_logged": True}, {"earned_min": 1}]} if cls == "productive" else None})
    client = Scripted()
    lines = []
    res = ps.run_probe(points, ps.ARMS, 2, client_for=lambda c: client, executor=FakeExecutor(),
                       states={"p1": tmp_path, "p2": tmp_path}, out=lines.append, records_cache=dict(recs))
    assert len(res["items"]) == 2 * 5 * 2 and len(lines) == 20 and not res["errors"]
    a = [i for i in res["items"] if i["point"] == "p1" and i["arm"] == "A"]
    assert a[0]["same_reply_as_logged"] is True and a[0]["same_as_logged"] and a[0]["repeats"]
    assert not a[0]["new_spot"] and a[0]["toward_target"] is True
    c = [i for i in res["items"] if i["point"] == "p1" and i["arm"] == "C"]
    assert c[0]["new_spot"] and c[0]["toward_target"] is False and c[0]["mentions"] and c[0]["earned_points"] == 1
    p2c = [i for i in res["items"] if i["point"] == "p2" and i["arm"] in "CD"]
    assert all(i["acceptable"] for i in p2c)
    # the seeds are shared by the arms of a point and the first is the logged one
    assert {s for s, _, _, _ in client.calls} == {50, 50 + 104_729}
    # arm E: the logged text and a black picture of the logged size
    e_imgs = [img for _, _, head, img in client.calls if img is not None and img[0] == "E"]
    assert e_imgs and all(img[1] == (720, 480) and img[2] == (0, 0, 0) for img in e_imgs)
    assert res["prompts"]["p1"]["E"] == res["prompts"]["p1"]["A"]
    text = ps.format_report({"items": res["items"]})
    assert "E minus A" in text and text.count("E and A sent the same action list on 2 of 2") == 2
    assert set(res["prompts"]["p1"]) == set(ps.ARMS) and "## Your score" in res["prompts"]["p1"]["D"]
    path = tmp_path / "res.json"
    path.write_text(json.dumps(res))
    assert ps.main(["report", str(path)]) == 0


# --- the real game ------------------------------------------------------------------------------------

@pytest.mark.rom
def test_real_checkpoint_two_replies_two_verdicts(tmp_path, rom_path):
    import shutil
    from harness.core.config import load_config
    from harness.core.interfaces import Button, Press
    src = ROOT / "tests" / "fixtures" / "target" / "pallet_turn150.state"
    state = tmp_path / "pallet.state"
    shutil.copy(src, state)
    shutil.copy(str(src) + ".adapter.json", str(state) + ".adapter.json")
    Path(str(state) + ".loop.json").write_text(json.dumps({"turn": 150}))
    config = load_config(ROOT / "configs" / "example.toml")
    ex = ps.Executor(str(rom_path))
    point = {"id": "x", "trial": "fixture", "turn": 151, "target_tile": [20, 5], "target_kind": "side",
             "prior": {"items": [], "flags_max": None},
             "history": {"same_tile_actions_10": [], "end_spots_30": [[3, 0, 16, 14]]},
             "logged_actions": [{"button": "UP", "count": 1}], "logged_end": [4, 3, 6, 12],
             "acceptable": {"any": [{"toward_target": True}]}}
    ex._configs["fixture"] = config
    # into the lab door just above: another map, away from a target on this map
    up = ex.run(point, state, [Press(Button.UP)], None)
    assert up.error is None and up.restore_ok
    assert ps.spot(up.before) == (3, 0, 16, 14)
    assert up.map_changed and ps.map_key(up.after) == "4.3"
    m_up = ps.measure(point, SimpleNamespace(presses=[Press(Button.UP)], reasoning="", comment=None, next=None,
                                              done=(), goals=None), up)
    assert m_up["same_as_logged"] and m_up["new_spot"] and m_up["toward_target"] is False and not m_up["acceptable"]
    # two steps right: same map, nearer the target by the planner's walk
    right = ex.run(point, state, [Press(Button.RIGHT, 2)], None)
    assert ps.spot(right.before) == (3, 0, 16, 14) and ps.spot(right.after) == (3, 0, 18, 14)
    assert not right.map_changed and right.before_steps == 13
    m_right = ps.measure(point, SimpleNamespace(presses=[Press(Button.RIGHT, 2)], reasoning="score!", comment=None,
                                                 next=None, done=(), goals=None), right)
    assert m_right["toward_target"] == (right.after_steps < right.before_steps)
    assert m_right["new_spot"] and not m_right["same_as_logged"] and m_right["mentions"]
    assert m_right["acceptable"] == m_right["toward_target"]
    assert m_up != m_right
    # the same reply executed again from the same state gives the same result
    again = ex.run(point, state, [Press(Button.RIGHT, 2)], None)
    assert ps.spot(again.after) == ps.spot(right.after) and again.earned == right.earned
