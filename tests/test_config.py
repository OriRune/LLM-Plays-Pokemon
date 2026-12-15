"""Config: presets, overrides, strictness, round trip, path resolution."""
from pathlib import Path

import pytest

from harness.core.config import (
    HELP_SWITCHES,
    THINKING_STYLES,
    ModelConfig,
    apply_overrides,
    is_private_host,
    NEEDS_DEFAULT_SWITCHES,
    NOT_IMPLEMENTED_SWITCHES,
    OPT_IN_SWITCHES,
    PRESETS,
    Config,
    ConfigError,
    HelpConfig,
    load_config,
    parse_config,
    to_toml,
    write_config,
)

CONFIGS = Path(__file__).resolve().parent.parent / "configs"


def write(tmp_path: Path, text: str, name: str = "c.toml") -> Path:
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def test_switch_names_match_spec():
    assert set(HELP_SWITCHES) == {
        "screenshot", "ram_facts", "dialog_text", "action_feedback", "loop_detection", "notes",
        "auto_advance_text", "knowledge_base", "reflection", "commentary", "side_goals",
        "turn_summary", "notes_review", "grid_overlay", "tile_grid", "exploration_map", "pathfinder", "place_notes",
        "walk_around", "thinking_on_demand", "explore_target", "visit_record", "goal_check", "event_log",
        "asked_line", "goal_review", "menu_choice", "goal_ladder", "explore_action", "tips", "character", "naming",
        "goal_menu", "recap", "game_knowledge", "intent", "claim_check", "clues", "claim_test", "battle_record",
        "goal_tie",
        "journey",
        "catch_facts", "said_vs_pressed", "remedy_record",   # WP8.53 to WP8.55
        "matchup_record", "person_check", "progress_record", "local_ledger", "turn_action", "move_record",
        "obstacle_record", "obstacle_contrast",   # WP7.90
    }
    assert NOT_IMPLEMENTED_SWITCHES <= set(HELP_SWITCHES)


def test_baseline_preset(tmp_path):
    cfg = load_config(write(tmp_path, '[help]\npreset = "baseline"\n'))
    assert cfg.help.preset == "baseline"
    on = {k for k, v in cfg.help.switches().items() if v}
    assert on == {"screenshot", "ram_facts", "dialog_text", "action_feedback", "loop_detection", "notes",
                  "auto_advance_text"}
    assert cfg.help.overridden == ()


def test_default_help_is_baseline(tmp_path):
    assert load_config(write(tmp_path, "")).help == HelpConfig(preset="baseline")


def test_pixels_only_preset(tmp_path):
    cfg = load_config(write(tmp_path, '[help]\npreset = "pixels_only"\n'))
    assert cfg.help.preset == "pixels_only"
    assert cfg.help.screenshot is True
    assert not any(v for k, v in cfg.help.switches().items() if k != "screenshot")
    # History is not a switch: the model still gets its own last 10 action lists.
    assert not cfg.help.action_feedback
    assert cfg.prompt.history_length == 10


def test_full_preset_is_every_implemented_switch_and_loads(tmp_path):
    cfg = load_config(write(tmp_path, '[help]\npreset = "full"\n'))
    on = {k for k, v in cfg.help.switches().items() if v}
    # battle_record is in no preset: it follows its needs, and knowledge_base is off here (WP8.51)
    assert on == set(HELP_SWITCHES) - NOT_IMPLEMENTED_SWITCHES - OPT_IN_SWITCHES - NEEDS_DEFAULT_SWITCHES
    assert on == {"screenshot", "ram_facts", "dialog_text", "action_feedback", "loop_detection", "notes",
                  "auto_advance_text", "tile_grid", "exploration_map", "menu_choice"}
    assert cfg.help.overridden == ()
    assert "tile_grid" not in NOT_IMPLEMENTED_SWITCHES and "auto_advance_text" not in NOT_IMPLEMENTED_SWITCHES
    assert "exploration_map" not in NOT_IMPLEMENTED_SWITCHES


def test_text_only_preset_is_full_without_the_screenshot(tmp_path):
    cfg = load_config(write(tmp_path, '[help]\npreset = "text_only"\n'))
    assert cfg.help.screenshot is False and cfg.help.tile_grid and cfg.help.ram_facts and cfg.help.dialog_text
    assert cfg.help.exploration_map
    full = {**PRESETS["full"], "screenshot": False}
    assert PRESETS["text_only"] == full and cfg.help.overridden == ()


