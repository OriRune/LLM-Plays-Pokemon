"""The tips panel of the watch window (WP8.29): T lists every tip with its state; A, E, Space, Delete and the
library (L) each write one operator command; the panel's drawn text. Off-screen only (SDL's dummy driver)."""
from __future__ import annotations

import json
import os

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
pygame = pytest.importorskip("pygame")

from harness.core.tips import Tip, TipBook, operator_tip  # noqa: E402
from harness.live.render import HELP_LINES, MIN_SIZE, WINDOW_SIZE, TipsPanelView  # noqa: E402
from harness.live.window import TIPS_DIR, plain_form_of, tip_head  # noqa: E402
from tests.test_live_layout import draw  # noqa: E402
from tests.test_live_operator import console, key, sent, type_text  # noqa: E402

MOON = "Mt. Moon, the way through: take the ladder at (5,10)."
CTRL = pygame.KMOD_LCTRL


@pytest.fixture(scope="module", autouse=True)
def _pygame():
    pygame.display.init()
    pygame.font.init()
    yield


def book_listing(location="Mt. Moon - 1F"):
    """A book as the loop sends it: a config tip, a config tip turned off, an operator tip scoped and timed."""
    book = TipBook(["Heal at a Pokémon Center.", "Second config tip."], config_on=True)
    book.set_on(2, False)
    e = book.add(Tip(MOON, ("Mt. Moon", "Route 4"), 50, "operator", 12))
    e.shown = 8
    return book.listing(location)


def with_tips(tmp_path, listing=None):
    window, op = console(tmp_path)
    window.state.apply("tips", {"turn": 30, "tips": book_listing() if listing is None else listing}, 1.0)
    return window, op


def panel_text(window, width=900) -> list[str]:
    view = window._tips_view()
    assert isinstance(view, TipsPanelView)
    lines, _ = window.painter.tips_lines(view, width)
    return [view.title, view.help] + [line.text for line in lines]


def test_t_opens_the_panel_listing_every_tip_with_its_state(tmp_path):
    window, op = with_tips(tmp_path)
    key(window, pygame.K_t)
    assert window.tips_panel is not None
    text = panel_text(window, 2000)
    assert text[0] == "Tips: 3, 2 shown in this turn's prompt"
    assert "> #1 · ON · shown now · config · everywhere · until removed" in text
    assert "    Heal at a Pokémon Center." in text
    assert "  #2 · OFF · config · everywhere · until removed" in text
    assert "  #3 · ON · shown now · operator · places: Mt. Moon, Route 4 · 42 of 50 turns left" in text
    assert f"    {MOON}" in text
    window.state.apply("tips", {"turn": 31, "tips": book_listing("Pewter City")}, 2.0)
    assert "  #3 · ON · not shown here · operator · places: Mt. Moon, Route 4 · 42 of 50 turns left" in panel_text(window, 2000)
    for size in (WINDOW_SIZE, MIN_SIZE, (1920, 1080)):
        draw(window, size)  # drawn over the window at any size
    key(window, pygame.K_t)
    assert window.tips_panel is None and sent(op) == []


def test_the_panel_is_empty_with_a_line_saying_how_to_add_one_and_t_does_nothing_after_the_run(tmp_path):
    window, op = console(tmp_path)
    key(window, pygame.K_t)
    assert "(no tips: A adds one, L picks one from the library)" in panel_text(window)
    draw(window)
    key(window, pygame.K_ESCAPE)
    assert window.tips_panel is None
    window.state.ended = "the run is over"
    key(window, pygame.K_t)
    assert window.tips_panel is None


def test_a_adds_a_tip_with_places_and_turns(tmp_path):
    window, op = with_tips(tmp_path)
    key(window, pygame.K_t)
    key(window, pygame.K_a)
    assert window.editor is not None and window.editor.kind == "tip" and window.editor.text == "\nplaces: \nturns: "
    type_text(window, "Go north.")
    key(window, pygame.K_DOWN)
    key(window, pygame.K_END)
    type_text(window, "Route 2, Route 22")
    key(window, pygame.K_DOWN)
    key(window, pygame.K_END)
    type_text(window, "5")
    draw(window)  # the editor over the panel
    key(window, pygame.K_RETURN, mod=CTRL)
    [(kind, text)] = sent(op)
    assert kind == "tip" and json.loads(text) == {"text": "Go north.", "places": ["Route 2", "Route 22"], "turns": 5}
    assert window.editor is None and window.tips_panel is not None   # back at the panel
    assert "tip sent" in window.state.save_notice


def test_a_tip_the_loop_would_refuse_stays_in_the_editor_with_the_reason(tmp_path):
    window, op = with_tips(tmp_path)
    key(window, pygame.K_t)
    key(window, pygame.K_a)
    key(window, pygame.K_s, "s", CTRL)
    assert sent(op) == [] and window.editor is not None
    assert window.editor.view([]).result == ["not sent: text: must not be empty"]
    draw(window)
    key(window, pygame.K_ESCAPE)   # Esc closes the editor, not the panel
    assert window.editor is None and window.tips_panel is not None


def test_e_edits_the_chosen_tip_prefilled_with_what_it_is_now(tmp_path):
    window, op = with_tips(tmp_path)
    key(window, pygame.K_t)
    key(window, pygame.K_DOWN)
    key(window, pygame.K_DOWN)
    key(window, pygame.K_DOWN)   # stays on the last
    key(window, pygame.K_e)
    editor = window.editor
    assert editor.kind == "tip_edit" and editor.target == 3 and editor.title.startswith("Edit tip #3")
    assert editor.text == f"{MOON}\nplaces: Mt. Moon, Route 4\nturns: 42"   # the turns it has left
    key(window, pygame.K_END)
    type_text(window, " Hurry.")
    key(window, pygame.K_RETURN, mod=CTRL)
    [(kind, text)] = sent(op)
    ident, payload = text.split("\n", 1)
    assert kind == "tip_edit" and ident == "3"
    assert json.loads(payload) == {"text": MOON + " Hurry.", "places": ["Mt. Moon", "Route 4"], "turns": 42}
    key(window, pygame.K_UP)
    key(window, pygame.K_RETURN)   # Enter edits too
    assert window.editor.kind == "tip_edit" and window.editor.target == 2


