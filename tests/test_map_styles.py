"""WP7.16: more text-map styles (``tilemap.render(style=...)``) and the stronger map-reading probe
(``tools/probe_map.py``).

Without the ROM: every style renders every committed text-map fixture (tests/fixtures/tilemap/) and
reads back, tile by tile, to exactly what the grid shows (so each names every door, sign, person,
thing and look-at tile the grid names); the lines under the map are the grid's; the rays agree with
the probe's own count; the compass offsets agree with the coordinates; the probe's answers on made-up
and real maps; its scoring; and the probe end to end with a scripted stand-in client (no server).
"""
from __future__ import annotations

import importlib.util
import json
import random
import re
import sys
from pathlib import Path

import pytest

from harness.gen3 import tilemap as tmod
from harness.gen3.tilemap import MapNotes, PersonNote, Thing, TileMap, render
from tests.test_tilemap import CASES, NO_MAP, _replay

ROOT = Path(__file__).resolve().parent.parent
MAP_CASES = sorted(set(CASES) - NO_MAP)
NEW_STYLES = ("sparse", "rays", "cells", "compass")


def _probe():
    spec = importlib.util.spec_from_file_location("probe_map", ROOT / "tools" / "probe_map.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["probe_map"] = module
    spec.loader.exec_module(module)
    return module


probe = _probe()


def _tm(rows, player, **extra) -> TileMap:
    return TileMap(map_id=(0, 0), left=0, top=0, rows=tuple(rows), player=player, facing="up",
                   under=extra.pop("under", "."), **extra)


# --- reading each style back ----------------------------------------------------------------

def _symbols(tm: TileMap) -> dict:
    """What the grid draws on each tile shown."""
    at = tmod._marks_at(tm, tmod.marks(tm))
    x0, y0, x1, y1 = tm.shown
    return {(x, y): at.get((x, y)) or tm.at(x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)}


def _read_grid(text: str, tm: TileMap) -> dict:
    lines = [line for line in text.splitlines() if line not in tmod._edge_lines(tm)]
    xs = [int(v) for v in lines[1].split()]
    x0, y0, x1, y1 = tm.shown
    label = max(len(str(y0)), len(str(y1)))
    out = {}
    for line in lines[2:2 + y1 - y0 + 1]:
        y = int(line[:label])
        for x, symbol in zip(xs, line[label + 1:].split("  ")):
            out[(x, y)] = symbol
    return out


_CELL = re.compile(r"^(?:(\d):(-?\d+)|(\D)(-?\d+))$")


def _read_cells(text: str) -> dict:
    out = {}
    for line in text.splitlines():
        m = re.match(r"^y(-?\d+): (.*)$", line)
        if not m:
            continue
        y = int(m.group(1))
        for token in m.group(2).split(" "):
            c = _CELL.match(token)
            assert c, token
            symbol, x = (c.group(1), c.group(2)) if c.group(1) else (c.group(3), c.group(4))
            out[(int(x), y)] = {"G": tmod.GRASS}.get(symbol, symbol)
    return out


_RUN = re.compile(r"^(.+) x(-?\d+)(?:-(-?\d+))?$")


def _read_spans(text: str) -> dict:
    out = {}
    for line in text.splitlines():
        m = re.match(r"^y(-?\d+): (.*)$", line)
        if not m:
            continue
        y = int(m.group(1))
        for run in m.group(2).split("; "):
            r = _RUN.match(run)
            assert r, run
            a = int(r.group(2))
            b = int(r.group(3)) if r.group(3) is not None else a
            for x in range(a, b + 1):
                out[(x, y)] = r.group(1)
    return out


_ONE = re.compile(r"^(.+) \((-?\d+),(-?\d+)\)$")
_RECT = re.compile(r"^(.+) x(-?\d+)(?:-(-?\d+))? y(-?\d+)(?:-(-?\d+))?$")


def _read_sparse(text: str, tm: TileMap) -> dict:
    lines = text.splitlines()
    head = next(i for i, line in enumerate(lines) if line.startswith("Shown: "))
    m = re.match(r"Shown: x(-?\d+)-(-?\d+), y(-?\d+)-(-?\d+)\. Every tile there is (open ground|tall grass) except",
                 lines[head])
    assert m, lines[head]
    x0, x1, y0, y1 = (int(v) for v in m.groups()[:4])
    assert (x0, y0, x1, y1) == tm.shown
    ground = {"open ground": "open", "tall grass": "grass"}[m.group(5)]
    out = {(x, y): ground for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)}
    covered = set()
    for line in lines[head + 1:]:
        one, rect = _ONE.match(line), _RECT.match(line)
        if one:
            tiles, word = [(int(one.group(2)), int(one.group(3)))], one.group(1)
        elif rect:
            xa, xb = int(rect.group(2)), int(rect.group(3) or rect.group(2))
            ya, yb = int(rect.group(4)), int(rect.group(5) or rect.group(4))
            tiles, word = [(x, y) for y in range(ya, yb + 1) for x in range(xa, xb + 1)], rect.group(1)
        else:
            break                                           # the legend begins
        for tile in tiles:
            assert tile not in covered, f"{tile} listed twice"
            covered.add(tile)
            out[tile] = word
    return out