def test_baseline_differs_from_full_by_the_maps_and_the_menu_choice_and_from_text_only_by_screenshot_too():
    assert {k for k in HELP_SWITCHES if PRESETS["baseline"][k] != PRESETS["full"][k]} == {
        "tile_grid", "exploration_map", "menu_choice"}
    assert not PRESETS["baseline"]["exploration_map"] and not PRESETS["pixels_only"]["exploration_map"]
    assert {k for k in HELP_SWITCHES if PRESETS["full"][k] != PRESETS["text_only"][k]} == {"screenshot"}
    assert PRESETS["pixels_only"]["auto_advance_text"] is False


def test_turning_on_an_unbuilt_switch_on_full_names_it(tmp_path):
    with pytest.raises(ConfigError, match="help.grid_overlay") as exc:
        load_config(write(tmp_path, '[help]\npreset = "full"\ngrid_overlay = true\n'))
    assert "not implemented" in str(exc.value)


@pytest.mark.parametrize("extra", [
    "screenshot = false\nram_facts = false\ntile_grid = false",  # baseline minus all three
    "screenshot = false\nram_facts = false\ndialog_text = true",  # dialog alone is not a description
])
def test_a_config_with_nothing_to_show_the_game_is_rejected(tmp_path, extra):
    with pytest.raises(ConfigError, match="no description of the game") as exc:
        load_config(write(tmp_path, f'[help]\npreset = "baseline"\n{extra}\n'))
    assert "help.screenshot" in str(exc.value) and "help.tile_grid" in str(exc.value)


@pytest.mark.parametrize("keep", ["ram_facts", "tile_grid"])
def test_screenshot_off_is_allowed_when_facts_or_map_remain(tmp_path, keep):
    others = [n for n in ("ram_facts", "tile_grid") if n != keep]
    cfg = load_config(write(tmp_path, f'[help]\npreset = "pixels_only"\nscreenshot = false\n{keep} = true\n'))
    assert cfg.help.screenshot is False and getattr(cfg.help, keep) and not getattr(cfg.help, others[0])


def test_pixels_only_with_screenshot_off_is_rejected():
    with pytest.raises(ConfigError, match="no description of the game"):
        apply_overrides(parse_config({"help": {"preset": "pixels_only"}}), {"help.screenshot": False})


def test_override_on_top_of_preset(tmp_path):
    cfg = load_config(write(tmp_path, '[help]\npreset = "pixels_only"\nram_facts = true\n'))
    assert cfg.help.preset == "pixels_only"
    assert cfg.help.ram_facts is True
    assert cfg.help.screenshot is True
    assert cfg.help.notes is False
    assert cfg.help.overridden == ("ram_facts",)
    cfg = load_config(write(tmp_path, '[help]\npreset = "baseline"\nnotes = false\n', "d.toml"))
    assert cfg.help.notes is False and cfg.help.loop_detection is True


def test_every_preset_covers_every_switch():
    for name, values in PRESETS.items():
        assert list(values) == list(HELP_SWITCHES), name


def test_unknown_top_level_section(tmp_path):
    with pytest.raises(ConfigError, match="modle"):
        load_config(write(tmp_path, "[modle]\nname = 'x'\n"))


def test_unknown_key(tmp_path):
    with pytest.raises(ConfigError, match=r"model\.temprature"):
        load_config(write(tmp_path, "[model]\ntemprature = 0.1\n"))


def test_unknown_switch(tmp_path):
    with pytest.raises(ConfigError, match=r"help\.ram_fact\b") as exc:
        load_config(write(tmp_path, "[help]\nram_fact = true\n"))
    assert "ram_facts" in str(exc.value)  # suggests the right name


def test_unknown_preset(tmp_path):
    with pytest.raises(ConfigError, match=r"help\.preset"):
        load_config(write(tmp_path, '[help]\npreset = "everything"\n'))


@pytest.mark.parametrize("name", sorted(NOT_IMPLEMENTED_SWITCHES))
def test_unbuilt_switch_on_is_error_naming_it(tmp_path, name):
    with pytest.raises(ConfigError, match=name):
        load_config(write(tmp_path, f"[help]\n{name} = true\n"))


