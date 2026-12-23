"""uv_exec.sh against a REAL uv on a throwaway cache, project and script, with its cache and environments under tmp.

The claim under test: a program started by uv_exec.sh holds no uv cache lock, so `uv cache prune`
succeeds while it runs. The positive control starts the same program with plain `uv run` and must see
prune refused, which proves the probe can see a holder at all.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

HELPER = Path(__file__).resolve().parents[1] / "uv_exec.sh"
LOCK_TIMEOUT_S = "3"
UV_BUSY_RC = 2
UV_BUSY_STDERR = "when waiting for lock on"
# the program prints its pid, sys.prefix, argv and EXAMPLE_SETTING, then sleeps until killed
PROGRAM = (
    "import os, sys, time\n"
    "print(os.getpid(), sys.prefix, sys.argv[1:], os.environ.get('EXAMPLE_SETTING'), flush=True)\n"
    "time.sleep(60)\n"
)


@pytest.fixture
def env(tmp_path: Path) -> dict:
    config = tmp_path / "config"
    config.write_text(f"# test config\nscript_envs={tmp_path / 'script-envs'}\n")
    # a minimal env: pytest prints fixture values on failure, so the caller's secrets must not be in it
    return {
        "PATH": os.environ["PATH"],
        "HOME": os.environ["HOME"],
        "UV_CACHE_DIR": str(tmp_path / "cache"),
        "UV_EXEC_AF_CONFIG": str(config),
        "UV_PYTHON_DOWNLOADS": "never",
        "EXAMPLE_SETTING": "example-value",
        "UV_LOCK_TIMEOUT": LOCK_TIMEOUT_S,
    }


@pytest.fixture
def script(tmp_path: Path) -> Path:
    path = tmp_path / "prog.py"
    path.write_text('# /// script\n# requires-python = ">=3.10"\n# dependencies = []\n# ///\n' + PROGRAM)
    return path


@pytest.fixture
def project(tmp_path: Path, env: dict) -> Path:
    root = tmp_path / "proj"
    root.mkdir()
    (root / "pyproject.toml").write_text(
        '[project]\nname = "proj"\nversion = "0"\nrequires-python = ">=3.10"\ndependencies = []\n'
        "[tool.uv]\npackage = false\n"
    )
    (root / "prog.py").write_text(PROGRAM)
    subprocess.run(["uv", "lock", "--quiet", "--project", str(root)], check=True, env=env)
    return root


def _start(argv: list[str], env: dict, cwd: Path) -> tuple[subprocess.Popen, list[str]]:
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env, cwd=cwd)
    line = proc.stdout.readline().split(" ", 2)  # pid, prefix, then argv repr + setting
    if not line or not line[0].isdigit():
        proc.kill()
        pytest.fail(f"program did not start: {proc.stderr.read()[-800:]}")
    return proc, line


def _prune(env: dict) -> subprocess.CompletedProcess:
    return subprocess.run(["uv", "cache", "prune"], capture_output=True, text=True, env=env, timeout=60)


def _stop(proc: subprocess.Popen) -> None:
    proc.kill()
    proc.wait(timeout=10)


# ----- control: plain `uv run` holds the lock, and the probe sees it -------------------------------
def test_plain_uv_run_script_blocks_prune_control(script: Path, env: dict, tmp_path: Path) -> None:
    proc, _ = _start(["uv", "run", "--quiet", "--script", str(script)], env, tmp_path)
    try:
        pruned = _prune(env)
    finally:
        _stop(proc)
    assert pruned.returncode == UV_BUSY_RC and UV_BUSY_STDERR in pruned.stderr, (
        f"control broken: plain uv run did not block prune (rc={pruned.returncode}) -- the probe proves nothing"
    )


@pytest.mark.parametrize("flags", [[], ["--no-sync", "--frozen"]])
def test_plain_uv_run_project_blocks_prune_control(project: Path, env: dict, tmp_path: Path, flags: list[str]) -> None:
    subprocess.run(["uv", "sync", "--quiet", "--project", str(project)], check=True, env=env)
    argv = ["uv", "run", "--quiet", *flags, "--project", str(project), "python", str(project / "prog.py")]
    proc, _ = _start(argv, env, tmp_path)
    try:
        pruned = _prune(env)
    finally:
        _stop(proc)
    assert pruned.returncode == UV_BUSY_RC and UV_BUSY_STDERR in pruned.stderr, pruned.stderr


# ----- script mode ---------------------------------------------------------------------------------
def test_script_mode_holds_no_lock_and_lives_outside_cache(script: Path, env: dict, tmp_path: Path) -> None:
    proc, (pid, prefix, rest) = _start(["bash", str(HELPER), "script", str(script), "a", "b c"], env, tmp_path)
    try:
        pruned = _prune(env)
        assert pruned.returncode == 0, f"if uv_exec.sh script holds uv's cache lock then broken: {pruned.stderr}"
        assert int(pid) == proc.pid, "if uv_exec.sh leaves a uv (or bash) parent instead of exec'ing then broken"
        assert prefix.startswith(str(tmp_path / "script-envs")), f"if the script env is inside the uv cache then broken: {prefix}"
        assert Path(prefix, "bin", "python").exists(), "if prune deletes the running script's env then broken"
        assert "['a', 'b c']" in rest and "example-value" in rest, f"if args or environment variables are lost then broken: {rest}"
    finally:
        _stop(proc)


def test_script_mode_reuses_one_env_per_script(env: dict, tmp_path: Path) -> None:
    quick = tmp_path / "quick.py"
    quick.write_text('# /// script\n# dependencies = []\n# ///\nprint("ran")\n')
    for _ in range(2):
        out = subprocess.run(["bash", str(HELPER), "script", str(quick)], env=env, timeout=120,
                             capture_output=True, text=True)
        assert out.returncode == 0 and out.stdout.strip() == "ran", out.stderr
    envs = list((tmp_path / "script-envs").iterdir())
    assert len(envs) == 1, f"if each start of one script makes a new env then broken: {envs}"


# ----- project mode --------------------------------------------------------------------------------
def test_project_mode_holds_no_lock(project: Path, env: dict, tmp_path: Path) -> None:
    argv = ["bash", str(HELPER), "project", str(project), "python", str(project / "prog.py"), "x"]
    proc, (pid, prefix, rest) = _start(argv, env, tmp_path)
    try:
        pruned = _prune(env)
        assert pruned.returncode == 0, f"if uv_exec.sh project holds uv's cache lock then broken: {pruned.stderr}"
        assert int(pid) == proc.pid, "if uv_exec.sh leaves a uv (or bash) parent instead of exec'ing then broken"
        assert Path(prefix).resolve() == (project / ".venv").resolve(), f"if project mode runs outside <project>/.venv then broken: {prefix}"
        assert "['x']" in rest, rest
    finally:
        _stop(proc)


def test_project_mode_refuses_a_stale_lock(project: Path, env: dict, tmp_path: Path) -> None:
    pyproject = project / "pyproject.toml"
    pyproject.write_text(pyproject.read_text().replace("dependencies = []", 'dependencies = ["six"]'))
    out = subprocess.run(["bash", str(HELPER), "project", str(project), "python", "-c", "print('ran')"],
                         capture_output=True, text=True, env=env, timeout=120)
    assert out.returncode != 0 and "ran" not in out.stdout, "if a stale uv.lock still starts the program then broken"
    assert "--locked" in out.stderr, f"if the start failed for a reason other than the stale lock then broken: {out.stderr}"


def test_project_mode_leaves_other_packages_in_a_shared_venv(project: Path, env: dict) -> None:
    subprocess.run(["uv", "sync", "--quiet", "--project", str(project)], check=True, env=env)
    subprocess.run(["uv", "pip", "install", "--quiet", "--python", str(project / ".venv"), "six"], check=True, env=env)
    out = subprocess.run(["bash", str(HELPER), "project", str(project), "python", "-c", "import six; print('kept')"],
                         capture_output=True, text=True, env=env, timeout=120)
    assert out.stdout.strip() == "kept", f"if a launch strips packages it did not ask for (a checkout's dev tools) then broken: {out.stderr}"


@pytest.mark.parametrize("entry, needle", [
    ("../bin/python", "not a path"),
    ("/bin/echo", "not a path"),
    (".", "is not in"),
])
def test_project_mode_refuses_an_entry_that_is_not_a_command_name(project: Path, env: dict, entry: str, needle: str) -> None:
    out = subprocess.run(["bash", str(HELPER), "project", str(project), entry, "ran"],
                         capture_output=True, text=True, env=env, timeout=120)
    assert out.returncode == 2 and needle in out.stderr and "ran" not in out.stdout, f"if a path or directory is started as an entry then broken: {out}"


# ----- config file ---------------------------------------------------------------------------------
@pytest.mark.parametrize("content, needle", [
    ("colour=blue\n", "unknown line"),
    ("script_envs=relative/dir\n", "must be an absolute path"),
    (None, "points to a missing file"),
])
def test_bad_config_exits_2(content: str | None, needle: str, script: Path, env: dict, tmp_path: Path) -> None:
    config = tmp_path / "bad-config"
    if content is not None:
        config.write_text(content)
    out = subprocess.run(["bash", str(HELPER), "script", str(script)], capture_output=True, text=True,
                         env={**env, "UV_EXEC_AF_CONFIG": str(config)}, cwd=tmp_path, timeout=60)
    assert out.returncode == 2 and needle in out.stderr, out


def test_default_location_without_a_config_file(env: dict, tmp_path: Path) -> None:
    quick = tmp_path / "quick.py"
    quick.write_text('# /// script\n# dependencies = []\n# ///\nimport sys\nprint(sys.prefix)\n')
    env = {k: v for k, v in env.items() if k != "UV_EXEC_AF_CONFIG"}
    env.update(XDG_CONFIG_HOME=str(tmp_path / "no-config"), XDG_STATE_HOME=str(tmp_path / "state"))
    out = subprocess.run(["bash", str(HELPER), "script", str(quick)], capture_output=True, text=True,
                         env=env, timeout=120)
    assert out.stdout.startswith(str(tmp_path / "state" / "uv-exec-af" / "script-envs")), out.stderr


def test_script_mode_without_home_names_the_fix(script: Path, env: dict, tmp_path: Path) -> None:
    bare = {k: v for k, v in env.items() if k not in ("HOME", "UV_EXEC_AF_CONFIG")}
    out = subprocess.run(["bash", str(HELPER), "script", str(script)], capture_output=True, text=True,
                         env=bare, cwd=tmp_path, timeout=60)
    assert out.returncode == 2 and "HOME is not set" in out.stderr, out


# ----- usage errors fail loud ----------------------------------------------------------------------
@pytest.mark.parametrize("argv, needle", [
    (["bogus"], "first argument must be project or script"),
    ([], "first argument must be project or script"),
    (["project"], "usage: uv_exec.sh project"),
    (["script", "/nonexistent/x.py"], "no script"),
])
def test_usage_errors_exit_2(argv: list[str], needle: str, env: dict, tmp_path: Path) -> None:
    out = subprocess.run(["bash", str(HELPER), *argv], capture_output=True, text=True, env=env, cwd=tmp_path)
    assert out.returncode == 2 and needle in out.stderr, f"if a usage error is not exit 2 naming it then broken: {out}"


def test_project_mode_missing_entry_exits_2(project: Path, env: dict, tmp_path: Path) -> None:
    out = subprocess.run(["bash", str(HELPER), "project", str(project), "no-such-entry"],
                         capture_output=True, text=True, env=env, cwd=tmp_path, timeout=120)
    assert out.returncode == 2 and "no-such-entry is not in" in out.stderr, out


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