@pytest.mark.parametrize("name", MAP_CASES)
def test_every_style_reads_back_to_the_grid(name):
    tm, _ = _replay(name)
    symbols = _symbols(tm)
    words = tmod.tile_words(tm)
    assert _read_grid(render(tm, style="grid"), tm) == symbols
    assert _read_cells(render(tm, style="cells")) == symbols
    for style in ("spans", "rays", "compass"):
        assert _read_spans(render(tm, style=style)) == words, style
    sparse = _read_sparse(render(tm, style="sparse"), tm)
    sparse.pop(tm.player)
    assert sparse == {t: w for t, w in words.items() if t != tm.player}
    # what the grid names is in every style: doors, signs, people, things, look-at tiles
    named = {t: s for t, s in symbols.items() if s not in (tmod.OPEN, tmod.BLOCKED, tmod.GRASS, tmod.PLAYER)}
    for tile, symbol in named.items():
        word = words[tile]
        assert word != "open" and word != "blocked", (tile, symbol, word)


@pytest.mark.parametrize("name", MAP_CASES)
def test_lines_under_the_map_are_the_grids(name):
    tm, _ = _replay(name)
    grid = render(tm).splitlines()
    on_screen = next((line for line in grid if line.startswith("On screen: ")), None)
    next_to = next(line for line in grid if line.startswith("Next to you: "))
    for style in NEW_STYLES:
        text = render(tm, style=style)
        assert tmod._header(tm) in text.splitlines()[0], style
        assert text.splitlines()[-1] == next_to, style
        lines = text.splitlines()
        if style == "compass":
            line = next((ln for ln in lines if ln.startswith("On screen (")), None)
            if on_screen is None:
                assert line is None
                continue
            plain = "On screen: " + re.sub(r" \[[^\]]*\]", "", line.split("): ", 1)[1])
            assert plain == on_screen
        else:
            assert (on_screen in lines) if on_screen else not any(ln.startswith("On screen") for ln in lines), style
        if tm.walls:
            assert tmod._walls(tm)[0] in lines


@pytest.mark.parametrize("name", MAP_CASES)
def test_rays_agree_with_the_probes_count(name):
    tm, _ = _replay(name)
    lines = render(tm, style="rays").splitlines()
    start = lines.index("Straight lines from you (1 step away is the tile next to you):")
    for line, direction in zip(lines[start + 1:start + 5], ("up", "down", "left", "right")):
        assert line.startswith(direction + ": ")
        steps = probe.steps_to_blocked(tm, direction)
        if " you stand on" in line:                # the way out of the mat or stairs stood on (WP7.78)
            assert tm.press[tm.player] == direction
            continue
        last = re.sub(r" \(the next place from \d+ steps? away\)$", "", line.split(": ", 1)[1].rsplit(", then ", 1)[-1])
        if last.startswith(("blocked ", "look-at ")):
            n = int(re.search(r" (\d+) steps? away", last).group(1))
            assert n == steps, line
        else:
            assert last == "the edge of the view" or last.startswith("a wall before"), line
            if last == "the edge of the view":
                assert steps is None, line