@pytest.mark.parametrize(
    "text, key",
    [
        ("[model]\ntemperature = 'hot'\n", "model.temperature"),
        ("[model]\nmax_tokens = 300.5\n", "model.max_tokens"),
        ("[model]\nmax_tokens = true\n", "model.max_tokens"),
        ("[model]\njson_schema = 1\n", "model.json_schema"),
        ("[help]\nnotes = 'yes'\n", "help.notes"),
        ("[prompt]\nhistory_length = '6'\n", "prompt.history_length"),
        ("[prompt]\nepisode_history_length = '20'\n", "prompt.episode_history_length"),
        ("[prompt]\nhistory_text_tokens = 8.5\n", "prompt.history_text_tokens"),
        ("[run]\nrom_path = 5\n", "run.rom_path"),
        ("[run]\ntrials = 2.0\n", "run.trials"),
        ("model = 3\n", "model"),
    ],
)
def test_type_errors(tmp_path, text, key):
    with pytest.raises(ConfigError, match=key.replace(".", r"\.")):
        load_config(write(tmp_path, text))


@pytest.mark.parametrize(
    "text, key",
    [
        ("[model]\ntemperature = -0.1\n", "model.temperature"),
        ("[model]\nmax_tokens = 0\n", "model.max_tokens"),
        ("[model]\nrequest_timeout_s = 0\n", "model.request_timeout_s"),
        ("[model]\nthinking = 'max'\n", "model.thinking"),
        ("[model]\nbase_url = 'localhost:8080'\n", "model.base_url"),
        ("[model]\nbase_url = 'https://api.example.com/v1'\n", "model.allow_remote_url"),
        ("[model]\nbase_url = 'http://8.8.8.8:8080/v1'\n", "model.base_url"),
        ("[model]\nbase_url = 'http://some-host:8080/v1'\n", "model.base_url"),
        ("[model]\nbase_url = 'http://127.0.0.1:99999/v1'\n", "model.base_url"),
        ("[model]\nbase_url = 'http://user:pw@127.0.0.1:8080/v1'\n", "model.base_url"),
        ("[model]\nthinking_style = 'effort'\n", "model.thinking_style"),
        ("[model]\nthinking_style = 'none'\nthinking = 'low'\n", "model.thinking"),
        ("[model]\napi_key_env = 'sk-abc-123'\n", "model.api_key_env"),
        ("[model]\napi_key_env = 'has space'\n", "model.api_key_env"),
        ("[model]\napi_key_env = 5\n", "model.api_key_env"),
        ("[model]\nconnection_retries = -1\n", "model.connection_retries"),
        ("[model]\nconnection_retries = 6\n", "model.connection_retries"),
        ("[model]\nconnection_retries = 1.5\n", "model.connection_retries"),
        ("[model]\nallow_remote_url = 'yes'\n", "model.allow_remote_url"),
        ("[model]\nstream = 1\n", "model.stream"),
        ("[model]\nstream = 'yes'\n", "model.stream"),
        ("[run]\nbase_seed = -1\n", "run.base_seed"),
        ("[prompt]\nupscale = 0\n", "prompt.upscale"),
        ("[prompt]\nhistory_length = 0\n", "prompt.history_length"),
        ("[prompt]\nepisode_history_length = 0\n", "prompt.episode_history_length"),
        ("[prompt]\nhistory_text_tokens = 0\n", "prompt.history_text_tokens"),
        ("[prompt]\nnotes_cap_tokens = -5\n", "prompt.notes_cap_tokens"),
        ("[stuck]\nlevel2_turns = -1\n", "stuck.level2_turns"),
        ("[stuck]\nlevel1_count = 11\n", "stuck.level1_count"),
        ("[stuck]\nlevel2_turns = 500\n", "stuck.level3_turns"),
        ("[stuck]\narea_turns = 0\n", "stuck.area_turns"),
        ("[stuck]\narea_turns = 2.5\n", "stuck.area_turns"),
        ("[stuck]\narea_min_new = 0\n", "stuck.area_min_new"),
        ("[stuck]\narea_turns = 3\narea_min_new = 4\n", "stuck.area_min_new"),
        ("[help]\npreset = \"baseline\"\nside_goals = true\n", "side_goals"),
        ("[run]\ntrials = 0\n", "run.trials"),
        ("[run]\nextra_trials_on_split = -1\n", "run.extra_trials_on_split"),
        ("[run]\nmax_idle_frames = -1\n", "run.max_idle_frames"),
        ("[run]\ncheckpoint_interval = 0\n", "run.checkpoint_interval"),
        ("[run]\nrom_path = ''\n", "run.rom_path"),
    ],
)
def test_range_errors(tmp_path, text, key):
    with pytest.raises(ConfigError, match=key.replace(".", r"\.")):
        load_config(write(tmp_path, text))


