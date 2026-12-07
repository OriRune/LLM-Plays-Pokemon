"""WP8.40: the settings page, the model page and the launcher (UI phase E).

No browser, no model server, no model call: the config loader checks the forms, the launcher's argv is compared
exactly, and the end-to-end test starts ``python -m tests.launch_fake run ...`` (the CLI with the corridor game and a
scripted model) as the detached process the launcher makes, which the viewer then attaches to."""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path

import pytest

from harness.core.config import (
    HELP_SWITCHES,
    NOT_IMPLEMENTED_SWITCHES,
    Config,
    ConfigError,
    HelpConfig,
    ModelConfig,
    PromptConfig,
    load_config,
)
from harness.core.switch_info import GROUPS, SWITCH_INFO, switch_rows
from harness.web import models, settings
from harness.web.launcher import LaunchError, Launcher
from harness.web.server import UiServer
from tests.test_web import Http, _wait

REPO = Path(__file__).resolve().parent.parent
REAL_CONFIGS = REPO / "configs"
BUILT = [n for n in HELP_SWITCHES if n not in NOT_IMPLEMENTED_SWITCHES]


# ------------------------------------------------------------------------------------------- the switch table


def _closure(name: str) -> set[str]:
    on, todo = set(), [name]
    while todo:
        n = todo.pop()
        if n in on:
            continue
        on.add(n)
        for need in SWITCH_INFO[n].needs:
            todo.append(need[0] if isinstance(need, tuple) else need)
    return on


def _help(on: set[str]) -> HelpConfig:
    return HelpConfig(preset="pixels_only", **{n: (n in on or n == "screenshot") for n in BUILT})


def test_the_switch_table_covers_every_switch_and_says_what_the_loader_refuses():
    assert set(SWITCH_INFO) == set(HELP_SWITCHES)
    groups = {k for k, _ in GROUPS}
    assert all(info.group in groups and info.meaning.strip() for info in SWITCH_INFO.values())
    rows = switch_rows()
    assert [r["name"] for r in rows] == list(HELP_SWITCHES)
    for name in BUILT:
        info = SWITCH_INFO[name]
        _help(_closure(name))                                     # with what it needs it loads
        for need in info.needs:
            off = set(need) if isinstance(need, tuple) else {need}
            with pytest.raises(ConfigError):                      # and without any one need it does not
                _help(_closure(name) - off)
        for other in info.conflicts:
            assert name in SWITCH_INFO[other].conflicts or other in SWITCH_INFO[name].conflicts
            with pytest.raises(ConfigError):
                _help(_closure(name) | _closure(other))
    for name in NOT_IMPLEMENTED_SWITCHES:
        assert not next(r for r in rows if r["name"] == name)["built"]
        with pytest.raises(ConfigError):
            HelpConfig(preset="pixels_only", **{name: True})
    # the needs outside [help]
    with pytest.raises(ConfigError, match="thinking_on_demand"):
        Config(help=_help({"thinking_on_demand"}))
    Config(help=_help({"thinking_on_demand"}), model=ModelConfig(thinking="low"))
    with pytest.raises(ConfigError, match="help.tips"):
        Config(help=_help({"tips"}))
    Config(help=_help({"tips"}), prompt=PromptConfig(tips=("A tip.",)))


def test_no_switch_has_a_need_the_table_leaves_out():
    """Each switch on with only its table needs (and the screenshot) loads: a need the loader has and the table lacks
    would fail here."""
    for name in BUILT:
        on = _closure(name)
        _help(on)
        assert all(n in BUILT for n in on)


# ------------------------------------------------------------------------------------------- the form


BASE = """# a base config with comments the page does not copy
[model]
name = "base-model"
temperature = 0.4
provider = ["one"]

[help]
preset = "full"
menu_choice = false

[prompt]
tips_voice = "thought"

[stuck]
area_turns = 14

[run]
scenario = "c1_walk"
runs_dir = "../runs"
rom_path = "../rom.gba"
base_seed = 9
"""


@pytest.fixture
def configs(tmp_path):
    d = tmp_path / "configs"
    d.mkdir()
    (d / "base.toml").write_text(BASE)
    (d / "models").mkdir()
    (d / "models" / "deep.toml").write_text('[model]\nname = "deep"\n[run]\nruns_dir = "../../runs"\n')
    return d


