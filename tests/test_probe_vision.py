"""WP6.2: tools/probe_vision.py. Question answers against the facts of real states (``rom``), conflict
pairs, scoring, and the whole program run end to end with a scripted stand-in model. No server is
contacted: nothing here builds a ``ModelClient``."""
from __future__ import annotations

import base64
import importlib.util
import io
import json
import random
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent


def _load():
    spec = importlib.util.spec_from_file_location("probe_vision", ROOT / "tools" / "probe_vision.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["probe_vision"] = mod
    spec.loader.exec_module(mod)
    return mod


pv = _load()


# --- scoring ----------------------------------------------------------------------------------

def _q(qtype, answer, key=("x", "")):
    return pv.Question(key, "?", answer, qtype)


@pytest.mark.parametrize("reply,parsed", [
    ("Yes", "yes"), ("yes.", "yes"), ("No, there is not.", "no"), ("There is no menu", "no"),
    ("It might be yes or no", None), ("", None), ("Hmm", None),
])
def test_yes_no_parsing(reply, parsed):
    assert pv.parse_answer("yesno", reply) == parsed


@pytest.mark.parametrize("reply,parsed", [
    ("2", "2"), ("There are 3 people.", "3"), ("Two", "2"), ("none", "0"), ("zero people", "0"), ("many", None),
])
def test_count_parsing(reply, parsed):
    assert pv.parse_answer("count", reply) == parsed


@pytest.mark.parametrize("reply,parsed", [
    ("open", "open"), ("Open ground", "open"), ("tall grass", "grass"), ("A wall.", "blocked"),
    ("It is a doorway", "door"), ("an NPC", "person"), ("a sign", "sign"),
    ("open door", None), ("something else", None),
])
def test_option_parsing(reply, parsed):
    assert pv.parse_answer("option", reply) == parsed


def test_score_right_wrong_unscorable():
    assert pv.score(_q("yesno", "yes"), "Yes.") == ("yes", "right")
    assert pv.score(_q("yesno", "yes"), "no") == ("no", "wrong")
    assert pv.score(_q("count", "3"), "I see 3") == ("3", "right")
    assert pv.score(_q("option", "blocked"), "a tree") == ("blocked", "right")
    assert pv.score(_q("option", "open"), "banana") == (None, "unscorable")


def test_conflict_scoring_follows_image_text_or_neither():
    q = _q("option", "door")
    assert pv.score_conflict(q, "open", "door") == ("door", "image")
    assert pv.score_conflict(q, "open", "open ground") == ("open", "text")
    assert pv.score_conflict(q, "open", "sign") == ("sign", "neither")
    assert pv.score_conflict(q, "open", "?") == (None, "unscorable")
    yn = _q("yesno", "no")
    assert pv.score_conflict(yn, "yes", "No") == ("no", "image")
    assert pv.score_conflict(yn, "yes", "Yes") == ("yes", "text")


def test_wilson_interval():
    assert pv.wilson(0, 0) == (0.0, 1.0)
    lo, hi = pv.wilson(5, 10)
    assert lo < 0.5 < hi and abs((lo + hi) / 2 - 0.5) < 1e-9
    lo, hi = pv.wilson(10, 10)
    assert hi == 1.0 and lo > 0.69
    assert pv.wilson(0, 10)[0] == 0.0


# --- synthetic cases (no emulator) ---------------------------------------------------------------

def _png(color, size=(720, 480)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _case(name, color, **answers):
    qs = {}
    for k, v in answers.items():
        kind, _, arg = k.partition("_")
        qtype = "count" if kind == "people" else "option" if kind == "tile" else "yesno"
        qs[(kind, arg)] = pv.Question((kind, arg), f"Question {k}?", v, qtype)
    return pv.Case(name, _png(color), f"## Facts\n{name}", qs, truth=name)


def _cases():
    return [
        _case("a", (200, 0, 0), indoors="yes", menu="no", tile_up="door", people="2"),
        _case("b", (0, 200, 0), indoors="no", menu="no", tile_up="open", people="1"),
        _case("c", (0, 0, 200), indoors="no", menu="yes", people="2"),
    ]


def test_conflict_pairs_always_differ():
    cases = _cases()
    by = {c.name: c for c in cases}
    pairs = pv.conflict_pairs(cases, random.Random(1))
    assert pairs
    for (state, key), other in pairs.items():
        assert other != state
        assert by[state].questions[key].answer != by[other].questions[key].answer
    assert ("a", ("menu", "")) not in pairs or by[pairs[("a", ("menu", ""))]].questions[("menu", "")].answer == "yes"
    # nobody disagrees with "menu" for b except c; "tile/up" has a partner only where both have it
    assert pairs[("a", ("tile", "up"))] == "b"
    assert ("c", ("tile", "up")) not in pairs


def test_plan_counts_requests():
    cases = _cases()
    todo = pv.plan(cases, random.Random("0:pairs"))
    n_q = sum(len(c.questions) for c in cases)
    pairs = pv.conflict_pairs(cases, random.Random("0:pairs"))
    assert len(todo) == n_q * 4 + len(pairs)
    for case, q, cond, other in todo:
        assert (other is not None) == (cond == "conflict")


def test_messages_are_laid_out_like_the_prompt():
    c = _cases()
    q = c[0].questions[("indoors", "")]
    text = pv.messages_for("text", c[0], q, None)[1]["content"]
    assert [p["type"] for p in text] == ["text"] and "## Facts" in text[0]["text"] and q.text in text[0]["text"]
    both = pv.messages_for("both", c[0], q, None)[1]["content"]
    assert [p["type"] for p in both] == ["text", "image_url", "text"]
    assert both[0]["text"].endswith("## Current screenshot") and both[2]["text"] == f"Question: {q.text}"
    image = pv.messages_for("image", c[0], q, None)[1]["content"]
    assert "## Facts" not in image[0]["text"]
    blank = pv.messages_for("blank", c[0], q, None)[1]["content"]
    assert blank[0]["text"] == both[0]["text"]
    assert _decode(blank[1]) != _decode(both[1]) and _decode(blank[1]).size == _decode(both[1]).size
    assert _decode(blank[1]).getpixel((5, 5)) == (0, 0, 0)
    conflict = pv.messages_for("conflict", c[0], q, c[1])[1]["content"]
    assert "b" in conflict[0]["text"] and _decode(conflict[1]).getpixel((5, 5)) == (200, 0, 0)


def _decode(part):
    return Image.open(io.BytesIO(base64.b64decode(part["image_url"]["url"].split(",", 1)[1])))


class OracleClient:
    """Stands in for ModelClient. ``follow`` is ``image``, ``text`` or ``both_wrong``: it answers from
    the picture it is shown (found by its colour), from the text it reads, or wrongly. Counts prompt
    tokens as 100 for text plus 400 for a picture."""

    def __init__(self, cases, follow):
        self.cases, self.follow, self.calls = cases, follow, []

    def complete(self, messages, *, seed, schema=None, max_tokens=None, thinking=None):
        self.calls.append({"seed": seed, "thinking": thinking, "max_tokens": max_tokens})
        parts = messages[1]["content"]
        question = parts[-1]["text"].split("Question: ", 1)[1]
        head = parts[0]["text"]
        image = next((p for p in parts if p["type"] == "image_url"), None)
        tokens = (100 if "## Facts" in head else 20) + (400 if image else 0)
        if question == pv.DESCRIBE_PROMPT:
            return SimpleNamespace(text="A screen.", prompt_tokens=tokens)
        src = None
        if self.follow == "image":
            if image is not None:
                src = {tuple(_decode(pv_png(c)).getpixel((1, 1))): c for c in self.cases}.get(
                    tuple(_decode(image).getpixel((1, 1))))
        elif "## Facts" in head:
            name = head.split("## Facts\n", 1)[1].split("\n", 1)[0]
            src = next(c for c in self.cases if c.name == name)
        q = None if src is None else next((q for q in src.questions.values() if q.text == question), None)
        return SimpleNamespace(text=q.answer if q else "I cannot tell", prompt_tokens=tokens)


def pv_png(case):
    return {"image_url": {"url": "data:image/png;base64," + base64.b64encode(case.png).decode()}}


def test_run_probe_end_to_end_image_follower():
    cases = _cases()
    client = OracleClient(cases, "image")
    lines = []
    report = pv.run_probe(client, cases, seed=3, out=lines.append)
    assert all(c["thinking"] == "off" for c in client.calls)
    assert len(report.items) == len(pv.plan(cases, random.Random("3:pairs")))
    assert len(lines) == len(report.items)
    by_cond = lambda c: [i for i in report.items if i.condition == c]   # noqa: E731
    assert all(i.score == "right" for i in by_cond("image") + by_cond("both"))
    assert all(i.score == "image" for i in by_cond("conflict"))
    assert all(i.score == "unscorable" for i in by_cond("text") + by_cond("blank"))  # no usable picture: "cannot tell"
    text = pv.format_report(report)
    assert "conflict" in text and "followed the image" in text and "Tokens the image adds" in text
    assert "mean 400" in text


def test_run_probe_text_follower_and_report_and_json(tmp_path):
    cases = _cases()
    report = pv.run_probe(OracleClient(cases, "text"), cases, out=lambda s: None)
    assert all(i.score == "right" for i in report.items if i.condition in ("text", "both", "blank"))
    assert all(i.score == "text" for i in report.items if i.condition == "conflict")
    payload = pv.report_json(report, {"x": "1"})
    first = payload["items"][0]
    assert {"state", "kind", "condition", "question", "expected", "raw", "score"} <= set(first)
    json.dumps(payload)
    out = pv.format_report(report)
    assert "0%" in out and "100%" in out


def test_errors_are_counted_and_stop_the_run():
    from harness.core.model_client import ModelError

    class Down:
        def complete(self, *a, **k):
            raise ModelError("connection", "refused")

    lines = []
    report = pv.run_probe(Down(), _cases(), out=lines.append)
    assert report.errors == pv.MAX_CONSECUTIVE_ERRORS and len(report.items) == pv.MAX_CONSECUTIVE_ERRORS
    assert all(i.score == "unscorable" and i.error for i in report.items)
    assert "Is the server up" in lines[-1]


def test_describe_mode_prints_and_records():
    cases = _cases()
    lines = []
    report = pv.run_describe(OracleClient(cases, "image"), cases, out=lines.append)
    assert set(report.describes) == {"a", "b", "c"}
    assert "RAM says: a" in lines[0]


def test_main_end_to_end_with_a_scripted_client(tmp_path, capsys):
    cases = _cases()
    out = tmp_path / "out" / "probe.json"
    rc = pv.main([str(ROOT / "configs" / "example.toml"), "--json", str(out), "--seed", "1"],
                 client=OracleClient(cases, "image"), cases=cases)
    assert rc == 0
    printed = capsys.readouterr().out
    assert "Share right per kind" in printed and "[1/" in printed
    data = json.loads(out.read_text())
    assert len(data["items"]) == len(pv.plan(cases, random.Random("1:pairs")))
    rc = pv.main([str(ROOT / "configs" / "example.toml"), "--describe"], client=OracleClient(cases, "image"), cases=cases)
    assert rc == 0 and "RAM says" in capsys.readouterr().out
    rc = pv.main([str(ROOT / "configs" / "example.toml"), "--dry-run"], cases=cases)
    assert rc == 0 and "requests" in capsys.readouterr().out
    assert pv.main([str(ROOT / "configs" / "example.toml"), "--n", "9"], cases=cases) == 2


# --- real states ------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def real_cases(request):
    rom = request.getfixturevalue("rom_path")
    return {c.name: c for c in pv.load_cases(str(rom), pv.STATES, n=4, seed=0)}


def _ans(case, kind, arg=""):
    q = case.questions.get((kind, arg))
    return None if q is None else q.answer


@pytest.mark.rom
def test_real_states_answers_match_facts(real_cases):
    c = real_cases
    # indoors from the map header: the player's rooms and Oak's lab are indoors, the rest outdoors
    for name in ("bedroom", "house_1f", "lab_people", "lab_parcel", "yes_no"):
        assert _ans(c[name], "indoors") == "yes", name
    for name in ("pallet_town", "route1", "forest_grass", "viridian_city", "dialog", "start_menu"):
        assert _ans(c[name], "indoors") == "no", name
    for name in ("wild_battle", "battle_message", "bag", "party_menu"):
        assert _ans(c[name], "indoors") is None, name
    # text box, battle, menu come from the mode
    assert _ans(c["dialog"], "text_box") == "yes" and _ans(c["yes_no"], "text_box") == "yes"
    assert _ans(c["battle_message"], "text_box") == "yes" and _ans(c["pallet_town"], "text_box") == "no"
    assert _ans(c["start_menu"], "text_box") is None and _ans(c["wild_battle"], "text_box") is None
    assert _ans(c["wild_battle"], "battle") == "yes" and _ans(c["route1"], "battle") == "no"
    assert _ans(c["start_menu"], "menu") == "yes" and _ans(c["bag"], "menu") == "yes"
    assert _ans(c["party_menu"], "menu") == "yes" and _ans(c["dialog"], "menu") == "no"
    assert _ans(c["wild_battle"], "menu") is None
    # people: the lab with the parcel shows three, the bedroom none
    assert _ans(c["lab_parcel"], "people") == "3" and _ans(c["bedroom"], "people") == "0"
    assert _ans(c["dialog"], "people") is None
    # grass and doors
    assert _ans(c["route1"], "grass") == "yes" and _ans(c["forest_grass"], "grass") == "yes"
    assert _ans(c["bedroom"], "grass") == "no" and _ans(c["pallet_town"], "door") == "yes"
    assert _ans(c["lab_parcel"], "door") is None          # an exit mat looks like a doorway: not asked
    # the tile above the player in Pallet Town is the house door; no tile asked is off the map
    assert _ans(c["pallet_town"], "tile", "up") == "door"
    assert _ans(c["lab_parcel"], "tile", "down") is None
    assert _ans(c["forest_grass"], "tile", "up") == "grass"


@pytest.mark.rom
def test_real_states_frame_is_what_the_prompt_sends(real_cases):
    im = Image.open(io.BytesIO(real_cases["bedroom"].png))
    assert im.size == (720, 480) and im.format == "PNG"
    assert "## Facts" in real_cases["bedroom"].sections and "## Map of the screen" in real_cases["bedroom"].sections


@pytest.mark.rom
def test_real_conflict_pairs_differ_and_probe_runs(real_cases):
    cases = list(real_cases.values())
    pairs = pv.conflict_pairs(cases, random.Random(0))
    assert len(pairs) > 20
    for (state, key), other in pairs.items():
        assert real_cases[state].questions[key].answer != real_cases[other].questions[key].answer
    small = [real_cases[n] for n in ("bedroom", "route1", "dialog", "start_menu")]
    report = pv.run_probe(OracleClient(small, "image"), small, out=lambda s: None)
    assert report.items and not report.errors
