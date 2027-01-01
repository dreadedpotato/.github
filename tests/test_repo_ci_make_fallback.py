import os
import shutil
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "repo-ci.yml"
TESTS_NAME = "Tests (repo's own entry; none found is a failure)"
TOOLS = ("bash", "sh", "awk", "grep", "sed", "cat", "rm", "mkdir", "env", "ls", "cp", "touch", "uname", "dirname", "tr", "cut")

PASSING = "test:\n\techo ran > ran.txt\n"
FAILING = "test:\n\tfalse\n\techo after > after.txt\n"
DOLLAR = 'test:\n\t[ "$$RUNNER_TEMP" = "$EXPECTED_TEMP" ]\n\techo "$$HOME" > dollar.txt\n\t[ "$(cat dollar.txt)" = "$HOME" ]\n'
PREFIX = "test:\n\t@echo quiet > quiet.txt\n\t-false\n\t@-exit 3\n\t-+@echo mixed > mixed.txt\n\techo done > done.txt\n"
PREFIX_FAIL = "test:\n\t@echo quiet\n\t-true\n\texit 4\n"
PLUS = "test:\n\t+echo plus > plus.txt\n"


def load_tests_steps():
    doc = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    steps = [s for job in doc["jobs"].values() for s in job.get("steps", []) if s.get("name", "").startswith(TESTS_NAME)]
    assert len(steps) == 2
    return steps


def make_path(root, with_make):
    bindir = root / ("path-make" if with_make else "path-nomake")
    bindir.mkdir()
    for name in TOOLS:
        src = shutil.which(name)
        assert src, name
        (bindir / name).symlink_to(src)
    if with_make:
        real = shutil.which("make")
        assert real, "make is required to prove the make branch"
        wrapper = bindir / "make"
        wrapper.write_text('#!/bin/sh\necho "$@" >> "$MAKE_CALLS"\nexec "' + real + '" "$@"\n')
        wrapper.chmod(0o755)
    return str(bindir)


def run_step(step, root, makefile, with_make):
    repo = root / "repo"
    root.mkdir()
    repo.mkdir()
    (repo / "Makefile").write_text(makefile)
    runner_temp = root / "runner-temp"
    runner_temp.mkdir()
    calls = root / "make-calls"
    env = {
        "PATH": make_path(root, with_make),
        "HOME": str(root),
        "RUNNER_TEMP": str(runner_temp),
        "EXPECTED_TEMP": str(runner_temp),
        "MAKE_CALLS": str(calls),
        "GITHUB_STEP_SUMMARY": str(root / "summary"),
        "NO_TESTS_REASON": "",
    }
    proc = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step["run"]],
        cwd=repo, env=env, capture_output=True, text=True, timeout=120,
    )
    made = calls.read_text().split() if calls.exists() else []
    return proc, repo, made


def test_fallback_runs_recipe_and_reports_its_exit_code(tmp_path):
    for i, step in enumerate(load_tests_steps()):
        proc, repo, made = run_step(step, tmp_path / f"pass{i}", PASSING, False)
        assert proc.returncode == 0, (step["name"], proc.stdout, proc.stderr)
        assert (repo / "ran.txt").exists(), step["name"]
        assert made == [], step["name"]
        proc, repo, made = run_step(step, tmp_path / f"fail{i}", FAILING, False)
        assert proc.returncode == 1, (step["name"], proc.returncode, proc.stdout, proc.stderr)
        assert not (repo / "after.txt").exists(), step["name"]


def test_fallback_expands_double_dollar_like_make(tmp_path):
    for i, step in enumerate(load_tests_steps()):
        proc, repo, _ = run_step(step, tmp_path / f"dollar{i}", DOLLAR, False)
        assert proc.returncode == 0, (step["name"], proc.stdout, proc.stderr)
        assert (repo / "dollar.txt").read_text().strip() == str(tmp_path / f"dollar{i}")


def test_fallback_honours_at_and_dash_recipe_prefixes(tmp_path):
    for i, step in enumerate(load_tests_steps()):
        proc, repo, _ = run_step(step, tmp_path / f"prefix{i}", PREFIX, False)
        assert proc.returncode == 0, (step["name"], proc.returncode, proc.stdout, proc.stderr)
        for name in ("quiet.txt", "mixed.txt", "done.txt"):
            assert (repo / name).exists(), (step["name"], name)
        proc, _, _ = run_step(step, tmp_path / f"prefixfail{i}", PREFIX_FAIL, False)
        assert proc.returncode == 4, (step["name"], proc.returncode, proc.stdout, proc.stderr)


def test_fallback_runs_recipe_line_with_plus_prefix(tmp_path):
    for i, step in enumerate(load_tests_steps()):
        proc, repo, _ = run_step(step, tmp_path / f"plus{i}", PLUS, False)
        assert proc.returncode == 0, (step["name"], proc.returncode, proc.stdout, proc.stderr)
        assert (repo / "plus.txt").exists(), step["name"]
        assert (repo / "plus.txt").read_text() == "plus\n", step["name"]


def test_make_test_runs_when_make_exists(tmp_path):
    for i, step in enumerate(load_tests_steps()):
        proc, repo, made = run_step(step, tmp_path / f"makepass{i}", PASSING, True)
        assert proc.returncode == 0, (step["name"], proc.stdout, proc.stderr)
        assert (repo / "ran.txt").exists(), step["name"]
        assert "test" in made, (step["name"], made)
        proc, repo, made = run_step(step, tmp_path / f"makefail{i}", FAILING, True)
        assert proc.returncode != 0, (step["name"], proc.stdout, proc.stderr)
        assert "test" in made, (step["name"], made)