@pytest.mark.parametrize("name", MAP_CASES)
def test_compass_offsets_agree_with_coordinates(name):
    tm, _ = _replay(name)
    px, py = tm.player
    text = render(tm, style="compass")
    found = re.findall(r"\((-?\d+),(-?\d+)\) \[([^\]]+)\]", text)
    assert found or "On screen" not in text
    for x, y, offset in found:
        dx = dy = 0
        for n, word in re.findall(r"(\d+) (up|down|left|right)", offset):
            n = int(n)
            dy += {"up": -n, "down": n}.get(word, 0)
            dx += {"left": -n, "right": n}.get(word, 0)
        assert (px + dx, py + dy) == (int(x), int(y)), (x, y, offset)


def test_pallet_town_in_each_style():
    tm, _ = _replay("pallet_town")
    sparse = render(tm, style="sparse").splitlines()
    assert sparse[1].startswith("Shown: x0-13, y3-13. Every tile there is open ground except these")
    assert sparse[2:12] == ["blocked x0-1 y3-13", "blocked x5-9 y4-6", "sign (4,7)", "blocked (5,7)", "door (6,7)",
                            "blocked x7-9 y7", "sign (13,7)", "blocked x13 y10-13", "blocked x5-8 y11", "sign (9,11)"]
    rays = render(tm, style="rays").splitlines()
    assert rays[13:17] == ["up: door 1 step away (6,7), then blocked 2 steps away (6,6)",
                           "down: open 1 to 2 steps away, then blocked 3 steps away (6,11)",
                           "left: open 1 to 4 steps away, then blocked 5 steps away (1,8)",
                           "right: open 1 to 7 steps away, then the edge of the view"]
    cells = render(tm, style="cells").splitlines()
    assert cells[5] == "y7: #0 #1 .2 .3 S4 #5 D6 #7 #8 #9 .10 .11 .12 S13"
    compass = render(tm, style="compass")
    assert ("On screen ([2 up, 1 left]: how far it is from you): door (6,7) [1 up], sign (4,7) [1 up, 2 left], "
            "sign (13,7) [1 up, 7 right], sign (9,11) [3 down, 3 right]") in compass
    for style in NEW_STYLES:              # the sparse style is the shortest, the others within 1.5x spans
        assert len(render(tm, style="sparse")) <= len(render(tm, style=style))
        assert len(render(tm, style=style)) <= 1.5 * len(render(tm, style="spans")), style


def test_styles_carry_the_memory_notes_and_marks():
    tm = _tm(["##..P.D", ".@.,,O.", "~~vvX.S", "#####??"], (1, 1), press={(4, 2): "down"},
             things=(Thing(4, 0, "boy", "person", 1), Thing(5, 1, "item ball", "thing", 2)),
             signs={(6, 2): (tmod.SIGN_WALK_DEFAULT, tmod.ALL_SIDES)},
             looks={(5, 3): tmod.ALL_SIDES, (6, 3): frozenset({"above"})})
    notes = MapNotes(exits={(6, 0): ("to the shop, used 3 times", "to the shop")}, signs={(6, 2): '"Hello"'},
                     people={1: PersonNote(None, "Hi there", "talked to")})
    for style in tmod.STYLES:
        text = render(tm, notes, style=style)
        assert 'door (6,0) to the shop, used 3 times' in re.sub(r" \[[^\]]*\]", "", text), style
        assert '"Hello"' in text and 'said "Hi there"' in text, style
        assert "1 boy (4,0)" in text and "a item ball (5,1)" in text, style
        assert "(5,3)" in text or "look-at x5-6" in text or "look-at x5" in text, style
    assert "G3 G4" in render(tm, style="cells") and "G tall grass" in render(tm, style="cells")
    assert "1:4" in render(tm, style="cells") and "a5" in render(tm, style="cells")
    assert "look-at x5-6 y3" in render(tm, style="sparse")
    with pytest.raises(ValueError):
        render(tm, style="table")


def test_sparse_takes_grass_as_ground_when_grass_is_most_of_it():
    tm = _tm([",,,,", ",@,.", ",,##"], (1, 1))
    lines = render(tm, style="sparse").splitlines()
    assert "Every tile there is tall grass except these" in lines[1]
    assert lines[2:4] == ["open (3,1)", "blocked x2-3 y2"]


def test_rays_stop_at_a_wall_between_tiles():
    tm = _tm(["....", ".@..", "...."], (1, 1), walls=frozenset({((1, 1), (2, 1))}))
    lines = render(tm, style="rays").splitlines()
    assert "right: a wall before (2,1)" in lines
    assert "left: open 1 step away (0,1), then the edge of the view" in lines