def test_integer_accepted_for_float(tmp_path):
    cfg = load_config(write(tmp_path, "[model]\ntemperature = 0\n"))
    assert cfg.model.temperature == 0.0 and isinstance(cfg.model.temperature, float)


def test_invalid_toml_and_missing_file(tmp_path):
    with pytest.raises(ConfigError, match="not valid TOML"):
        load_config(write(tmp_path, "[model\n"))
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "nope.toml")


def test_defaults_match_spec():
    cfg = Config()
    assert (cfg.prompt.episode_history_length, cfg.prompt.history_text_tokens) == (20, 80)
    assert cfg.model.max_tokens == 300
    assert (cfg.prompt.upscale, cfg.prompt.history_length, cfg.prompt.notes_cap_tokens) == (3, 10, 600)
    assert (cfg.stuck.level1_window, cfg.stuck.level1_count) == (10, 3)
    assert (cfg.stuck.level2_turns, cfg.stuck.level3_turns, cfg.stuck.level3_pauses) == (150, 500, False)
    assert cfg.stuck.area_turns == 12 and cfg.stuck.area_min_new == 2
    assert (cfg.run.trials, cfg.run.extra_trials_on_split) == (3, 2)
    assert (cfg.run.max_idle_frames, cfg.run.checkpoint_interval) == (600, 50)


def test_round_trip(tmp_path):
    src = write(
        tmp_path,
        """
[model]
base_url = "http://192.168.1.20:8000/v1"
name = "some \\"odd\\" model\\\\name"
temperature = 0.35
max_tokens = 123
thinking = "low"
request_timeout_s = 30
json_schema = true
thinking_style = "chat_template_kwargs"
api_key_env = "MY_MODEL_KEY"
connection_retries = 4
[help]
preset = "pixels_only"
ram_facts = true
[prompt]
upscale = 4
history_length = 3
notes_cap_tokens = 250
[stuck]
level1_window = 8
level1_count = 4
level2_turns = 99
level3_turns = 300
level3_pauses = true
[run]
scenario = "S2"
trials = 5
extra_trials_on_split = 0
max_idle_frames = 10
checkpoint_interval = 50
rom_path = "roms/My Game (v1.0).gba"
runs_dir = "out"
base_seed = 7
""",
    )
    first = load_config(src)
    out = tmp_path / "copy" / "config.toml"
    out.parent.mkdir()
    write_config(first, out, provenance={"mgba": "0.10.5"})
    assert load_config(out) == first
    text = out.read_text()
    assert "# mgba: 0.10.5" in text
    assert "preset = \"pixels_only\"" in text
    for name in HELP_SWITCHES:
        assert f"\n{name} = " in text  # every switch is recorded
    write_config(load_config(out), tmp_path / "again.toml", provenance={"mgba": "0.10.5"})
    assert (tmp_path / "again.toml").read_text() == text


def test_round_trip_defaults(tmp_path):
    first = load_config(write(tmp_path, ""))
    write_config(first, tmp_path / "o.toml")
    assert load_config(tmp_path / "o.toml") == first


def test_relative_paths_resolve_against_config_dir(tmp_path):
    sub = tmp_path / "conf dir"
    sub.mkdir()
    src = write(sub, '[run]\nrom_path = "../my roms/Pokemon Fire Red.gba"\nruns_dir = "runs"\n')
    cfg = load_config(src)
    assert cfg.run.rom_path == tmp_path / "my roms" / "Pokemon Fire Red.gba"
    assert cfg.run.runs_dir == sub / "runs"
    assert cfg.run.rom_path.is_absolute()


def test_default_paths_also_resolve(tmp_path):
    cfg = load_config(write(tmp_path, ""))
    assert cfg.run.rom_path == tmp_path / "Pokemon Fire Red.gba"
    assert cfg.run.runs_dir == tmp_path / "runs"


def test_absolute_path_kept(tmp_path):
    cfg = load_config(write(tmp_path, '[run]\nrom_path = "/abs/dir with space/a.gba"\n'))
    assert cfg.run.rom_path == Path("/abs/dir with space/a.gba")


def test_parse_config_uses_base_dir(tmp_path):
    cfg = parse_config({"run": {"rom_path": "x.gba"}}, base_dir=tmp_path)
    assert cfg.run.rom_path == tmp_path / "x.gba"


def test_direct_construction_is_validated():
    with pytest.raises(ConfigError, match="help.pathfinder needs"):
        HelpConfig(preset="pixels_only", pathfinder=True)
    assert HelpConfig(preset="pixels_only").screenshot is True
    assert HelpConfig(preset="pixels_only", notes=True).overridden == ("notes",)