def test_a_form_written_by_the_page_loads_back_equal(configs):
    form = {
        "base": "base.toml",
        "preset": "full",
        "switches": {"notes": False, "knowledge_base": True, "reflection": True, "pathfinder": True, "tips": True,
                     "menu_choice": False},
        "values": {"model.name": "new-model", "model.temperature": "0.3", "model.provider": "a, b",
                   "prompt.history_length": "12", "prompt.tips": "Go north. || Route 1, Viridian City\nHeal often.",
                   "model.max_tokens": 300},
    }
    result = settings.build_form(form, configs)
    assert result.ok, (result.errors, result.general)
    path, _ = settings.write_config_file(form, configs, "made.toml")
    text = path.read_text()
    assert text.startswith("# Made in the settings page") and "Base: configs/base.toml" in text
    assert "Preset: full; switches changed from it: menu_choice, notes, knowledge_base, reflection, pathfinder, tips." in text
    loaded = load_config(path)
    assert loaded == result.config
    assert loaded.model.name == "new-model" and loaded.model.temperature == 0.3 and loaded.model.provider == ("a", "b")
    assert loaded.prompt.history_length == 12 and loaded.prompt.tips_voice == "thought"          # carried from the base
    assert loaded.prompt.tips[0].places == ("Route 1", "Viridian City") and loaded.prompt.tips[1] == "Heal often."
    assert loaded.stuck.area_turns == 14 and loaded.run.base_seed == 9                            # sections not edited
    assert loaded.help.knowledge_base and not loaded.help.notes and not loaded.help.menu_choice
    assert loaded.run.runs_dir == (configs.parent / "runs").resolve()
    assert "max_tokens" not in text                                                               # a default is not written
    # never over an existing file without a confirm
    with pytest.raises(settings.SettingsError) as exc:
        settings.write_config_file(form, configs, "made.toml")
    assert exc.value.status == 409
    settings.write_config_file({**form, "values": {**form["values"], "model.name": "other"}}, configs, "made.toml",
                               overwrite=True)
    assert load_config(configs / "made.toml").model.name == "other"
    for bad in ("../x.toml", "sub/x.toml", "x.txt", ".x.toml", ""):
        with pytest.raises(settings.SettingsError):
            settings.write_config_file(form, configs, bad)
    # a base in a folder keeps meaning the same runs folder from configs/
    deep = settings.build_form({"base": "models/deep.toml"}, configs)
    assert deep.config.run.runs_dir == (configs.parent / "runs").resolve()


def test_every_committed_config_goes_round_trip_through_the_form(tmp_path):
    d = tmp_path / "configs"
    shutil.copytree(REAL_CONFIGS, d)
    names = [c["name"] for c in settings.list_configs(d)]
    assert len(names) > 50
    for name in names:
        values = settings.base_values(d, name)
        if values["problem"]:
            continue
        form = {"base": name, "preset": values["preset"], "switches": values["switches"], "values": values["values"]}
        result = settings.build_form(form, d)
        assert result.ok, (name, result.errors, result.general)
        assert result.config == settings.base_config(d, name), name
        out = f"rt_{name.replace('/', '_')}"
        path, _ = settings.write_config_file(form, d, out)
        assert load_config(path) == result.config, name


def test_bad_values_are_named_next_to_their_fields(configs):
    result = settings.build_form({"base": "base.toml", "values": {
        "model.temperature": "-1", "prompt.history_length": "0", "prompt.upscale": "big", "model.thinking": "lots",
        "model.base_url": "https://example.com/v1", "prompt.no_such": 1}}, configs)
    assert not result.ok and result.config is None
    assert set(result.errors) >= {"model.temperature", "prompt.history_length", "prompt.upscale", "model.thinking",
                                  "model.base_url", "prompt.no_such"}
    assert "at least 1" in result.errors["prompt.history_length"] and "not loopback" in result.errors["model.base_url"]
    dep = settings.build_form({"preset": "baseline", "switches": {"reflection": True}}, configs)
    assert list(dep.errors) == ["help.reflection"] and "knowledge_base" in dep.errors["help.reflection"]
    cross = settings.build_form({"preset": "baseline", "switches": {"thinking_on_demand": True}}, configs)
    assert "help.thinking_on_demand" in cross.errors and "model.thinking" in cross.errors["help.thinking_on_demand"]
    tips = settings.build_form({"preset": "baseline", "switches": {"tips": True}}, configs)
    assert "help.tips" in tips.errors
    # the preset's menu_choice goes off with dialog_text, as the loader decides; the page says so
    note = settings.build_form({"preset": "full", "switches": {"dialog_text": False, "menu_choice": True}}, configs)
    assert note.ok and note.config.help.menu_choice is False and any("menu_choice" in n for n in note.notes)
    asked = settings.build_form({"preset": "baseline", "switches": {"dialog_text": False, "menu_choice": True}}, configs)
    assert "help.menu_choice" in asked.errors        # asked for by name over a preset without it: the loader's error


