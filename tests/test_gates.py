import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GATES = ROOT / "gates"
HEAD = "0123456789abcdef0123456789abcdef01234567"
OLD = "fedcba9876543210fedcba9876543210fedcba98"

SC_CFG = {
    "min_sha_chars": 40,
    "grader_logins": ["grader-login"],
    "gate_prefixes": [".github/", "scripts/check_", "scripts/test_"],
    "gate_files": ["scripts/grader.py", "scripts/test_grader.py"],
    "gate_basename_prefixes": [],
    "gate_suffixes": [],
    "run_dirs": ["scripts", "tools"],
    "run_detectors": ["run", "source", "uses"],
    "check_events": ["pull_request", "pull_request_target", "issue_comment"],
    "tier_line_risk": True,
    "post_check_run": True,
    "rerun_on_comment": True,
}
US_CFG = {
    "min_sha_chars": 40,
    "grader_logins": ["grader-login"],
    "gate_prefixes": [".github/", "tools/correction_loop/", "tools/checks/"],
    "gate_files": ["tools/ci-validate.py", "tools/no-comments.json"],
    "gate_basename_prefixes": ["check_", "test_"],
    "gate_suffixes": [".Tests.ps1"],
    "run_dirs": ["tools"],
    "run_detectors": ["run", "root", "dot"],
    "check_events": ["pull_request", "pull_request_target", "pull_request_review", "workflow_dispatch"],
    "tier_line_risk": False,
    "post_check_run": False,
    "rerun_on_comment": False,
}


def load(name):
    spec = importlib.util.spec_from_file_location("gate_" + name, GATES / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def grader():
    return load("grader")


def run_py(args, cwd, env=None):
    full = dict(os.environ, **(env or {}))
    return subprocess.run([sys.executable] + args, cwd=cwd, env=full, capture_output=True, text=True)


def git_repo(path, files):
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    for name, text in files.items():
        dest = path / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=path, check=True)


def test_no_comments_self_test():
    out = run_py([str(GATES / "check_no_comments.py"), "--self-test"], ROOT)
    assert out.returncode == 0, out.stdout + out.stderr


def test_no_comments_catches_planted_rust_and_python_comments(tmp_path):
    git_repo(tmp_path, {"src/lib.rs": "fn main() {}\n", "a.py": "x = 1\n"})
    clean = run_py([str(GATES / "check_no_comments.py"), "--all"], tmp_path)
    assert clean.returncode == 0, clean.stdout
    git_repo(tmp_path, {"src/lib.rs": "fn main() {} // planted\n", "a.py": "x = 1  # planted\n"})
    dirty = run_py([str(GATES / "check_no_comments.py"), "--all"], tmp_path)
    assert dirty.returncode == 1
    assert "src/lib.rs,line=1" in dirty.stdout and "a.py,line=1" in dirty.stdout


def test_no_comments_repo_config_adds_a_directive(tmp_path):
    cfg = tmp_path / "nc.json"
    cfg.write_text(json.dumps({
        "exempt_paths": [],
        "directives": [{"name": "marker", "pattern": "<!--[ \\t]*keep[ \\t]*-->", "max_line": None}],
        "self_test_cases": [],
    }), encoding="utf-8")
    repo = tmp_path / "r"
    repo.mkdir()
    git_repo(repo, {"a.xml": "<x>\n<!-- keep -->\n</x>\n"})
    assert run_py([str(GATES / "check_no_comments.py"), "--all"], repo).returncode == 1
    assert run_py([str(GATES / "check_no_comments.py"), "--all"], repo, {"NO_COMMENTS_CONFIG": str(cfg)}).returncode == 0
    missing = run_py([str(GATES / "check_no_comments.py"), "--all"], repo, {"NO_COMMENTS_CONFIG": str(tmp_path / "none.json")})
    assert missing.returncode != 0


def test_gates_have_no_comments():
    out = run_py([str(GATES / "check_no_comments.py"), "--scan", "gates", "tests"], ROOT)
    assert out.stdout.strip().endswith("0 comment(s) found"), out.stdout