def test_shipped_example_configs_load():
    example = load_config(CONFIGS / "example.toml")
    assert example == load_config(CONFIGS / "example.toml")
    assert example.help.preset == "baseline"
    assert example.help.overridden == ()
    assert example.run.rom_path == (CONFIGS.parent / "Pokemon Fire Red.gba")
    strata = load_config(CONFIGS / "baseline_strata.toml")
    assert strata.model.base_url == "http://127.0.0.1:8080/v1"
    assert strata.model.name.startswith("qwen3.8-flash-next")  # the exact quantisation tag changes
    assert (strata.model.thinking, strata.model.thinking_style, strata.model.json_schema) == (
        "off", "reasoning_effort", False)
    assert example.model.api_key_env == "" and example.model.allow_remote_url is False
    assert strata.help.preset == "baseline"


@pytest.mark.parametrize(
    "host, private",
    [
        ("127.0.0.1", True), ("127.8.8.8", True), ("::1", True), ("[::1]", True), ("localhost", True),
        ("LocalHost", True), ("10.1.2.3", True), ("172.16.0.5", True), ("172.31.255.1", True),
        ("192.168.0.9", True), ("169.254.1.1", True), ("100.101.102.103", True), ("fd00::5", True),
        ("::ffff:192.168.1.5", True), ("fe80::1%eth0", True),
        ("8.8.8.8", False), ("172.32.0.1", False), ("100.128.0.1", False), ("2606:4700::1", False),
        ("example.com", False), ("gpu-box", False), ("::ffff:8.8.8.8", False),
    ],
)
def test_private_host_rule(host, private):
    assert is_private_host(host) is private


def test_allow_remote_url_opens_the_rule():
    cfg = ModelConfig(base_url="https://api.example.com/v1", allow_remote_url=True)
    assert cfg.base_url == "https://api.example.com/v1"


def test_private_urls_are_accepted():
    for url in ("http://127.0.0.1:8080/v1", "http://localhost:11434/v1", "http://[::1]:8080/v1",
                "http://192.168.1.20/v1", "http://10.0.0.2:8000/v1/"):
        assert ModelConfig(base_url=url).base_url == url


def test_api_key_env_error_does_not_echo_the_value():
    with pytest.raises(ConfigError) as exc:
        ModelConfig(api_key_env="sk-secret-value")
    assert "sk-secret-value" not in str(exc.value)
    with pytest.raises(ConfigError) as exc:
        ModelConfig(base_url="http://user:hunter2@127.0.0.1:8080/v1")
    assert "hunter2" not in str(exc.value)


def test_model_defaults_for_new_keys():
    m = ModelConfig()
    assert (m.thinking_style, m.api_key_env, m.allow_remote_url, m.connection_retries) == (
        "reasoning_effort", "", False, 2)
    assert THINKING_STYLES == ("reasoning_effort", "chat_template_kwargs", "none")
    assert ModelConfig(thinking_style="none", thinking="off").thinking_style == "none"


def test_written_config_holds_the_env_var_name_only(tmp_path, monkeypatch):
    monkeypatch.setenv("MY_MODEL_KEY", "super-secret-key-value")
    cfg = parse_config({"model": {"api_key_env": "MY_MODEL_KEY"}})
    text = to_toml(cfg)
    assert 'api_key_env = "MY_MODEL_KEY"' in text
    assert "super-secret-key-value" not in text


# ---- apply_overrides --------------------------------------------------------


def test_apply_overrides_changes_values_and_keeps_the_rest():
    from harness.core.config import apply_overrides

    base = parse_config({"run": {"trials": 3, "base_seed": 7}, "model": {"name": "a"}})
    new = apply_overrides(base, {"run.trials": 5, "model.name": "b", "model.base_url": "http://127.0.0.1:9/v1"})
    assert (new.run.trials, new.run.base_seed, new.model.name, new.model.base_url) == (5, 7, "b", "http://127.0.0.1:9/v1")
    assert base.run.trials == 3 and base.model.name == "a"  # the original is untouched
    assert new.stuck == base.stuck and new.help == base.help