def test_what_each_switch_cost_comes_from_the_logged_prompt_sections(tmp_path):
    runs = tmp_path / "runs"
    for i, kb in enumerate((40, 60, 80)):
        trial = runs / f"run{i}" / "trial_1"
        trial.mkdir(parents=True)
        lines = []
        for turn in range(3):
            spans = [{"name": "rules", "switch": None, "tokens": 900}, {"name": "goals", "switch": "knowledge_base", "tokens": kb},
                     {"name": "knowledge", "switch": "knowledge_base", "tokens": 20}, {"name": "map", "switch": "tile_grid", "tokens": 250}]
            lines.append(json.dumps({"turn": turn, "extra": {"prompt_sections": spans}}))
        (trial / "turns.jsonl").write_text("\n".join(lines) + "\n")
    (runs / "old" / "trial_1").mkdir(parents=True)
    (runs / "old" / "trial_1" / "turns.jsonl").write_text(json.dumps({"turn": 1, "extra": {}}) + "\n")
    costs = settings.section_costs([runs])
    assert costs["by_switch"]["knowledge_base"] == {"median": 80, "turns": 9, "sections": ["goals", "knowledge"]}
    assert costs["by_switch"]["tile_grid"]["median"] == 250 and costs["by_section"]["rules"]["switch"] is None
    assert costs["turns"] == 9 and len(costs["trials"]) == 3
    info = settings.settings_info(costs)
    rows = {r["name"]: r for r in info["switches"]}
    assert rows["knowledge_base"]["cost"]["median_tokens"] == 80 and "80 tokens" in rows["knowledge_base"]["cost_text"]
    assert rows["pathfinder"]["cost"] is None and rows["pathfinder"]["cost_text"] == "not measured"
    assert {f["id"] for f in info["fields"]} >= {"model.name", "model.provider", "prompt.tips", "prompt.history_length"}


# ------------------------------------------------------------------------------------------- models


def test_the_model_page_never_shows_the_key_and_calls_only_on_request(tmp_path):
    calls = []

    def fetch(url, headers):
        calls.append((url, dict(headers)))
        if url.endswith("/credits"):
            return {"data": {"total_credits": 10, "total_usage": 4.5}}
        if url.endswith("/models") and "openrouter" in url:
            return {"data": [{"id": "z/model", "name": "Z", "context_length": 8192, "pricing": {"prompt": "0.000001",
                              "completion": "0.000002"}, "architecture": {"input_modalities": ["text", "image"]}}]}
        return {"data": [{"id": "local-model"}]}

    with pytest.raises(models.ModelsError) as exc:
        models.balance({}, fetch)
    assert exc.value.status == 409 and not calls
    secret = "sk-or-test-not-a-real-key"
    out = models.balance({"OPENROUTER_API_KEY": secret}, fetch)
    assert out["remaining"] == 5.5 and secret not in json.dumps(out)
    assert calls[-1] == ("https://openrouter.ai/api/v1/credits", {"Authorization": f"Bearer {secret}"})
    cache = tmp_path / "c" / "openrouter_models.json"
    data = models.refresh_models(cache, fetch)
    assert data["models"][0] == {"id": "z/model", "name": "Z", "context": 8192, "prompt_per_m": 1.0,
                                 "completion_per_m": 2.0, "images": True}
    assert models.read_cache(cache)["models"] == data["models"] and "Authorization" not in calls[-1][1]
    assert models.probe_server("http://127.0.0.1:9/v1", fetch)["models"] == ["local-model"]
    with pytest.raises(models.ModelsError):
        models.probe_server("https://openrouter.ai/api/v1", fetch)          # only local servers are asked
    assert models.server_key("http://localhost:8080/v1") == models.server_key("http://127.0.0.1:8080/v1") == ("127.0.0.1", 8080)
    assert models.server_key("https://openrouter.ai/api/v1") is None and models.where("https://openrouter.ai/api/v1") == "openrouter"


