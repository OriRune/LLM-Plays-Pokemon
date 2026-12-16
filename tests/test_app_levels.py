"""The app's three help levels and the folder of start states (WP8.63)."""
from __future__ import annotations

from pathlib import Path

import pytest

from harness.app.levels import DEFAULT, FOLDER, GETS, LEVELS, RANK, STEP_NAMES, STEPS, level, level_table
from harness.core.config import OPT_IN_SWITCHES, load_config, parse_config, to_toml
from harness.gen3.scenarios import find_scenario, scenario_table

ROOT = Path(__file__).resolve().parents[1]
OPERATOR_ONLY = ("tips",)
"""Switches that show what the person running the game writes: never on by themselves."""


def switches(config):
    return {n for n in vars(config.help) if getattr(config.help, n) is True}


def test_each_level_loads_and_full_is_the_default():
    assert DEFAULT == "full" and [lv.key for lv in LEVELS] == ["full", "some", "own"]
    loaded = {lv.key: load_config(FOLDER / f"{lv.key}.toml") for lv in LEVELS}
    assert switches(loaded["own"]) < switches(loaded["some"]) | {"screenshot"}
    assert switches(loaded["own"]) == {"screenshot"}
    for config in loaded.values():
        assert config.model.outage_wait_s > 0 and not any(getattr(config.help, n) for n in OPERATOR_ONLY)
        assert config.prompt.tips == () and not config.help.character
    with pytest.raises(KeyError):
        level_table("everything")
    assert {rank for _, rank in GETS} == set(RANK.values())


def test_what_the_page_says_of_each_level():
    """The tested games: full help reached every step, some help three, on its own none; only "On its own" warns."""
    assert STEPS == len(STEP_NAMES) == 8
    assert [(lv.key, lv.reached, lv.turns) for lv in LEVELS] == [("full", 8, 500), ("some", 3, 200), ("own", 0, 200)]
    assert [lv.key for lv in LEVELS if lv.warning] == ["own"]
    assert all(lv.for_what and lv.about and lv.result for lv in LEVELS)
    assert level("full").for_what.startswith("What our long games use")


def test_full_help_is_what_the_long_games_play_with():
    full = switches(load_config(FOLDER / "full.toml"))
    for name in ("long_strata_qwen4_moon_menu", "codex_luna_mem500", "small2_gemma12q4"):
        # less thinking on demand: the app plays with thinking off since Dec 15, 2026 (its first game)
        assert switches(load_config(ROOT / "configs" / f"{name}.toml")) - {"tips", "thinking_on_demand"} == full
    assert "thinking_on_demand" not in full
    model = load_config(FOLDER / "full.toml").model
    assert (model.thinking, model.thinking_max_tokens, model.thinking_reflections) == ("off", 0, "none")
    assert full & OPT_IN_SWITCHES  # they are named one by one, so a change of a preset cannot move them


def test_the_other_two_are_the_arms_their_results_came_from():
    for key, name in (("some", "openrouter_haiku55_baseline"), ("own", "openrouter_haiku55_pixels")):
        assert switches(load_config(FOLDER / f"{key}.toml")) == switches(load_config(ROOT / "configs" / f"{name}.toml"))


def test_states_come_from_the_folder_the_config_names(tmp_path):
    plain = parse_config({}, base_dir=tmp_path)
    assert plain.run.states_dir == "" and "states_dir" not in to_toml(plain)
    (tmp_path / "mine").mkdir()
    (tmp_path / "mine" / "s1_bedroom.state").write_bytes(b"x")
    config = parse_config({"run": {"states_dir": "mine"}}, base_dir=tmp_path)
    assert config.run.states_dir == str(tmp_path / "mine")
    table = scenario_table("firered", config.run.states_dir)
    assert set(table) == {"s1_leave_home", "open_run"}  # only what is there, and no bench
    assert table["open_run"].state_path == tmp_path / "mine" / "s1_bedroom.state"
    assert find_scenario("new_game_run").state_path.name == "s0_new_game.state"
    assert find_scenario("new_game_run").pass_milestone is None and find_scenario("open").name == "open_run"
