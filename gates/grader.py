#!/usr/bin/env python3
import argparse
import functools
import glob
import json
import os
import re
import sys
import urllib.error
import urllib.request

TRUSTED = {"OWNER", "MEMBER", "COLLABORATOR"}
VERDICT_RX = re.compile(r"^(?:Grade: (PASS|FAIL)(?:\s-\s.*?)?|Verdict: (PASS|FAIL))\b(.*)$")
SHA_RX = re.compile(r"(?<![0-9A-Za-z])[0-9a-f]{7,40}(?![0-9A-Za-z])")
SOURCE_DIRS_RX = r"(?:^|[\n;&|])\s*(?:\.|source)\s+['\"]?((?:%s)/[\w./-]+)"
RUN_DIRS_RX = r"(?:python3?|bash|-File|--project)\s+[\"']?[^\s\"']*?((?:%s)/[\w./-]+)"
USES_RX = re.compile(r"uses:\s*['\"]?([^'\"\s]+)")
ROOT_RX = re.compile(r'ROOT / "tools"((?: / "[\w.-]+")+)')
DOT_RX = re.compile(r"(?:^\s*\.\s+.*?|Join-Path \$\w+ ')([\w.-]+\.(?:ps1|sh))\b", re.M)
TIER_LINE_RX = re.compile(r"^[-+]Repo tier:", re.M)
WORKFLOW_FILE = "grader.yml"
PR_RUN_EVENTS = ("pull_request", "pull_request_review")
MAX_RERUNS = 20
SAME_PR = "Fix it on this PR: push to this branch. Don't close and reopen a copy, and don't rerun with no change."
DETECTORS = ("run", "source", "uses", "root", "dot")
CHECK_EVENTS = ("pull_request", "pull_request_target", "pull_request_review", "issue_comment", "workflow_dispatch")
CONFIG_KEYS = {
    "min_sha_chars": int,
    "grader_logins": list,
    "gate_prefixes": list,
    "gate_files": list,
    "gate_basename_prefixes": list,
    "gate_suffixes": list,
    "run_dirs": list,
    "run_detectors": list,
    "check_events": list,
    "tier_line_risk": bool,
    "post_check_run": bool,
    "rerun_on_comment": bool,
}


class ConfigError(ValueError):
    pass


def parse_config(data, where="grader config"):
    if not isinstance(data, dict):
        raise ConfigError("%s must be a JSON object with keys %s" % (where, sorted(CONFIG_KEYS)))
    extra = sorted(set(data) - set(CONFIG_KEYS))
    missing = sorted(set(CONFIG_KEYS) - set(data))
    if extra:
        raise ConfigError("%s has unknown key(s) %s" % (where, extra))
    if missing:
        raise ConfigError("%s is missing key(s) %s" % (where, missing))
    for key, kind in CONFIG_KEYS.items():
        value = data[key]
        if kind is int and (isinstance(value, bool) or not isinstance(value, int) or value < 7 or value > 40):
            raise ConfigError("%s.%s must be an integer from 7 to 40, got %r" % (where, key, value))
        if kind is bool and not isinstance(value, bool):
            raise ConfigError("%s.%s must be true or false, got %r" % (where, key, value))
        if kind is list and (not isinstance(value, list) or not all(isinstance(v, str) and v for v in value)):
            raise ConfigError("%s.%s must be a list of non-empty strings, got %r" % (where, key, value))
    unknown = sorted(set(data["run_detectors"]) - set(DETECTORS))
    if unknown:
        raise ConfigError("%s.run_detectors has unknown name(s) %s; allowed: %s" % (where, unknown, list(DETECTORS)))
    unknown = sorted(set(data["check_events"]) - set(CHECK_EVENTS))
    if unknown:
        raise ConfigError("%s.check_events has unknown event(s) %s; allowed: %s" % (where, unknown, list(CHECK_EVENTS)))
    for name in data["run_dirs"]:
        if not re.fullmatch(r"[\w.-]+", name):
            raise ConfigError("%s.run_dirs entry %r must be one folder name" % (where, name))
    return data