def test_log_prices_per_model_and_provider(tmp_path):
    runs = tmp_path / "runs"
    run = runs / "r1"
    (run / "trial_1").mkdir(parents=True)
    (run / "config.toml").write_text('[model]\nbase_url = "https://openrouter.ai/api/v1"\nname = "q/q4"\nprovider = ["featherless"]\n')
    recs = [{"turn": t, "extra": {"model_calls": [{"cost_usd": 0.001}, {"cost_usd": 0.003}]}} for t in range(4)]
    (run / "trial_1" / "turns.jsonl").write_text("\n".join(json.dumps(r) for r in recs) + "\n")
    local = runs / "r2"
    (local / "trial_1").mkdir(parents=True)
    (local / "config.toml").write_text('[model]\nname = "local"\n')
    (local / "trial_1" / "turns.jsonl").write_text(json.dumps(recs[0]) + "\n")
    rows = models.log_prices([runs])
    assert rows == [{"model": "q/q4", "provider": ["featherless"], "runs": 1, "calls": 8, "per_call": 0.002,
                     "per_turn": 0.004, "per_100_turns": 0.4}]


def test_the_registry_show_starts_nothing(tmp_path, monkeypatch):
    sm = models.serve_model()
    reg = {"_runtimes": {}, "fake": {"name": "Fake", "backend": "server", "file": str(tmp_path / "missing.gguf")}}
    rows = models.registry_rows(reg)
    assert rows[0]["key"] == "fake" and rows[0]["present"] is False
    out = models.registry_show(reg, "fake")
    assert out["ok"] is False and "llama-server" in out["error"]       # no runtime in this registry: said, not started
    with pytest.raises(models.ModelsError):
        models.registry_show(reg, "nope")
    with pytest.raises(models.ModelsError):
        models.registry_show(reg, "fake", port=80)
    assert sm.__name__ == "harness_web_serve_model"


# ------------------------------------------------------------------------------------------- the launcher


def _fake_run(tmp_path: Path, name: str, extra: str = "") -> Path:
    """A finished corridor run (real checkpoint files) in tmp_path/runs, played in this process."""
    from harness.__main__ import main
    from tests.test_loop import ScriptedModel, reply
    from tests.test_runner import FileGame

    configs = tmp_path / "configs"
    configs.mkdir(exist_ok=True)
    cfg = configs / f"{name}.toml"
    cfg.write_text(f'[model]\nname = "fake-model"\n{extra}[run]\nrom_path = "../unused.gba"\nruns_dir = "../runs"\n'
                   'scenario = "c1_walk"\ntrials = 1\nbase_seed = 7\ncheckpoint_interval = 2\n')
    before = set((tmp_path / "runs").glob("*")) if (tmp_path / "runs").exists() else set()
    code = main(["run", str(cfg)], adapter_factory=lambda c: FileGame(5), model_factory=lambda c: ScriptedModel([reply([{"button": "RIGHT"}])]))
    assert code == 0
    (new,) = set((tmp_path / "runs").glob("*")) - before
    return new


def _launcher(tmp_path: Path, **kw) -> Launcher:
    kw.setdefault("scenarios", lambda: ["c1_walk", "open_run"])
    return Launcher(repo_root=REPO, configs_dir=tmp_path / "configs", runs_dir=tmp_path / "runs", python="/venv/python",
                    say=lambda text: None, **kw)


