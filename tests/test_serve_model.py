"""tools/serve_model.py: command building, placement choice, picture-reader search, checks, config files.

Everything runs against a small made-up registry and a fake llama-server in tmp_path; nothing here depends
on the user's registry, models or GPU, and no real server is started.
"""
from __future__ import annotations

import importlib.util
import json
import stat
import sys
from pathlib import Path

import pytest

from harness.core.config import load_config

SPEC = importlib.util.spec_from_file_location(
    "serve_model", Path(__file__).resolve().parent.parent / "tools" / "serve_model.py"
)
sm = importlib.util.module_from_spec(SPEC)
sys.modules["serve_model"] = sm
SPEC.loader.exec_module(sm)

FAKE_SERVER = """#!/usr/bin/env python3
import json, os, sys
print(json.dumps({"argv": sys.argv[1:], "env": {k: v for k, v in os.environ.items()
                  if k.startswith(("LLAMA_", "HSA_", "FAKE_", "LD_"))}}))
"""


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A registry, models, picture readers and a fake llama-server under tmp_path."""
    models = tmp_path / "models"
    archive = tmp_path / "archive"
    models.mkdir()
    for fam, sub in (("Qwen/Qwen4-30B-A3B", "Qwen4-30B-A3B"), ("Gemma/gemma-9-E4B-it", "gemma-9-E4B-it"),
                     ("Gemma/gemma-9-E2B-it", "gemma-9-E2B-it")):
        (archive / fam).mkdir(parents=True)
    for name in ("Qwen4-30B-A3B-Q4_K_M.gguf", "gemma-9-E4B-it-Q4_0.gguf", "plain-7B-Q4_K_M.gguf",
                 "big-100B-Q4_K_XL-00001-of-00002.gguf", "big-100B-Q4_K_XL-00002-of-00002.gguf"):
        (models / name).write_bytes(b"x" * 1000)
    # archive copy of the Qwen model, and two readers beside it plus a decoy for another size
    (archive / "Qwen/Qwen4-30B-A3B/Qwen4-30B-A3B-Q4_K_M.gguf").write_bytes(b"x")
    (archive / "Qwen/Qwen4-30B-A3B/mmproj-Qwen4-30B-A3B-Q8_0.gguf").write_bytes(b"x" * 300)
    (archive / "Qwen/Qwen4-30B-A3B/mmproj-BF16.gguf").write_bytes(b"x" * 200)
    (archive / "Gemma/gemma-9-E4B-it/mmproj-gemma-9-E4B-it-BF16.gguf").write_bytes(b"x" * 100)
    (archive / "Gemma/gemma-9-E2B-it/mmproj-gemma-9-E2B-it-BF16.gguf").write_bytes(b"x" * 100)

    exe = tmp_path / "bin" / "llama-server"
    exe.parent.mkdir()
    exe.write_text(FAKE_SERVER)
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    need = tmp_path / "bin" / "libneeded.so"
    need.write_bytes(b"")

    reg = {
        "_note": "test registry",
        "_runtimes": {
            "fast": {"label": "Fast", "exe": str(exe), "env": {"FAKE_DIR": "{exe_dir}", "HSA_X": "1"}, "needs": [str(need)]},
            "gone": {"label": "Gone", "exe": str(tmp_path / "nope" / "llama-server"), "env": {}, "needs": []},
            "slow": {"label": "Slow", "exe": str(exe), "env": {}, "needs": []},
        },
        "_runtime_order": ["gone", "fast", "slow"],
        "default": "moe",
        "moe": {
            "name": "Qwen4 30B", "backend": "server", "file": str(models / "Qwen4-30B-A3B-Q4_K_M.gguf"),
            "ctx": 32768, "threads": 6, "about": "an MoE",
            "place": {"fast": [
                {"ctx": 65536, "ngl": 99, "ncmoe": 30, "threads": 6, "vram_mib": 9000, "ram_mib": 12000},
                {"ctx": 32768, "ngl": 99, "ncmoe": 25, "threads": 5, "vram_mib": 8000, "ram_mib": 11000},
            ]},
        },
        "small": {
            "name": "Gemma 9 E4B", "backend": "server", "file": str(models / "gemma-9-E4B-it-Q4_0.gguf"),
            "ctx": 16384, "threads": 4, "runtimes": ["fast"], "max_ctx": 32768,
            "place": {"fast": [{"ctx": 16384, "ngl": 99, "threads": 4, "vram_mib": 3000, "ram_mib": 600}]},
        },
        "plain": {
            "name": "Plain 7B", "backend": "server", "file": str(models / "plain-7B-Q4_K_M.gguf"),
            "ctx": 16384, "threads": 6, "cache_type": "q8_0", "flash_attn": "off", "batch": 1024,
            "extra_args": ["--no-warmup"], "ram_mib_auto": 5000,
        },
        "big": {
            "name": "Big 100B", "backend": "server", "file": str(models / "big-100B-Q4_K_XL-00001-of-00002.gguf"),
            "ctx": 65536, "threads": 4, "threads_batch": 12, "ubatch": 256, "load_mode": "mmap", "runtimes": ["fast"],
            "ram_mib_auto": 70000, "template_kwargs": {"reasoning_effort": "medium"},
            "place": {"fast": [{"ctx": 65536, "ngl": 99, "ncmoe": 35, "threads": 4}]},
        },
        "switchy": {
            "name": "Switchy", "backend": "server", "file": str(models / "plain-7B-Q4_K_M.gguf"), "ctx": 16384,
            "runtimes": ["slow"], "ram_mib_auto": 1000,
            "think_on": {"template_kwargs": {"reasoning_effort": "high"}},
            "think_off": {"template_kwargs": {"reasoning_effort": "none"}},
        },
        "viastrata": {"name": "Strata one", "backend": "server", "engine": "strata", "file": "/x.gguf",
                      "strata_profile": "prof"},
    }
    path = tmp_path / "registry.json"
    path.write_text(json.dumps(reg))

    # the machine: plenty of memory, no other servers, free port, unless a test says otherwise
    monkeypatch.setattr(sm, "mem_available_mib", lambda: 100_000)
    monkeypatch.setattr(sm, "vram_mib", lambda: (12_000, 500))
    monkeypatch.setattr(sm, "model_servers", lambda exclude=(): [])
    monkeypatch.setattr(sm, "port_in_use", lambda port, host="127.0.0.1": False)
    roots = (archive,)
    return {"path": path, "reg": reg, "roots": roots, "tmp": tmp_path, "exe": exe, "archive": archive, "models": models}


def plan_for(world, key, **kw):
    kw.setdefault("roots", world["roots"])
    kw.setdefault("environ", {})
    return sm.build_plan(world["reg"], key, **kw)


# ---- registry ------------------------------------------------------------------------------------


def test_missing_registry_is_a_clear_error(tmp_path, capsys):
    rc = sm.main(["--registry", str(tmp_path / "nope.json"), "list"])
    assert rc == 2
    err = capsys.readouterr().err
    assert "model registry not found" in err and "MOE_REGISTRY" in err


def test_registry_from_environment(world, monkeypatch, capsys):
    monkeypatch.setenv("MOE_REGISTRY", str(world["path"]))
    assert sm.main(["list"]) == 0
    assert "moe" in capsys.readouterr().out


def test_registry_flag_beats_environment(world, monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("MOE_REGISTRY", str(tmp_path / "wrong.json"))
    assert sm.main(["--registry", str(world["path"]), "list"]) == 0


def test_not_a_registry(tmp_path, capsys):
    p = tmp_path / "x.json"
    p.write_text("[1, 2]")
    assert sm.main(["--registry", str(p), "list"]) == 2
    assert "does not look like" in capsys.readouterr().err


def test_unknown_key_lists_choices(world):
    with pytest.raises(sm.ServeError, match="unknown model.*moe"):
        plan_for(world, "nothing")


def test_strata_entry_is_refused_with_the_strata_command(world):
    with pytest.raises(sm.ServeError, match="strata launch --preset prof"):
        plan_for(world, "viastrata")


def test_list_output(world):
    reg = json.loads(world["path"].read_text())
    text = sm.list_models(reg, world["roots"])
    assert "moe" in text and "Qwen4 30B" in text and "an MoE" in text
    assert "yes (mmproj-Qwen4-30B-A3B-Q8_0.gguf)" in text   # the picture reader found for it
    assert "plain" in text and "no, text only" in text
    assert "served by Strata" in text
    assert "file: present" in text


def test_list_flags_missing_file(world):
    (world["models"] / "plain-7B-Q4_K_M.gguf").unlink()
    reg = json.loads(world["path"].read_text())
    assert "MISSING" in sm.list_models(reg, world["roots"])


# ---- runtime and placement ------------------------------------------------------------------------


def test_runtime_skips_unusable_and_says_why(world):
    p = plan_for(world, "moe")
    assert p.runtime == "fast"
    assert "Gone needs" in p.why_runtime and "registry order" in p.why_runtime


def test_runtime_needs_file_must_exist(world):
    (world["tmp"] / "bin" / "libneeded.so").unlink()
    p = plan_for(world, "moe")
    assert p.runtime == "slow"        # "fast" lacks its needs file


def test_models_own_runtime_list_is_used(world):
    p = plan_for(world, "small")
    assert p.runtime == "fast" and "model's own list" in p.why_runtime


def test_no_usable_runtime(world):
    world["reg"]["moe"]["runtimes"] = ["gone"]
    with pytest.raises(sm.ServeError, match="no llama-server build can run here.*Gone needs"):
        plan_for(world, "moe")


def test_runtime_override(world):
    p = plan_for(world, "moe", runtime="slow")
    assert p.runtime == "slow" and "--runtime slow" in p.why_runtime


def test_smallest_covering_placement(world):
    p = plan_for(world, "moe", ctx=16384)
    assert p.place["ctx"] == 32768            # rows are 32768 and 65536; the smaller one covers 16384
    assert "-ncmoe" in p.argv and p.argv[p.argv.index("-ncmoe") + 1] == "25"
    p = plan_for(world, "moe", ctx=40000)
    assert p.place["ctx"] == 65536
    assert p.argv[p.argv.index("-ncmoe") + 1] == "30"


def test_no_covering_placement_leaves_it_to_llama_cpp(world):
    p = plan_for(world, "moe", ctx=131072)
    assert p.place is None
    assert "-ngl" not in p.argv and "--fit" not in p.argv and "-ncmoe" not in p.argv
    assert any("no measured placement" in w for w in p.warnings)


def test_no_placement_for_runtime_at_all(world):
    p = plan_for(world, "plain")
    assert p.place is None and "-ngl" not in p.argv


def test_max_ctx_is_enforced(world):
    with pytest.raises(sm.ServeError, match="at most 32,768"):
        plan_for(world, "small", ctx=65536)


def test_parse_ctx():
    assert sm.parse_ctx("16k") == 16384 and sm.parse_ctx("16384") == 16384 and sm.parse_ctx("32K") == 32768
    with pytest.raises(sm.ServeError):
        sm.parse_ctx("lots")
    with pytest.raises(sm.ServeError):
        sm.parse_ctx("10")


# ---- the command line -----------------------------------------------------------------------------


def flag(argv, name):
    return argv[argv.index(name) + 1]


def test_command_for_an_moe_with_placement(world):
    p = plan_for(world, "moe", port=8085, mmproj="none")
    a = p.argv
    assert a[0] == str(world["exe"])
    assert a[1:3] == ["-m", world["reg"]["moe"]["file"]]
    assert flag(a, "-c") == "16384" and flag(a, "-np") == "1" and flag(a, "--cache-ram") == "0"
    assert flag(a, "--host") == "127.0.0.1" and flag(a, "--port") == "8085"
    assert flag(a, "--reasoning") == "auto" and flag(a, "--temp") == "0" and flag(a, "--seed") == "42"
    assert flag(a, "-fa") == "on" and flag(a, "-b") == "2048" and flag(a, "-ub") == "512"
    assert flag(a, "-t") == "5" and flag(a, "-tb") == "5"       # the placement's threads beat the model's
    assert flag(a, "-ngl") == "99" and flag(a, "--fit") == "off" and flag(a, "-ncmoe") == "25"
    assert flag(a, "-lm") == "none"                              # CPU experts: llama.cpp's advice
    assert "--mmproj" not in a and "-ctk" not in a and "--chat-template-kwargs" not in a


def test_command_for_a_dense_model_with_extras(world):
    a = plan_for(world, "plain", mmproj="none").argv
    assert flag(a, "-fa") == "off" and flag(a, "-b") == "1024"
    assert flag(a, "-ctk") == "q8_0" and flag(a, "-ctv") == "q8_0"
    assert a[-1] == "--no-warmup"
    assert "-lm" not in a                                        # no ncmoe and no load_mode


def test_load_mode_and_threads_batch_from_registry(world):
    a = plan_for(world, "big", mmproj="none").argv
    assert flag(a, "-lm") == "mmap" and flag(a, "-tb") == "12" and flag(a, "-ub") == "256" and flag(a, "-t") == "4"


def test_environment_is_scrubbed_and_runtime_env_added(world):
    environ = {"LLAMA_ARG_N_GPU_LAYERS": "5", "GGML_VK_X": "1", "HSA_FOO": "2", "HIP_VISIBLE_DEVICES": "0",
               "ROCR_VISIBLE_DEVICES": "0", "PATH": "/usr/bin", "HOME": "/h"}
    p = plan_for(world, "moe", environ=environ)
    assert p.env_removed == ["GGML_VK_X", "HIP_VISIBLE_DEVICES", "HSA_FOO", "LLAMA_ARG_N_GPU_LAYERS", "ROCR_VISIBLE_DEVICES"]
    assert p.env["PATH"] == "/usr/bin" and "LLAMA_ARG_N_GPU_LAYERS" not in p.env and "HSA_FOO" not in p.env
    assert p.env["HSA_X"] == "1"                                  # the runtime's own variables come back
    assert p.env_add["FAKE_DIR"] == str(world["tmp"] / "bin")     # {exe_dir} is expanded


def test_command_text_is_pasteable(world):
    p = plan_for(world, "moe", environ={"LLAMA_X": "1"}, mmproj=str(world["archive"] / "Qwen/Qwen4-30B-A3B/mmproj-BF16.gguf"))
    text = sm.format_command(p)
    assert text.startswith("env -u LLAMA_X FAKE_DIR=")
    assert "-ncmoe 25" in text and "--no-mmproj-offload" in text


# ---- thinking -------------------------------------------------------------------------------------


def test_thinking_defaults_and_template_defaults(world):
    assert plan_for(world, "moe").thinking == "off"
    big = plan_for(world, "big")
    assert big.thinking == "low"                       # a model with only a reasoning_effort level cannot be turned off
    assert flag(big.argv, "--chat-template-kwargs") == '{"reasoning_effort":"low"}'
    assert plan_for(world, "big", thinking="high").template_kwargs == {"reasoning_effort": "high"}
    off = plan_for(world, "big", thinking="off")
    assert any("cannot turn reasoning off" in w for w in off.warnings)


def test_registry_think_switches_become_server_defaults(world):
    assert plan_for(world, "switchy").template_kwargs == {"reasoning_effort": "none"}
    assert plan_for(world, "switchy", thinking="medium").template_kwargs == {"reasoning_effort": "high"}


# ---- picture readers ------------------------------------------------------------------------------


def test_mmproj_auto_prefers_archive_folder_and_named_file(world):
    # moe has two readers beside its archive copy: one named for the model, one bare. The named one wins.
    p = plan_for(world, "moe")
    assert p.can_read_pictures
    assert p.mmproj.path.name == "mmproj-Qwen4-30B-A3B-Q8_0.gguf"
    assert "beside the archive copy" in p.mmproj.note and "1 other match" in p.mmproj.note
    assert flag(p.argv, "--mmproj") == str(p.mmproj.path) and "--no-mmproj-offload" in p.argv


def test_mmproj_matches_size_exactly(world):
    p = plan_for(world, "small")            # E4B, with an E2B reader next door that must not match
    assert p.mmproj.path.name == "mmproj-gemma-9-E4B-it-BF16.gguf"


def test_mmproj_none_found(world):
    p = plan_for(world, "plain")
    assert not p.can_read_pictures and "no picture reader" in p.mmproj.note
    assert "--mmproj" not in p.argv and "NO: text only" in sm.picture_line(p)


def test_mmproj_bare_name_uses_folder_name(world):
    for f in (world["archive"] / "Qwen/Qwen4-30B-A3B").glob("mmproj-Qwen4*"):
        f.unlink()
    p = plan_for(world, "moe")
    assert p.mmproj.path.name == "mmproj-BF16.gguf"      # identity from its folder name


def test_mmproj_does_not_match_other_family_or_size(world):
    (world["archive"] / "Qwen/Qwen4-30B-A3B/mmproj-BF16.gguf").unlink()
    (world["archive"] / "Qwen/Qwen4-30B-A3B/mmproj-Qwen4-30B-A3B-Q8_0.gguf").unlink()
    (world["archive"] / "Qwen/Qwen4-30B-A3B/mmproj-Qwen4-7B-Q8_0.gguf").write_bytes(b"x")
    (world["archive"] / "Qwen/Qwen4-30B-A3B/mmproj-Other-30B-A3B-Q8_0.gguf").write_bytes(b"x")
    assert not plan_for(world, "moe").can_read_pictures


def test_mmproj_for_a_variant_names_the_base_match(world):
    world["reg"]["moe"]["file"] = str(world["models"] / "Qwen4-30B-A3B-FT-IQ2_S.gguf")
    (world["models"] / "Qwen4-30B-A3B-FT-IQ2_S.gguf").write_bytes(b"x")
    p = plan_for(world, "moe")
    assert p.can_read_pictures and "base model" in p.mmproj.note and "ft" in p.mmproj.note


def test_mmproj_none_and_path(world, tmp_path):
    p = plan_for(world, "moe", mmproj="none")
    assert not p.can_read_pictures and "--mmproj" not in p.argv
    f = tmp_path / "mine.gguf"
    f.write_bytes(b"x" * 10)
    p = plan_for(world, "plain", mmproj=str(f))
    assert p.can_read_pictures and flag(p.argv, "--mmproj") == str(f)
    with pytest.raises(sm.ServeError, match="not found"):
        plan_for(world, "plain", mmproj=str(tmp_path / "absent.gguf"))


def test_mmproj_on_gpu(world):
    assert "--no-mmproj-offload" not in plan_for(world, "moe", mmproj_on_gpu=True).argv


def test_unavailable_archive_is_reported_not_fatal(world):
    p = plan_for(world, "plain", roots=(world["tmp"] / "unplugged",))
    assert not p.can_read_pictures and "is not available" in p.mmproj.note


def test_name_tokens():
    assert sm.name_tokens("gemma-4-26B-A4B-it-UD-Q4_K_M") == ["gemma", "4", "26b", "a4b"]
    assert sm.name_tokens("mmproj-Qwen3.6-35B-A3B-Q8_0") == ["qwen3", "6", "35b", "a3b"]
    assert sm.name_tokens("Mistral-Small-4-119B-2603-UD-Q4_K_XL-00001-of-00003") == ["mistral", "small", "4", "119b", "2603"]
    assert sm.name_tokens("mmproj-BF16") == []
    assert sm.name_tokens("Qwen3.8-27B-GSQ-RCO-IQ2_S") == ["qwen3", "8", "27b", "gsq", "rco"]


# ---- checks ---------------------------------------------------------------------------------------


def test_everything_fits(world):
    p = plan_for(world, "moe")
    assert p.problems == []
    text = sm.describe(p)
    assert "Checks passed" in text and "WILL NOT START" not in text


def test_not_enough_ram_names_the_other_server(world, monkeypatch):
    monkeypatch.setattr(sm, "mem_available_mib", lambda: 20_000)
    monkeypatch.setattr(sm, "model_servers", lambda exclude=(): [(4242, "strata-host", 80_000)])
    p = plan_for(world, "big")
    assert any("not enough free RAM" in x for x in p.problems)
    assert any("another model server is running" in x and "strata launch --stop" in x for x in p.problems)
    assert "WILL NOT START" in sm.describe(p)


def test_not_enough_vram(world, monkeypatch):
    monkeypatch.setattr(sm, "vram_mib", lambda: (12_000, 11_800))
    p = plan_for(world, "moe")
    assert any("not enough free VRAM" in x for x in p.problems)


def test_unmeasured_placement_warns_when_gpu_is_full(world, monkeypatch):
    monkeypatch.setattr(sm, "vram_mib", lambda: (12_000, 11_800))
    p = plan_for(world, "big")
    assert not any("VRAM" in x for x in p.problems)
    assert any("only 200 MiB free" in w for w in p.warnings)


def test_missing_model_file_and_shard_sizes(world):
    assert len(sm.model_files(world["reg"]["big"])) == 2
    assert sm.file_size_bytes(world["reg"]["big"]) == 2000
    (world["models"] / "plain-7B-Q4_K_M.gguf").unlink()
    assert any("model file not found" in x for x in plan_for(world, "plain").problems)


def test_port_in_use_and_reserved_ports(world, monkeypatch):
    monkeypatch.setattr(sm, "port_in_use", lambda port, host="127.0.0.1": True)
    assert any("already in use" in x for x in plan_for(world, "plain").problems)
    monkeypatch.setattr(sm, "port_in_use", lambda port, host="127.0.0.1": False)
    assert any("Strata" in x for x in plan_for(world, "plain", port=8080).problems)
    assert any("Ollama" in x for x in plan_for(world, "plain", port=11434).problems)


def test_port_in_use_real_socket():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        assert sm.port_in_use(s.getsockname()[1])


def test_ram_need_includes_the_picture_reader(world):
    p = plan_for(world, "moe", mmproj=str(world["archive"] / "Qwen/Qwen4-30B-A3B/mmproj-BF16.gguf"))
    assert any(line.startswith("RAM:") and "11,000 MiB" in line for line in p.memory_lines)


# ---- show and start through main() ----------------------------------------------------------------


def run_main(world, *args):
    return sm.main(["--registry", str(world["path"]), *args])


def test_show_prints_and_starts_nothing(world, monkeypatch, capsys):
    monkeypatch.setattr(sm, "run_server", lambda plan: pytest.fail("show must not start a server"))
    monkeypatch.setattr(sm, "MMPROJ_ROOTS", world["roots"])
    assert run_main(world, "show", "moe", "--ctx", "16k", "--port", "8090") == 0
    out = capsys.readouterr().out
    assert "--port 8090" in out and "Command:" in out and "Memory:" in out
    assert "YES:" in out


def test_start_refuses_when_checks_fail(world, monkeypatch, capsys):
    monkeypatch.setattr(sm, "mem_available_mib", lambda: 1_000)
    monkeypatch.setattr(sm, "run_server", lambda plan: pytest.fail("must not start"))
    assert run_main(world, "start", "plain", "--mmproj", "none") == 1
    assert "Not starting" in capsys.readouterr().err


def test_start_runs_the_fake_server_with_the_scrubbed_environment(world, monkeypatch, capfd):
    monkeypatch.setenv("LLAMA_ARG_THREADS", "99")
    rc = run_main(world, "start", "moe", "--mmproj", "none", "--port", "8123")
    assert rc == 0
    out = capfd.readouterr().out
    reported = json.loads(out[out.index("{"):])
    assert reported["argv"][reported["argv"].index("--port") + 1] == "8123"
    assert "LLAMA_ARG_THREADS" not in reported["env"]
    assert reported["env"]["HSA_X"] == "1" and reported["env"]["FAKE_DIR"].endswith("bin")


def test_start_force_overrides_a_failed_check(world, monkeypatch, capfd):
    monkeypatch.setattr(sm, "mem_available_mib", lambda: 1_000)
    assert run_main(world, "start", "plain", "--mmproj", "none", "--force") == 0
    assert '"argv"' in capfd.readouterr().out


def test_start_failure_to_execute_is_a_clear_error(world, monkeypatch, capsys):
    monkeypatch.setattr(sm.shutil, "which", lambda name: None)    # no setpriv wrapper
    world["exe"].chmod(0o644)                                     # present but not executable
    rc = run_main(world, "start", "moe", "--mmproj", "none", "--force")
    assert rc == 2
    assert "could not start" in capsys.readouterr().err


# ---- harness configs ------------------------------------------------------------------------------


def write(world, key, tmp_path, **kw):
    p = plan_for(world, key, **kw)
    path = sm.write_config(p, tmp_path / "cfg")
    return p, path


def test_config_with_pictures_loads(world, tmp_path):
    p, path = write(world, "moe", tmp_path, port=8099)
    cfg = load_config(path)
    assert cfg.model.base_url == "http://127.0.0.1:8099/v1"
    assert cfg.model.name == "Qwen4-30B-A3B-Q4_K_M"
    assert cfg.model.temperature == 0.2 and cfg.model.max_tokens == 300
    assert cfg.model.thinking == "off" and cfg.model.thinking_style == "chat_template_kwargs"
    assert cfg.model.json_schema is True
    assert cfg.help.preset == "baseline" and cfg.help.screenshot
    assert cfg.run.scenario == "S1" and cfg.run.trials == 3 and cfg.run.base_seed == 1000
    # the paths point at the repository root from configs/models/ (two levels up from the file)
    assert cfg.run.rom_path == (tmp_path / "cfg" / ".." / ".." / "Pokemon Fire Red.gba").resolve()
    assert cfg.run.runs_dir == (tmp_path / "cfg" / ".." / ".." / "runs").resolve()
    assert sm.validate_config(path) == ""


def test_config_text_only_without_a_reader(world, tmp_path):
    p, path = write(world, "plain", tmp_path)
    cfg = load_config(path)
    assert cfg.help.preset == "text_only" and not cfg.help.screenshot and cfg.help.ram_facts
    assert "none found" in path.read_text()


def test_config_for_a_thinking_model(world, tmp_path):
    p, path = write(world, "big", tmp_path)
    cfg = load_config(path)
    assert cfg.model.thinking == "low" and cfg.model.max_tokens == 1500
    assert cfg.model.json_schema is False and cfg.model.request_timeout_s == 600.0
    assert "cannot turn reasoning off" in path.read_text()


def test_config_hint_overrides_schema(world, tmp_path, monkeypatch):
    monkeypatch.setitem(sm.CONFIG_HINTS, "moe", {"json_schema": False, "note": "unchecked template"})
    p, path = write(world, "moe", tmp_path)
    assert load_config(path).model.json_schema is False
    assert "unchecked template" in path.read_text()


def test_write_config_through_main(world, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sm, "MMPROJ_ROOTS", world["roots"])
    out = tmp_path / "out"
    assert run_main(world, "show", "small", "--write-config", "--config-dir", str(out), "--port", "8082") == 0
    text = capsys.readouterr().out
    assert "loads with load_config" in text
    assert (out / "small.toml").is_file()


def test_sizes():
    assert sm.human_size(None) == "-" and sm.human_size(5_500_000_000) == "5.5 GB" and sm.human_size(2_000_000) == "2 MB"


# ---- parallel slots (WP6.4) -----------------------------------------------------------------------


def test_one_slot_is_unchanged(world):
    p = plan_for(world, "small", mmproj="none")
    assert flag(p.argv, "-c") == "16384" and flag(p.argv, "-np") == "1" and "--kv-unified" not in p.argv
    assert p.server_ctx == 16384 and p.parallel == 1
    assert not any("slots" in w for w in p.warnings)
    assert "slots" not in sm.describe(p)


def test_parallel_scales_c_and_keeps_ctx_per_run(world):
    p = plan_for(world, "small", mmproj="none", parallel=2)
    assert flag(p.argv, "-c") == "32768" and flag(p.argv, "-np") == "2"
    assert "--kv-unified" not in p.argv
    assert p.ctx == 16384 and p.server_ctx == 32768
    # the placement row is still the one for one run's ctx, so -ngl stays
    assert flag(p.argv, "-ngl") == "99" and p.place["ctx"] == 16384


def test_parallel_says_no_placement_covers_it(world):
    p = plan_for(world, "small", mmproj="none", parallel=2)
    assert any("2 slots" in w and "no measured placement covers" in w and "assume one slot" in w for w in p.warnings)
    out = sm.describe(p)
    assert "2 slots (-np 2), -c 32768 (16384 each)" in out and "WARNING: 2 slots" in out


def test_kv_unified_keeps_c_as_given(world):
    p = plan_for(world, "small", mmproj="none", parallel=2, kv_unified=True, ctx=24576)
    assert flag(p.argv, "-c") == "24576" and flag(p.argv, "-np") == "2" and "--kv-unified" in p.argv
    assert p.server_ctx == 24576
    assert "share one KV pool of 24576" in " ".join(p.warnings)
    assert "--kv-unified" in sm.describe(p)


def test_parallel_checks_are_not_refusals(world):
    p = plan_for(world, "small", mmproj="none", parallel=4)
    assert p.problems == [] and flag(p.argv, "-c") == str(4 * 16384)


def test_parallel_bad_values(world):
    with pytest.raises(sm.ServeError, match="1 or more"):
        plan_for(world, "small", parallel=0)
    with pytest.raises(sm.ServeError, match="needs --parallel 2"):
        plan_for(world, "small", kv_unified=True)


def test_max_ctx_applies_per_run_not_to_the_total(world):
    # "small" allows 32768 context; two slots of 32768 are fine (c = 65536), one slot of 40000 is not
    assert flag(plan_for(world, "small", mmproj="none", ctx=32768, parallel=2).argv, "-c") == "65536"
    with pytest.raises(sm.ServeError):
        plan_for(world, "small", ctx=40000, parallel=2)


def test_parallel_through_main(world, monkeypatch, capsys):
    monkeypatch.setattr(sm, "run_server", lambda plan: pytest.fail("show must not start a server"))
    monkeypatch.setattr(sm, "MMPROJ_ROOTS", world["roots"])
    assert run_main(world, "show", "small", "--ctx", "16k", "--parallel", "2") == 0
    out = capsys.readouterr().out
    assert "-c 32768" in out and "-np 2" in out
    assert run_main(world, "show", "small", "--kv-unified") == 2   # needs --parallel