def test_space_turns_a_tip_off_or_on_and_delete_removes_it(tmp_path):
    window, op = with_tips(tmp_path)
    key(window, pygame.K_t)
    key(window, pygame.K_SPACE)
    key(window, pygame.K_DOWN)
    key(window, pygame.K_SPACE)
    key(window, pygame.K_DOWN)
    key(window, pygame.K_DELETE)
    assert sent(op) == [("tip_off", "1"), ("tip_on", "2"), ("tip_remove", "3")]
    assert "removed" in window.state.save_notice and window.tips_panel is not None
    # the loop's answer replaces the list (an operator event carrying the tips)
    window.state.apply("operator", {"turn": 31, "kind": "tip_remove", "text": "3", "result": ["removed #3"],
                                    "refused": None, "tips": book_listing()[:2]}, 3.0)
    assert len(window.state.tips) == 2 and window.tips_panel.selected == 2
    assert panel_text(window)[0] == "Tips: 2, 1 shown in this turn's prompt"
    draw(window)


def test_the_library_lists_ready_tips_and_adds_one_or_opens_it_in_the_editor(tmp_path):
    window, op = with_tips(tmp_path)
    lib = tmp_path / "lib"
    lib.mkdir()
    (lib / "a.toml").write_text('name = "Moon"\ntext = "Take the ladder."\nplaces = ["Mt. Moon"]\n', encoding="utf-8")
    (lib / "b.toml").write_text('name = "Catch"\ntext = "Throw a ball."\nturns = 20\n', encoding="utf-8")
    (lib / "c.toml").write_text('text = 3\n', encoding="utf-8")
    window.tips_dir = lib
    key(window, pygame.K_t)
    key(window, pygame.K_l)
    text = panel_text(window, 2000)
    assert text[0] == "Tip library (lib/): 2 ready tips"
    assert "> Moon · (a.toml) · places: Mt. Moon" in text and "  Catch · (b.toml) · everywhere · for 20 turns" in text
    assert any(line.startswith("not read: c.toml") for line in text)
    draw(window)
    key(window, pygame.K_DOWN)
    key(window, pygame.K_RETURN)
    assert sent(op) == [("tip", json.dumps({"text": "Throw a ball.", "turns": 20}))]
    assert window.tips_panel.library is None   # back at the list
    key(window, pygame.K_l)
    key(window, pygame.K_e)
    assert window.editor.kind == "tip" and window.editor.text == "Take the ladder.\nplaces: Mt. Moon\nturns: "
    key(window, pygame.K_ESCAPE)
    key(window, pygame.K_l)
    key(window, pygame.K_ESCAPE)   # Esc leaves the library, then the panel
    assert window.tips_panel is not None and window.tips_panel.library is None
    key(window, pygame.K_ESCAPE)
    assert window.tips_panel is None and sent(op) == []


def test_the_window_offers_the_projects_tip_library(tmp_path):
    window, _ = console(tmp_path)
    assert window.tips_dir == TIPS_DIR and TIPS_DIR.name == "tips" and (TIPS_DIR / "catch.toml").is_file()
    key(window, pygame.K_t)
    key(window, pygame.K_l)
    assert {item.name for item in window.tips_panel.library} == {"Mt. Moon route", "Catch a wild Pokémon", "Swap training"}


def test_while_the_panel_is_open_keys_are_its_own(tmp_path):
    window, op = with_tips(tmp_path)
    key(window, pygame.K_t)
    for k in (pygame.K_g, pygame.K_h, pygame.K_n, pygame.K_F2, pygame.K_c):
        key(window, k)
    assert window.editor is None and sent(op) == [] and not window.state.control


def test_the_state_follows_the_loops_tips_and_a_new_trial_clears_them(tmp_path):
    window, _ = console(tmp_path)
    window.state.apply("turn_start", {"turn": 5, "tips": book_listing()}, 1.0)
    assert [t["id"] for t in window.state.tips] == [1, 2, 3]
    window.state.apply("operator", {"turn": 6, "kind": "tip_off", "text": "9", "result": [], "refused": "no tip #9",
                                    "tips": []}, 2.0)
    assert len(window.state.tips) == 3   # a refusal changes nothing
    window.state.apply("tips", {"turn": 7, "tips": book_listing()[:1], "note": "tip ended: #3"}, 3.0)
    assert len(window.state.tips) == 1 and window.state.save_notice == "tip ended: #3"
    window.state.apply("trial_start", {"trial": 2, "scenario": "x", "budget_turns": 9}, 4.0)
    assert window.state.tips == []


def test_the_f1_help_names_the_tips_panel():
    assert any(line.startswith("T ") and "tips" in line for line in HELP_LINES)


def test_heads_and_forms_from_a_listing():
    [config, off, op] = book_listing()
    assert tip_head(off) == "#2 · OFF · config · everywhere · until removed"
    assert operator_tip(plain_form_of(op), 1) == Tip(MOON, ("Mt. Moon", "Route 4"), 42, "operator", 1)
    assert plain_form_of(config) == "Heal at a Pokémon Center.\nplaces: \nturns: "