def test_the_launcher_builds_exactly_the_argv_for_a_start_and_a_resume(tmp_path):
    run = _fake_run(tmp_path, "walk")
    (tmp_path / "configs" / "other.toml").write_text(
        (tmp_path / "configs" / "walk.toml").read_text().replace('"fake-model"', '"other-model"') + "[help]\npreset = \"full\"\n")
    la = _launcher(tmp_path)
    cfg = (tmp_path / "configs" / "walk.toml").resolve()
    argv, _, label = la.start_argv({"config": "walk.toml", "scenario": "c1_walk", "trials": 2, "budget": 30, "seed": 5,
                                    "watch_speed": 4, "read_speed": 0, "story": True, "paused": True})
    assert label == "walk.toml"
    assert argv == ["/venv/python", "-m", "harness", "run", str(cfg), "--scenario", "c1_walk", "--trials", "2",
                    "--budget", "30", "--seed", "5", "--serve", "--watch-speed", "4", "--watch-read-speed", "0", "--story",
                    "--paused"]
    assert la.start_argv({"config": "walk.toml"})[0] == ["/venv/python", "-m", "harness", "run", str(cfg), "--serve"]
    for bad in ({"config": "../walk.toml"}, {"config": "/etc/passwd"}, {"config": "nope.toml"},
                {"config": "walk.toml", "scenario": "c1_walk; rm -rf /"}, {"config": "walk.toml", "scenario": "s9_moon"},
                {"config": "walk.toml", "trials": 0}, {"config": "walk.toml", "budget": "ten"},
                {"config": "walk.toml", "watch_speed": -1}, {"config": "walk.toml", "watch": "yes"},
                {"config": "walk.toml", "seed": True}):
        with pytest.raises(LaunchError):
            la.start_argv(bad)
    # resume from a checkpoint: the source run's own config by default, so nothing changed
    cps = la.trial_checkpoints(run / "trial_1")
    assert [c["turn"] for c in cps][-1] == 2 and cps[0]["kind"] in ("latest", "milestone", "interval")
    turn2 = next(c for c in cps if c["file"] == "turn_000002.state")
    body = {"checkpoint": turn2["checkpoint"], "budget": 3}
    cp = la.checkpoint(body)
    assert la.default_config(cp) == "walk.toml"   # run.json names the config file, which is in configs/
    argv, config, label, _ = la.resume_argv(body)
    assert argv == ["/venv/python", "-m", "harness", "run", str(cfg), "--resume", str(cp.state), "--budget", "3", "--serve"]
    assert la.changed_from(cp, config, label) is None
    # another config: changed_from names the old config and every value that differs
    _, other, other_label = la._config("other.toml")
    changed = la.changed_from(cp, other, other_label)
    assert changed["config_file"] == "walk.toml" and changed["config"] == "other.toml" and changed["turn"] == 2
    assert changed["changed"]["model.name"] == {"from": "fake-model", "to": "other-model"}
    assert changed["changed"]["help.preset"] == {"from": "baseline", "to": "full"} and "run.scenario" not in changed["changed"]
    argv, _, _, _ = la.resume_argv({**body, "config": "other.toml", "fresh_memory": True}, cp, Path("/x/changed.json"))
    assert argv[-4:] == ["--serve", "--fresh-memory", "--changed-from", "/x/changed.json"]
    for bad in ({"checkpoint": "../../etc/x.state"}, {"checkpoint": str(cp.state)}, {"checkpoint": "nope.state"},
                {"save": "../x"}, {"checkpoint": turn2["checkpoint"], "trials": 2}):
        with pytest.raises(LaunchError):
            la.resume_argv(bad)
    # a run folder's own config.toml when run.json names none
    info = json.loads((run / "run.json").read_text())
    info.pop("config_file")
    (run / "run.json").write_text(json.dumps(info))
    assert la.default_config(cp) == f"run:{run.name}"
    assert la.resume_argv(body)[0][4] == str((run / "config.toml").resolve())