def test_pr_body_self_test(tmp_path):
    template = tmp_path / "t.md"
    template.write_text("For Dread:\nGrader: <seat or self-merge>\n", encoding="utf-8")
    out = run_py([str(GATES / "check_pr_body.py"), "--self-test", "--template", str(template)], ROOT)
    assert out.returncode == 0, out.stdout


def pr_body(doer="Auralith", grader_line="Hester (QA seat)", dread="Nothing, TEST: the seat merges.", repo="owner/caller"):
    return "\n".join([
        "For Dread: " + dread,
        "Issue: https://github.com/%s/issues/1" % repo,
        "",
        "Doer: " + doer,
        "Grader: " + grader_line,
        "",
        "Problem: one line",
        "Fix: one line",
        "Tested: pytest passed",
        "Not checked / Risk: none",
    ]) + "\n"


def body_rc(tmp_path, body, *flags, tier="TEST"):
    (tmp_path / "README.md").write_text("Repo tier: %s\n" % tier, encoding="utf-8")
    env = {"PR_BODY": body, "GITHUB_REPOSITORY": "owner/caller"}
    return run_py([str(GATES / "check_pr_body.py")] + list(flags), tmp_path, env)


def test_pr_body_reads_the_roster_file(tmp_path):
    assert body_rc(tmp_path, pr_body(doer="Marlo")).returncode == 0
    bad = body_rc(tmp_path, pr_body(doer="Priya"))
    assert bad.returncode == 1
    assert "Marlo" in bad.stdout and "Vesper" in bad.stdout


def test_lyska_doer_rejected_against_live_seats(tmp_path):
    roster = (ROOT / "seats.txt").read_text(encoding="utf-8")
    assert "Lyska" not in roster
    bad = body_rc(tmp_path, pr_body(doer="Lyska"))
    assert bad.returncode == 1
    assert "`Doer:` must name a current seat" in bad.stdout
    assert "Auralith" in bad.stdout
    assert "Nyx" not in bad.stdout
    assert "Lyska" not in bad.stdout


def test_pr_body_full_names_only_with_flag(tmp_path):
    body = pr_body(doer="Calla Wrenfield (Legal seat)")
    assert body_rc(tmp_path, body).returncode == 1
    assert body_rc(tmp_path, body, "--full-names").returncode == 0


def test_pr_body_prod_on_test_only_with_flag(tmp_path):
    body = pr_body(dread="Merge (PROD).")
    assert body_rc(tmp_path, body).returncode == 0
    assert body_rc(tmp_path, body, "--test-tier-no-prod").returncode == 1
    assert body_rc(tmp_path, body, "--test-tier-no-prod", tier="PROD").returncode == 0


def test_pr_body_planted_failures(tmp_path):
    good = pr_body()
    for bad in (good.replace("Issue:", "Closes"), good.replace("Grader: Hester (QA seat)", "Grader: Lyska"), "", good + "Extra\n"):
        assert body_rc(tmp_path, bad).returncode == 1, bad
    assert body_rc(tmp_path, pr_body(repo="other/repo")).returncode == 1


def test_no_secrets_self_test():
    out = subprocess.run(["bash", str(GATES / "test_check_no_secrets.sh")], capture_output=True, text=True)
    assert out.returncode == 0, out.stdout + out.stderr


def test_config_rejects_unknown_and_missing_keys(grader):
    assert grader.parse_config(dict(SC_CFG)) and grader.parse_config(dict(US_CFG))
    with pytest.raises(grader.ConfigError):
        grader.parse_config(dict(SC_CFG, extra=1))
    with pytest.raises(grader.ConfigError):
        grader.parse_config({k: v for k, v in SC_CFG.items() if k != "run_dirs"})
    with pytest.raises(grader.ConfigError):
        grader.parse_config(dict(SC_CFG, run_detectors=["nope"]))
    with pytest.raises(grader.ConfigError):
        grader.parse_config(dict(SC_CFG, check_events=["push"]))
    with pytest.raises(grader.ConfigError):
        grader.parse_config(dict(SC_CFG, min_sha_chars=True))


