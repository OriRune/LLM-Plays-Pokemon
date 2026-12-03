"""Tips from the person running the game (WP5.5): the ``tips`` switch and ``prompt.tips``."""
import json

import pytest

from harness.core.config import (
    HELP_SWITCHES, OPT_IN_SWITCHES, PRESETS, Config, ConfigError, HelpConfig, PromptConfig, apply_overrides,
    load_config, parse_config, write_config,
)
from harness.core.loop import run_trial
from harness.core.memory import KnowledgeBase
from harness.core.prompt import TIPS_TITLE, ReflectionReason, build_reflection_prompt
from harness.core.runlog import read_trial

from test_loop import RIGHT, setup
from test_prompt import ADAPTER_TEXT, build, check_snapshot, observation

TIPS = ("When your Pokémon's HP is low, go to a Pokémon Center and talk to the nurse at the counter: she heals your "
        "whole party for free.", "Second tip, on its own line.")


def tips_config(preset="full", **switches) -> Config:
    return Config(help=HelpConfig(preset=preset, tips=True, **switches), prompt=PromptConfig(tips=TIPS))


# ---- config ------------------------------------------------------------------------


def test_tips_is_an_opt_in_switch_in_no_preset():
    assert "tips" in HELP_SWITCHES and "tips" in OPT_IN_SWITCHES
    assert not any(values["tips"] for values in PRESETS.values())
    assert PromptConfig().tips == ()


def test_the_switch_needs_tips_and_tips_need_the_switch():
    with pytest.raises(ConfigError, match="prompt.tips is empty"):
        parse_config({"help": {"tips": True}})
    with pytest.raises(ConfigError, match="help.tips is off"):
        parse_config({"prompt": {"tips": ["A tip."]}})
    config = parse_config({"help": {"tips": True}, "prompt": {"tips": [" A tip. ", "Another."]}})
    assert config.help.tips and config.prompt.tips == ("A tip.", "Another.")


@pytest.mark.parametrize("bad", ["A tip.", [""], ["  "], [3], ["two\nlines"]])
def test_tips_must_be_a_list_of_one_line_strings(bad):
    with pytest.raises(ConfigError, match="prompt.tips"):
        parse_config({"help": {"tips": True}, "prompt": {"tips": bad}})


def test_tips_are_written_to_config_toml_and_read_back(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text('[help]\npreset = "full"\ntips = true\n\n[prompt]\ntips = ["Say \\"hi\\".", "Two."]\n',
                    encoding="utf-8")
    first = load_config(path)
    write_config(first, tmp_path / "out.toml")
    text = (tmp_path / "out.toml").read_text(encoding="utf-8")
    assert 'tips = ["Say \\"hi\\".", "Two."]' in text and "tips = true" in text
    assert load_config(tmp_path / "out.toml") == first
    plain = load_config(_write(tmp_path, '[help]\npreset = "full"\n'))
    write_config(plain, tmp_path / "plain.toml")
    assert "\ntips = []\n" in (tmp_path / "plain.toml").read_text(encoding="utf-8")
    assert load_config(tmp_path / "plain.toml") == plain


def _write(tmp_path, text):
    p = tmp_path / "plain_in.toml"
    p.write_text(text, encoding="utf-8")
    return p


def test_a_preset_override_that_drops_the_switch_is_refused():
    config = tips_config()
    with pytest.raises(ConfigError, match="help.tips is off"):
        apply_overrides(config, {"help.preset": "baseline"})
    assert apply_overrides(config, {"help.preset": "baseline", "help.tips": True}).prompt.tips == TIPS


# ---- prompt --------------------------------------------------------------------------


def test_snapshot_with_and_without_tips(tmp_path):
    plain = build(Config(help=HelpConfig(preset="full")), tmp_path)
    with_tips = build(tips_config(), tmp_path)
    check_snapshot("tips_full", with_tips.text)
    section = dict(with_tips.sections)["tips"]
    assert section == f"## {TIPS_TITLE}\n- {TIPS[0]}\n- {TIPS[1]}"
    # The tips are first in the user message, and nothing else differs.
    names = [n for n, _ in with_tips.sections]
    assert names[1] == "tips" and [n for n in names if n != "tips"] == [n for n, _ in plain.sections]
    assert with_tips.text.replace(section + "\n\n", "") == plain.text
    assert "tips" not in dict(plain.sections) and TIPS_TITLE not in plain.text


def test_tips_come_before_the_goals_and_every_turn_the_same(tmp_path):
    config = tips_config(notes=False, knowledge_base=True)
    kb = KnowledgeBase()
    kb.apply(["Find the nurse"], [], 1)
    a = build(config, tmp_path, knowledge=kb, turn=5)
    b = build(config, tmp_path, knowledge=kb, turn=6, observation=observation(facts_text="other facts"))
    assert a.text.index(TIPS_TITLE) < a.text.index("## Your goals") < a.text.index("## Recent turns")
    assert dict(a.sections)["tips"] == dict(b.sections)["tips"]


def test_tips_are_in_the_reflection_too(tmp_path):
    config = tips_config(notes=False, knowledge_base=True, reflection=True)
    kb = KnowledgeBase()
    kb.apply(["Find the nurse"], [], 1)
    p = build_reflection_prompt(config, ADAPTER_TEXT, observation(), kb, [], ReflectionReason("a battle ended"), turn=9)
    text = p.messages[1]["content"][0]["text"]
    assert f"## {TIPS_TITLE}\n- {TIPS[0]}" in text and text.index(TIPS_TITLE) < text.index("## Your goals")
    off = build_reflection_prompt(Config(help=HelpConfig(preset="full", notes=False, knowledge_base=True, reflection=True)),
                                  ADAPTER_TEXT, observation(), kb, [], ReflectionReason("a battle ended"), turn=9)
    assert TIPS_TITLE not in off.messages[1]["content"][0]["text"]


# ---- loop: every turn, never assisted ------------------------------------------------------------


def test_tips_reach_every_prompt_and_do_not_mark_the_trial_assisted(tmp_path):
    config, game, model, trial, scenario = setup(
        tmp_path, [RIGHT], budget=5, pass_milestone=None,
        overrides={"help": {"tips": True}, "prompt": {"tips": list(TIPS), "hint_turns": 1}})
    run_trial(config, game, model, trial, scenario, seed=11, idle_frames=0, sleep=lambda s: None)
    assert len(model.calls) == 5
    for call in model.calls:
        assert TIPS[0] in json.dumps(call["messages"], ensure_ascii=False)
    data = read_trial(trial.turns_path.parent)
    assert data.trial["assisted"] is False and data.trial["intervention_count"] == 0
    assert all(r.intervention is None for r in data.records)
    assert TIPS[1] in data.records[-1].prompt
    assert 'tips = ["When your' in (trial.turns_path.parent.parent / "config.toml").read_text(encoding="utf-8")