def test_a_second_run_on_the_same_local_model_server_is_refused(tmp_path):
    run = _fake_run(tmp_path, "walk")
    configs = tmp_path / "configs"
    (configs / "port8081.toml").write_text((configs / "walk.toml").read_text().replace(
        '[model]\n', '[model]\nbase_url = "http://localhost:8081/v1"\n'))
    (configs / "hosted.toml").write_text((configs / "walk.toml").read_text().replace(
        '[model]\n', '[model]\nbase_url = "https://openrouter.ai/api/v1"\nallow_remote_url = true\n'))
    la = _launcher(tmp_path)
    live = tmp_path / "runs" / "live_one"
    live.mkdir()
    (live / "config.toml").write_text('[model]\nbase_url = "http://localhost:8080/v1"\n')
    (live / "live.json").write_text(json.dumps({"pid": os.getpid(), "ended": None, "socket": "x"}))
    with pytest.raises(LaunchError) as exc:
        la.check_server(la._config("walk.toml")[1])          # 127.0.0.1:8080 is localhost:8080
    assert exc.value.status == 409 and "live_one" in str(exc.value) and "127.0.0.1:8080" in str(exc.value)
    with pytest.raises(LaunchError):
        la.start({"config": "walk.toml"})
    assert not (tmp_path / "runs" / ".launcher").exists() or not list((tmp_path / "runs" / ".launcher").glob("*.log"))
    la.check_server(la._config("port8081.toml")[1])           # another port: allowed
    la.check_server(la._config("hosted.toml")[1])             # a hosted model: no local server
    # a run started without --serve whose log is still moving counts too
    (live / "live.json").write_text(json.dumps({"pid": os.getpid(), "ended": "2026-12-06T10:00:00"}))
    la.check_server(la._config("walk.toml")[1])               # that one ended
    os.remove(live / "live.json")
    (live / "trial_1").mkdir()
    (live / "trial_1" / "turns.jsonl").write_text("{}\n")
    with pytest.raises(LaunchError, match="no --serve"):
        la.check_server(la._config("walk.toml")[1])
    assert run.name not in [Path(r["run"]).name for r in la.live_runs()]   # a finished run is not live
    # a key that is not in the environment is refused before anything starts
    (configs / "keyed.toml").write_text((configs / "hosted.toml").read_text().replace(
        "allow_remote_url = true\n", 'allow_remote_url = true\napi_key_env = "SOME_KEY_NOT_SET"\n'))
    la_env = _launcher(tmp_path, environ={})
    with pytest.raises(LaunchError, match="SOME_KEY_NOT_SET"):
        la_env.start({"config": "keyed.toml"})


def test_changed_from_is_recorded_in_run_json_by_the_cli(tmp_path):
    from harness.__main__ import main
    from tests.test_loop import ScriptedModel, reply
    from tests.test_runner import FileGame

    run = _fake_run(tmp_path, "walk")
    note = tmp_path / "changed.json"
    note.write_text(json.dumps({"config_file": "walk.toml", "changed": {"model.name": {"from": "a", "to": "b"}}}))
    cfg = tmp_path / "configs" / "walk.toml"
    play = dict(adapter_factory=lambda c: FileGame(5), model_factory=lambda c: ScriptedModel([reply([{"button": "RIGHT"}])]))
    assert main(["run", str(cfg), "--changed-from", str(note)], **play) == 2           # needs --resume
    before = set((tmp_path / "runs").glob("*"))
    state = run / "trial_1" / "checkpoints" / "turn_000002.state"
    assert main(["run", str(cfg), "--resume", str(state), "--budget", "2", "--changed-from", str(note)], **play) == 0
    (new,) = set((tmp_path / "runs").glob("*")) - before
    info = json.loads((new / "run.json").read_text())
    assert info["changed_from"] == json.loads(note.read_text()) and info["resumed_from"]["turn"] == 2


# ----------------------------------------------------------------------------------------- the HTTP side


@pytest.fixture
def served(tmp_path):
    servers: list[UiServer] = []

    def start(**kw):
        (tmp_path / "runs").mkdir(exist_ok=True)
        (tmp_path / "configs").mkdir(exist_ok=True)
        ui = UiServer(tmp_path / "runs", poll_s=0.05, say=lambda text: None, configs_dir=tmp_path / "configs", **kw).start()
        servers.append(ui)
        return ui, Http(ui)

    yield start
    for ui in servers:
        ui.stop()