def a_pr(state="open", head=HEAD):
    return {"number": 7, "state": state, "user": {"login": "x", "type": "User"},
            "head": {"sha": head, "ref": "b", "repo": {"full_name": "owner/repo"}}}


def a_comment(body, cid=1, at="2026-10-04T12:01:00Z", login="grader-login", assoc="OWNER"):
    return {"id": cid, "user": {"login": login, "type": "User"}, "author_association": assoc,
            "created_at": at, "updated_at": at, "body": body, "html_url": "u%d" % cid}


def evaluate(grader, cfg, comments=(), files=None, pr=None, tier="TEST", root=None):
    items = grader.verdict_items([], list(comments))
    use = [{"filename": ".github/workflows/ci.yml"}] if files is None else files
    return grader.evaluate(pr or a_pr(), HEAD, items, cfg, files=use, tier=tier, root=root)


@pytest.mark.parametrize("cfg", [SC_CFG, US_CFG])
def test_verdicts(grader, cfg, tmp_path):
    root = str(tmp_path)
    assert not evaluate(grader, cfg, root=root)["ok"]
    assert evaluate(grader, cfg, [a_comment("Grade: PASS " + HEAD)], root=root)["ok"]
    assert not evaluate(grader, cfg, [a_comment("Grade: PASS " + HEAD[:12])], root=root)["ok"]
    assert not evaluate(grader, cfg, [a_comment("Grade: PASS " + OLD)], root=root)["ok"]
    assert not evaluate(grader, cfg, [a_comment("Grade: PASS " + HEAD, login="someone")], root=root)["ok"]
    assert not evaluate(grader, cfg, [a_comment("Grade: PASS " + HEAD, assoc="NONE")], root=root)["ok"]
    later_fail = [a_comment("Grade: PASS " + HEAD, 1), a_comment("Grade: FAIL - x " + HEAD, 2, "2026-10-04T12:05:00Z")]
    assert "is FAIL" in evaluate(grader, cfg, later_fail, root=root)["reason"]
    assert not evaluate(grader, cfg, [a_comment("Grade: PASS " + HEAD)], pr=a_pr(state="closed"), root=root)["ok"]
    assert not evaluate(grader, cfg, [a_comment("Grade: PASS " + HEAD)], pr=a_pr(head=OLD), root=root)["ok"]
    assert evaluate(grader, cfg, files=[{"filename": "src/x.rs"}], root=root)["ok"]
    assert not evaluate(grader, cfg, files=[], tier="PROD", root=root)["ok"]
    assert not evaluate(grader, cfg, files=[{"filename": "docs/secret.md"}], root=root)["ok"]


def gate(grader, cfg, path, root):
    return grader.is_gate_path(path, cfg, root)


def test_gate_rules_follow_config(grader, tmp_path):
    root = str(tmp_path)
    assert gate(grader, SC_CFG, "scripts/check_x.py", root) and gate(grader, SC_CFG, "scripts/grader.py", root)
    assert not gate(grader, SC_CFG, "crates/a/src/test_support.rs", root)
    assert not gate(grader, SC_CFG, "tools/checks/new.py", root)
    assert gate(grader, US_CFG, "crates/a/src/test_support.rs", root)
    assert gate(grader, US_CFG, "tools/checks/new.py", root) and gate(grader, US_CFG, "tools/x.Tests.ps1", root)
    assert not gate(grader, US_CFG, "scripts/grader.py", root)
    patch = [{"filename": "README.md", "patch": "-Repo tier: TEST\n+Repo tier: PROD\n"}]
    assert grader.risk_reasons(patch, "TEST", SC_CFG, root) == ["changes the repo tier line"]
    assert grader.risk_reasons(patch, "TEST", US_CFG, root) == []