def load_config(path):
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as error:
        raise SystemExit("Cannot read grader config %s: %s. Pass --config with the repo's grader JSON. %s" % (path, error, SAME_PR))
    try:
        return parse_config(data, path)
    except ConfigError as error:
        raise SystemExit("Invalid grader config: %s. Fix %s so it matches that error. %s" % (error, path, SAME_PR))


class ApiError(RuntimeError):
    def __init__(self, status, message):
        super().__init__("HTTP %s: %s" % (status, message))
        self.status = status


class Api:
    def __init__(self, repo, token=None, base=None):
        self.repo = repo
        self.token = token or os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
        self.base = (base or os.environ.get("GITHUB_API_URL") or "https://api.github.com").rstrip("/")

    def request(self, method, path, body=None):
        url = path if path.startswith("http") else self.base + path
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_unredirected_header("Authorization", "Bearer " + self.token)
        req.add_header("Accept", "application/vnd.github+json")
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        req.add_header("User-Agent", "org-grader")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                payload = resp.read()
        except urllib.error.HTTPError as err:
            detail = err.read().decode("utf-8", "replace")[:500]
            raise ApiError(err.code, detail) from None
        return json.loads(payload) if payload else None

    def get(self, path):
        return self.request("GET", path)

    def post(self, path, body):
        return self.request("POST", path, body)

    def paged(self, path, key=None, limit=2000):
        out = []
        sep = "&" if "?" in path else "?"
        page = 1
        while len(out) < limit:
            data = self.get("%s%sper_page=100&page=%d" % (path, sep, page))
            items = data.get(key, []) if key else data
            out.extend(items)
            if len(items) < 100:
                break
            page += 1
        return out


def parse_verdict(text):
    line = (text or "").replace("\r\n", "\n").lstrip().split("\n", 1)[0].strip()
    matched = VERDICT_RX.match(line)
    if not matched:
        return None
    return matched.group(1) or matched.group(2), SHA_RX.findall(matched.group(3))


def verdict_items(reviews, comments):
    items = []
    for review in reviews:
        items.append({
            "kind": "review",
            "id": review.get("id"),
            "user": review.get("user") or {},
            "association": review.get("author_association"),
            "at": review.get("submitted_at") or "",
            "body": review.get("body") or "",
            "url": review.get("html_url"),
            "state": review.get("state"),
        })
    for comment in comments:
        items.append({
            "kind": "comment",
            "id": comment.get("id"),
            "user": comment.get("user") or {},
            "association": comment.get("author_association"),
            "at": comment.get("updated_at") or comment.get("created_at") or "",
            "body": comment.get("body") or "",
            "url": comment.get("html_url"),
        })
    return [item for item in items if item["at"] and item.get("state") != "DISMISSED"]


def ignore_reason(item, cfg, head_sha):
    user = item["user"]
    login = user.get("login") or ""
    if user.get("type") == "Bot" or login.endswith("[bot]"):
        return "posted by a bot"
    if item["association"] not in TRUSTED:
        return "author association %s is not owner, member or collaborator" % item["association"]
    logins = cfg.get("grader_logins") or []
    if logins and login not in logins:
        return "%s is not in grader_logins" % login
    _verdict, shas = parse_verdict(item["body"])
    min_chars = int(cfg.get("min_sha_chars", 40))
    named = [sha for sha in shas if len(sha) >= min_chars]
    if not named:
        return "names no commit SHA of %d+ hex characters on the Grade line" % min_chars
    head = head_sha or ""
    if not any(head.startswith(sha) for sha in named):
        return "names %s, not the current head %s" % (", ".join(sha[:12] for sha in named), head[:12])
    return None


def local_use(spec, dirs):
    spec = (spec or "").strip().strip("'\"")
    if not spec or "@" in spec:
        return None
    if spec.startswith("./"):
        spec = spec[2:]
    if spec.startswith(tuple([".github/"] + [d + "/" for d in dirs])):
        return os.path.normpath(spec).replace(os.sep, "/")
    return None