def test_apply_overrides_validates_like_a_file():
    from harness.core.config import apply_overrides

    base = parse_config({})
    for key, value, needle in [
        ("run.trials", 0, "run.trials"),
        ("run.trials", "three", "run.trials"),
        ("run.trails", 3, "Did you mean 'trials'"),
        ("nonsense.x", 1, "nonsense.x"),
        ("trials", 3, "section.key"),
        ("help.preset", "mega", "help.preset"),
        ("help.grid_overlay", True, "not implemented"),
        ("model.base_url", "http://example.com/v1", "model.base_url"),
    ]:
        with pytest.raises(ConfigError, match=needle):
            apply_overrides(base, {key: value})


def test_apply_overrides_preset_replaces_the_switches():
    from harness.core.config import apply_overrides

    base = parse_config({"help": {"preset": "baseline", "notes": False}})
    assert base.help.notes is False
    new = apply_overrides(base, {"help.preset": "pixels_only"})
    assert new.help.preset == "pixels_only" and new.help.switches() == PRESETS["pixels_only"] and new.help.overridden == ()
    # switches named in the same call apply on top of the new preset
    new = apply_overrides(base, {"help.preset": "pixels_only", "help.notes": True})
    assert new.help.notes is True and new.help.overridden == ("notes",)
    # without a preset, a switch changes on top of the current ones
    new = apply_overrides(base, {"help.dialog_text": False})
    assert new.help.preset == "baseline" and new.help.notes is False and new.help.dialog_text is False


def test_apply_overrides_result_round_trips_through_toml(tmp_path):
    from harness.core.config import apply_overrides

    new = apply_overrides(parse_config({}), {"run.base_seed": 42, "help.preset": "pixels_only", "run.runs_dir": "out dir"})
    assert new.run.runs_dir.is_absolute() and new.run.runs_dir.name == "out dir"
    path = tmp_path / "c.toml"
    write_config(new, path)
    assert load_config(path) == new


def test_new_presets_round_trip_through_the_written_config(tmp_path):
    for preset in ("full", "text_only", "baseline"):
        cfg = load_config(write(tmp_path, f'[help]\npreset = "{preset}"\n', f"{preset}.toml"))
        out = tmp_path / f"{preset}_copy.toml"
        write_config(cfg, out)
        assert load_config(out) == cfg
        text = out.read_text()
        assert f'preset = "{preset}"' in text and "auto_advance_text = " in text
    assert "screenshot = false" in (tmp_path / "text_only_copy.toml").read_text()
    assert "tile_grid = true" in (tmp_path / "full_copy.toml").read_text()


def test_apply_overrides_to_the_new_presets():
    base = parse_config({})
    new = apply_overrides(base, {"help.preset": "text_only"})
    assert new.help.switches() == PRESETS["text_only"] and not new.help.screenshot and new.help.tile_grid
    # turning the screenshot off on baseline is fine: facts remain
    assert apply_overrides(base, {"help.screenshot": False}).help.overridden == ("screenshot",)


def test_model_stream_defaults_off_loads_overrides_and_round_trips(tmp_path):
    from harness.core.config import apply_overrides

    assert ModelConfig().stream is False and parse_config({}).model.stream is False
    assert parse_config({"model": {"stream": True}}).model.stream is True
    assert load_config(CONFIGS / "example.toml").model.stream is False
    on = apply_overrides(parse_config({}), {"model.stream": True})
    assert on.model.stream is True
    path = tmp_path / "c.toml"
    write_config(on, path)
    assert "stream = true" in path.read_text() and load_config(path) == on
    off = apply_overrides(on, {"model.stream": False})
    assert off.model.stream is False
    with pytest.raises(ConfigError, match="model.stream"):
        apply_overrides(on, {"model.stream": "yes"})


def test_the_presets_menu_choice_follows_dialog_text_and_a_named_one_without_it_is_an_error(tmp_path):
    """``menu_choice`` is in ``full`` and ``text_only`` since Dec 1, 2026. It needs ``dialog_text``: a
    preset that brings it must not turn a config with ``dialog_text`` off into an error."""
    assert PRESETS["full"]["menu_choice"] and PRESETS["text_only"]["menu_choice"]
    assert not PRESETS["baseline"]["menu_choice"] and not PRESETS["pixels_only"]["menu_choice"]
    cfg = load_config(write(tmp_path, '[help]\npreset = "full"\ndialog_text = false\n'))
    assert not cfg.help.menu_choice and not cfg.help.dialog_text
    assert not load_config(write(tmp_path, '[help]\npreset = "full"\nmenu_choice = false\n')).help.menu_choice
    with pytest.raises(ConfigError, match="menu_choice needs help.dialog_text"):
        load_config(write(tmp_path, '[help]\npreset = "full"\ndialog_text = false\nmenu_choice = true\n'))