# --- the probe's answers ----------------------------------------------------------------------

def test_first_step_goes_around_a_wall_and_over_a_ledge():
    tm = _tm([".....", ".###.", "..@.."], (2, 2))
    assert probe.first_steps(tm, (2, 0)) == {"left", "right"}       # straight up is a wall
    assert probe.first_steps(tm, (0, 0)) == {"left"}
    assert probe.walk_distances(tm, tm.player)[(2, 0)] == 6
    tm = _tm([".@.", "#v#", "..."], (1, 0))
    assert probe.walk_distances(tm, tm.player)[(1, 2)] == 1          # one press jumps the ledge
    assert probe.first_steps(tm, (0, 2)) == {"down"}
    tm = _tm(["...", ".@.", "..."], (1, 1), walls=frozenset({((1, 0), (1, 1))}))
    assert "up" not in dict(probe.moves(tm, (1, 1)))
    tm = _tm(["...", ".@.", "..."], (1, 1), under="X", press={(1, 1): "up"})
    assert "up" not in dict(probe.moves(tm, (1, 1)))                 # that press leaves the place


def test_probe_answers_on_pallet_town():
    tm, _ = _replay("pallet_town")                                   # player (6,8), facing down
    assert probe.straight_clear(tm, (6, 11)) and not probe.straight_clear(tm, (6, 13))
    assert not probe.straight_clear(tm, (6, 6))                      # the door is in between
    assert probe.straight_clear(tm, (2, 8)) and not probe.straight_clear(tm, (0, 8))
    assert probe.landmarks(tm) == [("the sign at (4,7)", 4, 7), ("the door", 6, 7), ("the sign at (13,7)", 13, 7),
                                   ("the sign at (9,11)", 9, 11)]
    assert probe.compass(tm, 4, 7) == "north,west" and probe.compass(tm, 9, 11) == "south,east"
    assert probe.compass(tm, 6, 7) == "north"
    assert probe.first_steps(tm, (6, 12)) == {"down", "left"}        # round the blocks of y11 by x4
    assert probe.walk_distances(tm, tm.player)[(6, 12)] == 8
    assert probe.first_steps(tm, (4, 3)) == {"left"}


def test_probe_questions_have_the_right_answers():
    for name in ("lab_after_rival", "pallet_town", "route1_ledges", "viridian_mart"):
        tm, _ = _replay(name)
        qs = probe.make_questions(tm, 12, random.Random(f"0:{name}"))
        assert qs == probe.make_questions(tm, 12, random.Random(f"0:{name}"))
        for kind in probe.KINDS:
            texts = [q.text for q in qs if q.kind == kind]
            assert len(texts) == len(set(texts)) <= 12, kind
        for q in qs:
            coords = [tuple(map(int, c)) for c in re.findall(r"\((-?\d+),(-?\d+)\)", q.text)]
            if q.kind == "first_step":
                assert set(q.answer.split("|")) == probe.first_steps(tm, coords[0])
            elif q.kind == "straight_clear":
                px, py = tm.player
                assert coords[0][0] == px or coords[0][1] == py
                assert (q.answer == "yes") == probe.straight_clear(tm, coords[0])
            elif q.kind == "which_side":
                label = q.text.split(" is ", 1)[1].split(": north")[0]
                x, y = next((x, y) for lab, x, y in probe.landmarks(tm) if lab == label)
                assert q.answer == probe.compass(tm, x, y)
            elif q.kind == "what_at":
                assert q.answer == probe.tile_word(tm, *coords[0])
        if name == "lab_after_rival":
            fs = [q for q in qs if q.kind == "first_step"]
            px, py = tm.player
            detours = [q for q in fs if not {d for d, (dx, dy) in tmod.DIRECTIONS.items()
                                             if (tuple(map(int, re.findall(r"-?\d+", q.text)[:2]))[0] - px) * dx
                                             + (tuple(map(int, re.findall(r"-?\d+", q.text)[:2]))[1] - py) * dy > 0}
                       <= set(q.answer.split("|"))]
            assert len(detours) >= len(fs) // 2
    tm, _ = _replay("lab_after_rival")
    assert probe.tile_word(tm, 8, 8) == "look-at" and probe.steps_to_blocked(tm, "right") == 1