def invoked_in(text, src, dirs, detectors):
    joined = "|".join(re.escape(d) for d in dirs)
    names = []
    if "run" in detectors and dirs:
        names += re.findall(RUN_DIRS_RX % joined, text)
    if "source" in detectors and dirs:
        names += re.findall(SOURCE_DIRS_RX % joined, text)
    if "uses" in detectors:
        names += [local for local in (local_use(spec, dirs) for spec in USES_RX.findall(text)) if local]
    if "root" in detectors:
        names += ["tools/" + "/".join(re.findall(r'"([\w.-]+)"', m)) for m in ROOT_RX.findall(text)]
    if "dot" in detectors:
        names += [os.path.join(os.path.dirname(src), n) for n in DOT_RX.findall(text)]
    return {os.path.normpath(name).replace(os.sep, "/") for name in names}


@functools.lru_cache(maxsize=None)
def _ci_run_paths(root, dirs, detectors):
    todo = [
        os.path.relpath(path, root).replace(os.sep, "/")
        for path in glob.glob(os.path.join(root, ".github", "workflows", "*.yml"))
    ]
    found = set()
    seen = set()
    while todo:
        src = todo.pop()
        if src in seen:
            continue
        seen.add(src)
        full = os.path.join(root, src)
        if not os.path.isfile(full):
            continue
        with open(full, encoding="utf-8", errors="replace") as handle:
            names = invoked_in(handle.read(), src, dirs, detectors)
        for name in names:
            if name in found or name in seen:
                continue
            if os.path.exists(os.path.join(root, name)):
                found.add(name)
                if os.path.isfile(os.path.join(root, name)):
                    todo.append(name)
    return frozenset(found)


def ci_run_paths(cfg, root=None):
    return set(_ci_run_paths(os.path.abspath(root or "."), tuple(cfg["run_dirs"]), tuple(cfg["run_detectors"])))


def is_gate_path(path, cfg, root=None):
    norm = (path or "").replace("\\", "/")
    base = os.path.basename(norm)
    runs = ci_run_paths(cfg, root)
    return bool(
        norm.startswith(tuple(cfg["gate_prefixes"]))
        or norm in cfg["gate_files"]
        or base.startswith(tuple(cfg["gate_basename_prefixes"]))
        or base.endswith(tuple(cfg["gate_suffixes"]))
        or any(norm == item or norm.startswith(item + "/") for item in runs)
    )


def risk_reasons(files, tier, cfg, root=None):
    paths = [path for entry in files for path in (entry.get("filename"), entry.get("previous_filename")) if path]
    gates = [path for path in paths if is_gate_path(path, cfg, root)]
    secret = [path for path in paths if "pii" in path.lower() or "secret" in path.lower() or path.endswith(".env")]
    reasons = ["repo tier is PROD"] if tier == "PROD" else []
    if gates:
        reasons.append("changes CI, a gate, a check or a CI-run test: %s" % gates[0])
    if secret:
        reasons.append("touches PII or secrets: %s" % secret[0])
    if cfg["tier_line_risk"] and any(TIER_LINE_RX.search(entry.get("patch") or "") for entry in files):
        reasons.append("changes the repo tier line")
    return reasons