def test_the_new_endpoints_check_the_token_and_the_host(tmp_path, served):
    ui, http = served()
    assert ui.settings_url.startswith("http://127.0.0.1:") and "/settings?token=" in ui.settings_url
    for path in ("/settings", "/api/settings/info", "/api/models/openrouter", "/api/launch/state"):
        assert http.get(path, token=False)[0] == 403, path
        assert http.get(path, headers={"Host": "evil.example:80"})[0] == 403, path
    status, body, headers = http.get("/settings")
    assert status == 200 and ui.token.encode() in body and b"settings.js" in body
    assert http.get("/static/settings.js")[0] == 200 and http.get("/static/settings.css")[0] == 200
    for path in ("/api/settings/check", "/api/settings/write", "/api/launch/start", "/api/launch/resume",
                 "/api/models/openrouter/balance", "/api/models/openrouter/refresh"):
        assert http.post(path, {}, header=False, query=True)[0] == 403, path              # a POST needs the header
    status, info = http.post("/api/settings/check", {"form": {"preset": "baseline", "switches": {"reflection": True}}})
    assert status == 200 and info["ok"] is False and "help.reflection" in info["errors"]
    status, out = http.post("/api/settings/write", {"form": {"preset": "full"}, "name": "../evil.toml"})
    assert status == 400
    status, out = http.post("/api/settings/write", {"form": {"preset": "full"}, "name": "fine.toml"})
    assert status == 200 and (tmp_path / "configs" / "fine.toml").is_file()
    assert http.post("/api/settings/write", {"form": {"preset": "full"}, "name": "fine.toml"})[0] == 409
    assert http.post("/api/launch/start", {"config": "../../etc/passwd"})[0] == 400
    assert http.post("/api/launch/nothing", {})[0] == 404
    status, body, _ = http.get("/api/settings/info")
    assert status == 200 and len(json.loads(body)["switches"]) == len(HELP_SWITCHES)
    status, body, _ = http.get("/api/launch/checkpoints?trial=../../")
    assert status == 403
    for run in ("../configs", "/tmp", "nope", 7):
        assert http.post("/api/launch/watch", {"run": run})[0] == 404, run
    (tmp_path / "runs" / "some_run").mkdir()
    assert http.post("/api/launch/watch", {"run": "some_run"})[0] == 200 and ui.prefer == tmp_path / "runs" / "some_run"
    assert http.post("/api/launch/watch", {"run": None})[0] == 200 and ui.prefer is None


def test_a_fake_game_run_started_and_resumed_through_the_launcher_is_attached_by_the_viewer(tmp_path, served):
    configs = tmp_path / "configs"
    configs.mkdir()
    base = ('[model]\nname = "fake-model"\n[run]\nrom_path = "../unused.gba"\nruns_dir = "../runs"\nscenario = "c1_walk"\n'
            'trials = 1\nbase_seed = 7\ncheckpoint_interval = 2\n')
    (configs / "walk.toml").write_text(base)
    (configs / "walk_full.toml").write_text(base.replace('"fake-model"', '"fake-model-2"') + '[help]\npreset = "full"\n')
    launcher = Launcher(repo_root=REPO, configs_dir=configs, runs_dir=tmp_path / "runs", python=sys.executable,
                        module="tests.launch_fake", say=lambda text: None)
    ui, http = served(launcher=launcher)
    assert launcher.on_run == ui.follow
    status, state, _ = http.get("/api/launch/state")
    assert status == 200 and json.loads(state)["scenarios"][:2] == ["c1_walk", "c2_other"]   # asked of the CLI itself

    status, out = http.post("/api/launch/start", {"config": "walk.toml", "paused": True, "watch_speed": 0})
    assert status == 200, out
    launch_id = out["launch"]["id"]
    assert out["launch"]["argv"][1:] == ["-m", "tests.launch_fake", "run", str((configs / "walk.toml").resolve()), "--serve",
                                         "--watch-speed", "0", "--paused"]
    _wait(lambda: launcher.launches[launch_id].run_dir is not None, timeout=30)
    run_dir = launcher.launches[launch_id].run_dir
    _wait(lambda: http.view()["link"]["state"] == "attached", timeout=30)
    assert ui.prefer == run_dir and http.view()["link"]["run"] == run_dir.name
    # while it is live, a second run on the same local server is refused
    status, refused = http.post("/api/launch/start", {"config": "walk.toml"})
    assert status == 409 and "127.0.0.1:8080" in refused["error"]
    assert http.post("/api/resume", {})[0] == 200                                   # the display's own control
    _wait(lambda: launcher.launches[launch_id].status in ("ended", "failed"), timeout=60)
    launch = launcher.launches[launch_id]
    assert launch.status == "ended" and launch.exit_code == 0, (launch.message, (run_dir / "launch.log").read_text())
    _wait(lambda: http.view()["end"] is not None, timeout=10)
    v = http.view()
    assert v["end"]["head"] == "PASSED" and v["top"]["turn"] == 5
    assert (run_dir / "launch.log").is_file() and "Run folder:" in (run_dir / "launch.log").read_text()
    record = json.loads((tmp_path / "runs" / ".launcher" / f"{launch_id}.json").read_text())
    assert record["status"] == "ended" and record["run"] == run_dir.name

    # resume from its turn-2 checkpoint with another config: a new run whose run.json says what changed
    status, cps, _ = http.get(f"/api/launch/checkpoints?trial={run_dir.name}/trial_1")
    cps = json.loads(cps)
    assert cps["config"] == "walk.toml"
    turn2 = next(c for c in cps["checkpoints"] if c["file"] == "turn_000002.state")
    status, out = http.post("/api/launch/resume", {"checkpoint": turn2["checkpoint"], "config": "walk_full.toml",
                                                   "budget": 2, "paused": True})
    assert status == 200, out
    assert "model.name" in out["launch"]["changed"] and "help.preset" in out["launch"]["changed"]
    rid = out["launch"]["id"]
    _wait(lambda: launcher.launches[rid].run_dir is not None, timeout=30)
    new_run = launcher.launches[rid].run_dir
    _wait(lambda: http.view()["link"].get("run") == new_run.name and http.view()["link"]["state"] == "attached", timeout=30)
    assert http.post("/api/resume", {})[0] == 200
    _wait(lambda: launcher.launches[rid].status in ("ended", "failed"), timeout=60)
    assert launcher.launches[rid].status == "ended", (new_run / "launch.log").read_text()
    info = json.loads((new_run / "run.json").read_text())
    assert info["resumed_from"]["turn"] == 2 and info["resumed_from"]["run"] == run_dir.name
    assert info["changed_from"]["config_file"] == "walk.toml" and info["changed_from"]["config"] == "walk_full.toml"
    assert info["changed_from"]["changed"]["model.name"] == {"from": "fake-model", "to": "fake-model-2"}
    assert load_config(new_run / "config.toml").help.preset == "full"