def test_probe_judges_conservatively():
    Q = probe.Question
    j = probe.judge
    assert j(Q("first_step", "", "left|right"), "LEFT") == "right"
    assert j(Q("first_step", "", "left|right"), "Press RIGHT.") == "right"
    assert j(Q("first_step", "", "left|right"), "UP") == "wrong"
    assert j(Q("first_step", "", "left|right"), "left or right") == "ambiguous"
    assert j(Q("first_step", "", "left"), "") == "ambiguous"
    assert j(Q("which_side", "", "north,west"), "North and west") == "right"
    assert j(Q("which_side", "", "north,west"), "northwest") == "right"
    assert j(Q("which_side", "", "north,west"), "North.") == "wrong"
    assert j(Q("which_side", "", "north"), "north or south") == "ambiguous"
    text = "Which is nearer to you, ...: first the door, or second the sign at (4,7)? Answer first or second."
    assert j(Q("nearest", text, "first"), "First.") == "right"
    assert j(Q("nearest", text, "first"), "second") == "wrong"
    assert j(Q("nearest", text, "first"), "The door") == "right"
    assert j(Q("nearest", text, "second"), "the sign at (4,7)") == "right"
    assert j(Q("nearest", text, "first"), "first, no, second") == "ambiguous"
    assert j(Q("steps_to_blocked", "", "3"), "3 steps, at (6,25)") == "right"
    assert j(Q("steps_to_blocked", "", "3"), "three") == "right"
    assert j(Q("steps_to_blocked", "", "3"), "2 or 3") == "ambiguous"
    assert j(Q("where_is", "", "6,3"), "(6,3) or (3,6)") == "ambiguous"
    assert j(Q("where_is", "", "6,3"), "I cannot tell") == "ambiguous"
    assert j(Q("what_at", "", "open"), "open ground or tall grass") == "ambiguous"
    assert j(Q("what_at", "", "look-at"), "look-at") == "right"
    assert j(Q("what_at", "", "look-at"), "Blocked (?)") == "right"
    assert j(Q("what_at", "", "blocked"), "look-at") == "wrong"
    assert j(Q("what_at", "", "door"), "a sign") == "wrong"
    assert j(Q("is_open", "", "no"), "yes or no") == "ambiguous"
    assert j(Q("straight_clear", "", "yes"), "Yes.") == "right"
    for q in (Q("first_step", "", "down|left"), Q("which_side", "", "south,east"), Q("where_is", "", "6,3"),
              Q("nearest", text, "second"), Q("what_at", "", "spiky-haired boy")):
        assert j(q, probe.right_reply(q)) == "right", q


def test_wilson_and_sign_test():
    lo, hi = probe.wilson(5, 10)
    assert round(lo, 3) == 0.237 and round(hi, 3) == 0.763
    assert probe.wilson(0, 10)[0] == 0 and round(probe.wilson(0, 10)[1], 3) == 0.278
    assert probe.wilson(0, 0) == (0.0, 0.0)
    assert probe.sign_test(0, 5) == 0.0625 and probe.sign_test(3, 3) == 1.0 and probe.sign_test(0, 0) == 1.0


# --- the probe end to end, with a scripted stand-in client -------------------------------------

