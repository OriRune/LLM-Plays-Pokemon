"""WP8.51: ``battle_record`` is on by default (the user's decision of Dec 7, 2026).

It is in no preset and left ``OPT_IN_SWITCHES``: a config that does not name it gets it on exactly when
``ram_facts`` and ``knowledge_base`` are on; off with no error when one is off; ``battle_record = false`` keeps it
off; only an explicit ``true`` without its needs is an error; every written ``config.toml`` records the resolved
value. The configs that were run or benched without the switch name it ``false`` (the digest of a bench config is
its file's bytes, so the pin is what keeps an arm what it was); ``kb_*``, ``ladder_*``, ``long_*``, ``parcel*``
and ``character_*`` follow the default, as ``menu_choice``'s precedent had it (the ladder and ``kb_full_*``).
"""
from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

from harness.core.config import (HELP_SWITCHES, NEEDS_DEFAULT_SWITCHES, OPT_IN_SWITCHES, PRESETS, ConfigError,
                                 HelpConfig, apply_overrides, load_config, parse_config, to_toml, write_config)
from harness.core.switch_info import SWITCH_INFO, switch_rows

CONFIGS = Path(__file__).resolve().parent.parent / "configs"

#: Configs that follow the default (not pinned), by file name prefix.
FOLLOWS = ("kb_", "ladder_", "small2_", "big3_", "mid4_", "small3_", "long_", "parcel", "character_", "example", "baseline", "codex_", "teamdiv_")
#: Configs whose results exist under the switch off; they say so.
PINNED = ("bench_", "openrouter_")
#: The one config that turns it on by name for its own arm.
NAMES_TRUE = {"bench_strata_qwen4_mem_battlerecord.toml", "bench_strata_qwen4_mem_battlerecord_goaltie.toml",
              "bench_strata_qwen4_mem_battlerecord_catchfacts.toml"}


def test_it_is_not_opt_in_and_in_no_preset():
    assert "battle_record" in HELP_SWITCHES and "battle_record" not in OPT_IN_SWITCHES
    assert NEEDS_DEFAULT_SWITCHES == {"battle_record"}
    assert not any(values["battle_record"] for values in PRESETS.values())
    assert SWITCH_INFO["battle_record"].needs == ("ram_facts", "knowledge_base")
    assert not SWITCH_INFO["battle_record"].strong
    row = next(r for r in switch_rows() if r["name"] == "battle_record")
    assert row["opt_in"] is False and row["presets"] == []
    assert "default" in row["meaning"]


@pytest.mark.parametrize("preset", ["baseline", "full", "text_only"])
def test_on_when_its_needs_are_on(preset):
    h = HelpConfig(preset=preset, notes=False, knowledge_base=True)
    assert h.battle_record is True
    assert "battle_record" in {n for n, v in h.switches().items() if v}


@pytest.mark.parametrize("preset", ["baseline", "full", "text_only"])
def test_off_without_knowledge_base_and_no_error(preset):
    assert HelpConfig(preset=preset).battle_record is False


def test_off_without_ram_facts_and_no_error():
    h = HelpConfig(preset="full", notes=False, knowledge_base=True, ram_facts=False, screenshot=True)
    assert h.battle_record is False


def test_pixels_only_is_off():
    assert HelpConfig(preset="pixels_only").battle_record is False


def test_explicit_false_keeps_it_off():
    h = HelpConfig(preset="full", notes=False, knowledge_base=True, battle_record=False)
    assert h.battle_record is False and h.knowledge_base


def test_explicit_true_without_knowledge_base_is_an_error():
    with pytest.raises(ConfigError, match="battle_record needs help.ram_facts and help.knowledge_base"):
        HelpConfig(preset="full", battle_record=True)
    with pytest.raises(ConfigError, match="help.battle_record"):
        HelpConfig(preset="full", notes=False, knowledge_base=True, ram_facts=False, screenshot=True,
                   battle_record=True)


def test_explicit_true_with_its_needs_is_on():
    assert HelpConfig(preset="full", notes=False, knowledge_base=True, battle_record=True).battle_record is True


@pytest.mark.parametrize("toml, expected", [
    ('[help]\npreset = "full"\nnotes = false\nknowledge_base = true\n', True),
    ('[help]\npreset = "full"\nnotes = false\nknowledge_base = true\nbattle_record = false\n', False),
    ('[help]\npreset = "full"\n', False),
])
def test_the_written_config_records_the_resolved_value(tmp_path, toml, expected):
    cfg = parse_config(tomllib.loads(toml))
    assert cfg.help.battle_record is expected
    word = "true" if expected else "false"
    path = tmp_path / "config.toml"
    write_config(cfg, path)
    assert re.search(rf"^battle_record = {word}\b", path.read_text(encoding="utf-8"), re.M)
    assert re.search(rf"^battle_record = {word}\b", to_toml(cfg), re.M)
    assert load_config(path).help.battle_record is expected


def test_an_override_turning_knowledge_base_on_brings_it():
    base = parse_config({})
    cfg = apply_overrides(base, {"help.preset": "full", "help.notes": False, "help.knowledge_base": True})
    assert cfg.help.battle_record is True
    cfg = apply_overrides(base, {"help.preset": "full", "help.notes": False, "help.knowledge_base": True,
                                 "help.battle_record": False})
    assert cfg.help.battle_record is False


def _help_section(text: str) -> str:
    m = re.search(r"^\[help\]\n(.*?)(?=^\[|\Z)", text, re.M | re.S)
    return m.group(1) if m else ""


def _kb_configs():
    out = []
    for path in sorted(CONFIGS.glob("*.toml")):
        section = _help_section(path.read_text(encoding="utf-8"))
        if re.search(r"^knowledge_base\s*=\s*true", section, re.M):
            out.append((path, section))
    return out


def test_every_config_that_turns_knowledge_base_on_is_pinned_or_follows_the_default():
    followers = []
    for path, section in _kb_configs():
        names = re.search(r"^battle_record\s*=\s*(true|false)", section, re.M)
        if path.name in NAMES_TRUE:
            assert names and names.group(1) == "true", path.name
        elif path.name.startswith(PINNED):
            assert names and names.group(1) == "false", f"{path.name} must pin battle_record = false"
        else:
            assert path.name.startswith(FOLLOWS), f"{path.name}: neither pinned nor a known follower"
            assert not names, f"{path.name} follows the default, so it does not name battle_record"
            followers.append(path.name)
    assert followers      # the rule is not vacuous


def test_the_pinned_configs_resolve_off_and_the_followers_on():
    for path, _ in _kb_configs():
        cfg = load_config(path)
        if path.name in NAMES_TRUE:
            assert cfg.help.battle_record is True
        elif path.name.startswith(PINNED):
            assert cfg.help.battle_record is False, path.name
        elif cfg.help.ram_facts:
            assert cfg.help.battle_record is True, path.name


def test_the_base_arm_of_the_battle_record_bench_stays_a_base():
    base = load_config(CONFIGS / "bench_strata_qwen4_mem_base.toml")
    arm = load_config(CONFIGS / "bench_strata_qwen4_mem_battlerecord.toml")
    assert base.help.battle_record is False and arm.help.battle_record is True
    on = {n for n, v in arm.help.switches().items() if v} - {n for n, v in base.help.switches().items() if v}
    assert on == {"battle_record"}


def test_all_committed_configs_still_load():
    for path in sorted(CONFIGS.glob("*.toml")):
        load_config(path)