def repo_tier(path="README.md"):
    if not os.path.exists(path):
        return ""
    with open(path, encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    return next((line.split(":", 1)[1].strip() for line in lines if line.startswith("Repo tier:")), "")


def evaluate(pr, head_sha, items, cfg, files=None, tier="", root=None):
    considered = []
    applicable = []
    head_sha = head_sha or ""
    pr_author = (pr.get("user") or {}).get("login") or ""
    for item in sorted(items, key=lambda entry: (entry["at"], str(entry["id"]))):
        parsed = parse_verdict(item["body"])
        if not parsed:
            continue
        why = ignore_reason(item, cfg, head_sha)
        considered.append({
            "verdict": parsed[0],
            "kind": item["kind"],
            "url": item["url"],
            "at": item["at"],
            "login": item["user"].get("login"),
            "ignored": why,
        })
        if not why:
            applicable.append((parsed[0], item))
    result = {"pr": pr.get("number"), "head_sha": head_sha, "pr_author": pr_author, "considered": considered}
    if pr.get("state") != "open":
        return dict(result, ok=False, reason=(
            "PR is %s, not open. The grader only grades an open PR: if it closed by mistake, reopen this same PR "
            "(don't open a copy); if it was meant to close, nothing to fix. Don't rerun with no change." % pr.get("state")))
    current = (pr.get("head") or {}).get("sha") or ""
    if current != head_sha:
        return dict(result, ok=False, reason=(
            "this run is for %s but the PR head is now %s. Ask the grader for `Grade: PASS` naming the current head %s "
            "in full (40 chars); the check reruns when it is posted. Don't push an empty commit, and don't rerun with no change."
            % (head_sha[:12], current, current)))
    reasons = risk_reasons(files or [], tier, cfg, root)
    if not reasons:
        return dict(result, ok=True, reason="no grade needed: TEST tier, no CI/gate/check, PII or secret change")
    result["risk"] = reasons
    if not applicable:
        return dict(result, ok=False, reason=(
            "this PR needs a grade (%s) and none names the current head %s; ask the grader for `Grade: PASS` on this head"
            % ("; ".join(reasons), head_sha[:12])))
    verdict, item = applicable[-1]
    result["verdict_url"] = item["url"]
    if verdict != "PASS":
        return dict(result, ok=False, reason=(
            "latest grade for %s is FAIL: %s. Change the code that FAIL names, then push to this branch and ask the grader "
            "for `Grade: PASS` on the new head. %s" % (head_sha[:12], item["url"], SAME_PR)))
    return dict(result, ok=True, reason="grader PASS for %s (%s)" % (head_sha[:12], item["url"]))


def fetch(api, number):
    repo = api.repo
    pr = api.get("/repos/%s/pulls/%s" % (repo, number))
    reviews = api.paged("/repos/%s/pulls/%s/reviews" % (repo, number))
    comments = api.paged("/repos/%s/issues/%s/comments" % (repo, number))
    files = api.paged("/repos/%s/pulls/%s/files" % (repo, number))
    return pr, verdict_items(reviews, comments), files


def target(event_name, payload, events=CHECK_EVENTS):
    if event_name not in events:
        raise SystemExit(
            "grader check does not handle event %s. Run it on %s. %s" % (event_name, ", ".join(events), SAME_PR))
    if event_name in ("pull_request", "pull_request_target", "pull_request_review"):
        pr = payload.get("pull_request") or {}
        return pr["number"], (pr.get("head") or {}).get("sha")
    if event_name == "issue_comment":
        issue = payload.get("issue") or {}
        if "pull_request" not in issue:
            return None
        if not parse_verdict((payload.get("comment") or {}).get("body")):
            return None
        return issue["number"], None
    if event_name == "workflow_dispatch":
        number = int(((payload.get("inputs") or {}).get("pr") or "0").strip() or 0)
        if not number:
            raise SystemExit("workflow_dispatch needs the pr input. Pass this pull request's number in the workflow_dispatch pr input. " + SAME_PR)
        return number, os.environ.get("GITHUB_SHA") or ""
    raise SystemExit("grader check does not handle event %s. %s" % (event_name, SAME_PR))


def report(result):
    text = json.dumps(result, indent=2)
    print(text)
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        status = "PASS" if result.get("ok") else "FAIL"
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("**grader: %s**: %s\n\n```json\n%s\n```\n" % (status, result.get("reason"), text))
    if not result.get("ok"):
        reason = result.get("reason")
        if reason and "don't rerun with no change" in str(reason).lower():
            print("::error::grader FAIL: %s" % reason)
        else:
            print(
                "::error::grader FAIL: %s. If the verdict is FAIL, push the fix to this branch; "
                "then ask the grader for a verdict on the current head, and the check reruns when it is posted. "
                "Don't close and reopen a copy, and don't rerun with no change." % reason
            )


def post_check(api, head_sha, result):
    reason = result.get("reason") or ("grader passed" if result.get("ok") else "grader failed")
    api.post("/repos/%s/check-runs" % api.repo, {
        "name": "grader",
        "head_sha": head_sha,
        "status": "completed",
        "conclusion": "success" if result.get("ok") else "failure",
        "output": {"title": reason[:255], "summary": reason},
    })


def rerun_failed_target(api, head_sha):
    if not head_sha:
        return
    path = "/repos/%s/actions/workflows/%s/runs?event=pull_request_target&head_sha=%s" % (api.repo, WORKFLOW_FILE, head_sha)
    payload = api.get(path) or {}
    eligible = []
    for run in payload.get("workflow_runs") or []:
        if run.get("status") != "completed" or run.get("conclusion") == "success" or not run.get("id"):
            continue
        if run.get("head_sha") not in (None, head_sha):
            continue
        if run.get("event") not in (None, "pull_request_target"):
            continue
        eligible.append(run)
    if not eligible:
        return
    latest = sorted(eligible, key=lambda run: (run.get("created_at") or "", run.get("id") or 0), reverse=True)[0]
    api.post("/repos/%s/actions/runs/%s/rerun" % (api.repo, latest["id"]), {})


def check(api, cfg, event_name, payload):
    found = target(event_name, payload, cfg["check_events"])
    if not found:
        return {"ok": True, "reason": "skipped: no Grade or Verdict line on a pull request"}
    number, head = found
    pr, items, files = fetch(api, number)
    current = ((pr.get("head") or {}).get("sha")) or ""
    run_sha = head or current
    result = evaluate(pr, run_sha, items, cfg, files=files, tier=repo_tier())
    if cfg["post_check_run"] and run_sha:
        post_check(api, run_sha, result)
    if cfg["rerun_on_comment"] and event_name == "issue_comment" and result.get("ok"):
        rerun_failed_target(api, run_sha)
    return result


def relay_target(event_name, payload):
    if event_name == "issue_comment":
        issue = payload.get("issue") or {}
        if "pull_request" not in issue or payload.get("action") not in ("created", "edited"):
            return None
        if not parse_verdict((payload.get("comment") or {}).get("body")):
            return None
        return issue["number"]
    if event_name == "pull_request_review":
        if not parse_verdict((payload.get("review") or {}).get("body")):
            return None
        return (payload.get("pull_request") or {})["number"]
    return None


def retrigger(api, pr):
    head = pr.get("head") or {}
    if ((head.get("repo") or {}).get("full_name")) != api.repo:
        return {"action": "skipped", "why": "PR head is in another repository"}
    sha = head.get("sha")
    runs = (api.get("/repos/%s/actions/workflows/%s/runs?head_sha=%s&per_page=100" % (api.repo, WORKFLOW_FILE, sha)) or {}).get("workflow_runs") or []
    mine = [r for r in runs if r.get("event") in PR_RUN_EVENTS and r.get("head_sha") == sha]
    done = sorted((r for r in mine if r.get("status") == "completed"),
                  key=lambda r: (r.get("created_at") or "", r.get("id") or 0), reverse=True)[:MAX_RERUNS]
    if done:
        for run in done:
            api.post("/repos/%s/actions/runs/%s/rerun" % (api.repo, run["id"]), {})
        return {"action": "rerun", "run_ids": [r["id"] for r in done], "head_sha": sha, "pr": pr["number"]}
    api.post("/repos/%s/actions/workflows/%s/dispatches" % (api.repo, WORKFLOW_FILE),
             {"ref": head.get("ref"), "inputs": {"pr": str(pr["number"])}})
    return {"action": "dispatched", "ref": head.get("ref"), "head_sha": sha, "pr": pr["number"]}


def relay(api, event_name, payload):
    found = relay_target(event_name, payload)
    if not found:
        return {"action": "skipped", "why": "no Verdict line on a pull request"}
    pr, _items, _files = fetch(api, found)
    return retrigger(api, pr)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["check", "relay"])
    parser.add_argument("--config", required=True)
    parser.add_argument("--event", default=os.environ.get("GITHUB_EVENT_PATH"))
    parser.add_argument("--event-name", default=os.environ.get("GITHUB_EVENT_NAME"))
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY"))
    args = parser.parse_args(argv)
    cfg = load_config(args.config)
    with open(args.event, encoding="utf-8") as handle:
        payload = json.load(handle)
    api = Api(args.repo)
    if args.mode == "relay":
        print(json.dumps(relay(api, args.event_name, payload), indent=2))
        return 0
    result = check(api, cfg, args.event_name, payload)
    report(result)
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