def test_ci_run_detectors_follow_config(grader, tmp_path):
    tree = {
        ".github/workflows/w.yml": "run: python3 scripts/outer.py\nrun: bash tools/a.sh\nuses: ./scripts/act/action.yml\n",
        "scripts/outer.py": "",
        "scripts/act/action.yml": "run: python3 scripts/from_action.py\n",
        "scripts/from_action.py": "",
        "tools/a.sh": ". scripts/sourced.sh\n. \"$ROOT/tools/b.sh\"\n",
        "scripts/sourced.sh": "",
        "tools/b.sh": "",
    }
    for name, text in tree.items():
        dest = tmp_path / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
    sc = grader.ci_run_paths(SC_CFG, str(tmp_path))
    us = grader.ci_run_paths(US_CFG, str(tmp_path))
    assert {"scripts/outer.py", "scripts/act/action.yml", "scripts/from_action.py", "tools/a.sh", "scripts/sourced.sh"} <= sc
    assert "tools/b.sh" not in sc
    assert us == {"tools/a.sh", "tools/b.sh"}


class FakeApi:
    def __init__(self, pr, comments=(), runs=()):
        self.repo = "owner/repo"
        self.pr = pr
        self.comments = list(comments)
        self.runs = list(runs)
        self.posts = []

    def get(self, path):
        if "/actions/workflows/" in path:
            return {"workflow_runs": self.runs}
        return self.pr

    def paged(self, path, key=None, limit=2000):
        if path.endswith("/comments"):
            return self.comments
        if path.endswith("/files"):
            return [{"filename": ".github/workflows/ci.yml"}]
        return []

    def post(self, path, body):
        self.posts.append((path, body))


def test_check_posts_and_reruns_only_when_configured(grader, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    run = {"id": 5, "status": "completed", "conclusion": "failure", "head_sha": HEAD, "event": "pull_request_target"}
    payload = {"issue": {"number": 7, "pull_request": {}}, "comment": {"body": "Grade: PASS " + HEAD}}
    api = FakeApi(a_pr(), [a_comment("Grade: PASS " + HEAD)], [run])
    assert grader.check(api, SC_CFG, "issue_comment", payload)["ok"]
    assert [p for p, _ in api.posts] == ["/repos/owner/repo/check-runs", "/repos/owner/repo/actions/runs/5/rerun"]
    with pytest.raises(SystemExit):
        grader.check(FakeApi(a_pr()), US_CFG, "issue_comment", payload)
    api = FakeApi(a_pr(), [a_comment("Grade: PASS " + HEAD)])
    assert grader.check(api, US_CFG, "pull_request", {"pull_request": {"number": 7, "head": {"sha": HEAD}}})["ok"]
    assert api.posts == []
    with pytest.raises(SystemExit):
        grader.target("pull_request_review", {"pull_request": {"number": 7}}, SC_CFG["check_events"])


def test_relay_reruns_or_dispatches(grader):
    payload = {"action": "created", "issue": {"number": 7, "pull_request": {}}, "comment": {"body": "Verdict: PASS " + HEAD}}
    runs = [{"id": 41, "event": "pull_request", "status": "completed", "head_sha": HEAD, "created_at": "a"}]
    api = FakeApi(a_pr(), runs=runs)
    assert grader.relay(api, "issue_comment", payload)["action"] == "rerun"
    assert api.posts == [("/repos/owner/repo/actions/runs/41/rerun", {})]
    api = FakeApi(a_pr())
    assert grader.relay(api, "issue_comment", payload)["action"] == "dispatched"
    assert grader.relay(api, "issue_comment", dict(payload, comment={"body": "ok"}))["action"] == "skipped"


def test_grader_cli_needs_a_valid_config(tmp_path):
    bad = tmp_path / "g.json"
    bad.write_text("{}", encoding="utf-8")
    event = tmp_path / "e.json"
    event.write_text("{}", encoding="utf-8")
    out = run_py([str(GATES / "grader.py"), "check", "--config", str(bad), "--event", str(event), "--event-name", "pull_request"], tmp_path)
    assert out.returncode != 0 and "missing key(s)" in (out.stdout + out.stderr)


def test_pr_body_full_grader_name_only_with_flag(tmp_path):
    body = pr_body(grader_line="Hester Quill")
    assert body_rc(tmp_path, body).returncode == 1
    assert body_rc(tmp_path, body, "--full-names").returncode == 0
