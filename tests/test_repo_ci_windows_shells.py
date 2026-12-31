from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "repo-ci.yml"
WIN_SUFFIX = " (Windows)"
LINUX_IF = "runner.os != 'Windows'"
WINDOWS_IF = "runner.os == 'Windows'"
CLEANUP_LINUX_IF = "always() && runner.environment == 'self-hosted' && runner.os != 'Windows'"
CLEANUP_WINDOWS_IF = "always() && runner.environment == 'self-hosted' && runner.os == 'Windows'"
SHELL_PAIRS = {
    "bash": r"C:\PROGRA~1\Git\bin\bash.exe --noprofile --norc -eo pipefail {0}",
    "python3 {0}": "python {0}",
}
TESTS_NAME = "Tests (repo's own entry; none found is a failure)"
PROBE = "if python3 -c 'import sys' >/dev/null 2>&1; then PY=python3; else PY=python; fi"


def shell_steps():
    doc = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    steps = []
    for job in doc["jobs"].values():
        for step in job.get("steps", []):
            if "shell" in step:
                steps.append(step)
    return steps


def pairs():
    steps = shell_steps()
    by_name = {}
    for step in steps:
        by_name.setdefault(step["name"], []).append(step)
    assert all(len(v) == 1 for v in by_name.values())
    linux = [s for s in steps if not s["name"].endswith(WIN_SUFFIX)]
    windows = [s for s in steps if s["name"].endswith(WIN_SUFFIX)]
    assert linux and windows
    assert sorted(s["name"] + WIN_SUFFIX for s in linux) == sorted(s["name"] for s in windows)
    return [(s, by_name[s["name"] + WIN_SUFFIX][0]) for s in linux]


def test_every_shell_step_has_linux_windows_pair():
    found = pairs()
    names = [linux["name"] for linux, _ in found]
    assert TESTS_NAME in names
    assert any(n.startswith("Clean up") for n in names)


def test_pairs_have_identical_run_and_env():
    for linux, windows in pairs():
        assert "run" in linux
        assert linux["run"] == windows["run"], linux["name"]
        assert linux.get("env", {}) == windows.get("env", {}), linux["name"]


def test_pairs_have_exact_os_guards():
    for linux, windows in pairs():
        if linux["name"].startswith("Clean up"):
            assert linux["if"] == CLEANUP_LINUX_IF, linux["name"]
            assert windows["if"] == CLEANUP_WINDOWS_IF, windows["name"]
        else:
            assert linux["if"] == LINUX_IF, linux["name"]
            assert windows["if"] == WINDOWS_IF, windows["name"]
        assert linux["if"].replace(LINUX_IF, WINDOWS_IF) == windows["if"]


def test_pairs_have_os_matched_shells():
    for linux, windows in pairs():
        assert linux["shell"] in SHELL_PAIRS, linux["name"]
        assert windows["shell"] == SHELL_PAIRS[linux["shell"]], windows["name"]


def test_tests_step_probes_python3_before_fallback():
    found = {linux["name"]: (linux, windows) for linux, windows in pairs()}
    linux, windows = found[TESTS_NAME]
    for step in (linux, windows):
        run = step["run"]
        assert PROBE in run, step["name"]
        assert "command -v python3" not in run, step["name"]
        assert '"$RUNNER_TEMP/ci-venv/bin/activate"' in run, step["name"]
        assert '"$RUNNER_TEMP/ci-venv/Scripts/activate"' in run, step["name"]
        assert run.index(PROBE) < run.index("Scripts/activate")


def test_tests_step_runs_make_recipe_when_make_is_missing():
    found = {linux["name"]: (linux, windows) for linux, windows in pairs()}
    linux, windows = found[TESTS_NAME]
    for step in (linux, windows):
        run = step["run"]
        assert "if command -v make >/dev/null 2>&1; then" in run, step["name"]
        assert 'awk ' in run and "repo-ci-make-test.sh" in run, step["name"]
        assert "bash --noprofile --norc -e \"$RUNNER_TEMP/repo-ci-make-test.sh\"" in run, step["name"]