class Scripted:
    """Answers right from a table of (player, question) -> reply, or always ``fixed``; records calls."""

    def __init__(self, answers=None, fixed=None, fail=False):
        self.answers, self.fixed, self.fail, self.calls = answers or {}, fixed, fail, []

    def complete(self, messages, *, seed, **options):
        from harness.core.model_client import ModelError
        user = messages[-1]["content"]
        self.calls.append((user, seed, options))
        if self.fail:
            raise ModelError("connection", "refused")
        if self.fixed is not None:
            text = self.fixed
        else:
            where = re.search(r"You are @ at x=-?\d+, y=-?\d+", user).group(0)
            text = self.answers[(where, user.rsplit("Question: ", 1)[1])]
        return type("R", (), {"text": text, "prompt_tokens": len(user) // 3, "latency_s": 0.01})()


def _answers(maps, n, seed=0):
    out = {}
    for state, tm in maps.items():
        for q in probe.make_questions(tm, n, random.Random(f"{seed}:{state}")):
            out[(f"You are @ at x={tm.player[0]}, y={tm.player[1]}", q.text)] = probe.right_reply(q)
    return out


def test_probe_runs_every_style_end_to_end():
    maps = {name: _replay(name)[0] for name in ("lab_after_rival", "pallet_town")}
    client = Scripted(_answers(maps, 4))
    report = probe.run_probe(client, maps, list(tmod.STYLES), 4, options={"thinking": "off", "max_tokens": 64})
    per_style = len(report.results) // len(tmod.STYLES)
    assert per_style > 30 and len(report.results) == per_style * len(tmod.STYLES)
    assert all(r.verdict == "right" for r in report.results), [(r.question, r.reply) for r in report.results
                                                               if r.verdict != "right"]
    assert {c[2]["thinking"] for c in client.calls} == {"off"}
    for state, tm in maps.items():                    # each style's prompt holds that style's map
        for style in tmod.STYLES:
            text = render(tm, style=style)
            assert any(c[0].startswith(text + "\n\nQuestion: ") for c in client.calls), (state, style)
    table = probe.format_table(report)
    for style in tmod.STYLES:
        row = next(line for line in table.splitlines() if line.startswith(style + " "))
        assert f"{per_style}/{per_style}" in row and "100% [" in row
        if style != "spans":
            assert "+0 -0 p=1" in row
    data = probe.to_json(report, {"n": 4})
    assert len(data["results"]) == len(report.results) and len(data["maps"]) == 2 * len(tmod.STYLES)
    first = data["results"][0]
    assert set(first) >= {"state", "style", "kind", "text", "answer", "prompt", "prompt_tokens", "reply", "verdict"}
    json.dumps(data)


def test_probe_counts_ambiguous_and_stops_on_server_failures():
    maps = {"pallet_town": _replay("pallet_town")[0]}
    report = probe.run_probe(Scripted(fixed="yes or no, up or down"), maps, ["spans", "sparse"], 2)
    assert report.results and not any(r.right for r in report.results)
    assert sum(r.verdict == "ambiguous" for r in report.results) > len(report.results) // 2
    table = probe.format_table(report)
    assert re.search(r"^spans .* 0%", table, re.M)
    report = probe.run_probe(Scripted(fail=True), maps, ["spans", "sparse"], 3)
    assert report.aborted and len(report.results) == probe.MAX_ERRORS
    assert all(r.verdict == "error" for r in report.results)
    assert "STOPPED EARLY" in probe.format_table(report)


def test_probe_command_line_with_a_scripted_client(monkeypatch, tmp_path, capsys):
    from harness.core import model_client

    maps = {"lab": _replay("lab_after_rival")[0], "pallet_town": _replay("pallet_town")[0]}
    clients = []

    def make(config):
        clients.append(Scripted({**_answers(maps, 1), **_answers(maps, 2)}))
        return clients[-1]

    monkeypatch.setattr(probe, "load_maps", lambda rom, names=None: {k: maps[k] for k in names})
    monkeypatch.setattr(model_client, "ModelClient", make)
    out = tmp_path / "probe.json"
    code = probe.main([str(ROOT / "configs" / "example.toml"), "--style", "spans,sparse,rays", "--states",
                       "lab,pallet_town", "--n", "2", "--json", str(out), "--rom", "unused"])
    assert code == 0
    printed = capsys.readouterr().out
    assert "  rays     pallet_town" in printed and "share [95% CI]" in printed
    data = json.loads(out.read_text())
    assert data["meta"]["thinking"] == "off" and data["meta"]["styles"] == ["spans", "sparse", "rays"]
    assert all(r["verdict"] == "right" for r in data["results"])
    assert {tuple(sorted(c[2].items())) for c in clients[0].calls} == {(("max_tokens", 64), ("thinking", "off"))}
    probe.main([str(ROOT / "configs" / "example.toml"), "--style", "cells", "--states", "lab", "--n", "1",
                "--thinking", "config", "--rom", "unused"])
    assert {tuple(c[2]) for c in clients[1].calls} == {("max_tokens",)}      # the config's own thinking
    assert probe.main(["--dry-run", "--style", "all", "--states", "lab", "--rom", "unused"]) == 0
    assert "about" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        probe.main(["--dry-run", "--style", "grid,maze", "--rom", "unused"])