def test_changing_the_live_run_saves_it_stops_it_and_goes_on_with_the_new_config(tmp_path, served):
    configs = tmp_path / "configs"
    configs.mkdir()
    base = ('[model]\nname = "fake-model"\n[run]\nrom_path = "../unused.gba"\nruns_dir = "../runs"\nscenario = "open_run"\n'
            'trials = 1\nbase_seed = 7\ncheckpoint_interval = 50\n')
    (configs / "walk.toml").write_text(base)
    (configs / "walk_b.toml").write_text(base.replace('"fake-model"', '"fake-model-b"'))
    launcher = Launcher(repo_root=REPO, configs_dir=configs, runs_dir=tmp_path / "runs", python=sys.executable,
                        module="tests.launch_fake", say=lambda text: None)
    ui, http = served(launcher=launcher)
    status, out = http.post("/api/launch/start", {"config": "walk.toml", "paused": True, "watch_speed": 0, "budget": 50})
    assert status == 200, out
    first = out["launch"]["id"]
    _wait(lambda: launcher.launches[first].run_dir is not None, timeout=30)
    _wait(lambda: http.view()["link"]["state"] == "attached", timeout=30)
    old_run = launcher.launches[first].run_dir
    status, out = http.post("/api/launch/change", {"config": "walk_b.toml", "budget": 1, "watch_speed": 0})
    assert status == 200 and out["launch"]["status"] == "waiting", out
    change = out["launch"]["id"]
    _wait(lambda: launcher.launches[change].status in ("ended", "failed"), timeout=60)
    assert launcher.launches[change].status == "ended", launcher.launches[change].message
    new_run = launcher.launches[change].run_dir
    info = json.loads((new_run / "run.json").read_text())
    assert info["resumed_from"]["run"] == old_run.name and info["resumed_from"]["checkpoint"].startswith("manual_")
    assert info["changed_from"]["changed"]["model.name"] == {"from": "fake-model", "to": "fake-model-b"}
    old_trial = json.loads((old_run / "trial_1" / "trial.json").read_text())
    assert old_trial["end_reason"] == "stopped"
