#!/usr/bin/env python3
import argparse
import os
import re
import subprocess
import sys

FIELD_PLACEHOLDERS = {
    "tbd", "tba", "todo", "to do", "fill in", "fill me in", "-", "--", "...", "?", "x", "pending", "later",
}
PLACEHOLDER_WORDS = {"tbd", "tba", "tbc", "todo", "fixme", "xxx", "wip"}
PLACEHOLDER_PHRASES = ("fill in", "fill me in", "fill this in", "to be determined", "to be decided", "to be confirmed", "coming soon")
REQUIRED = ("for dread", "doer", "grader", "problem", "fix", "tested", "not checked / risk")
LABELS = {
    "for dread": "For Dread",
    "doer": "Doer",
    "grader": "Grader",
    "problem": "Problem",
    "fix": "Fix",
    "tested": "Tested",
    "not checked / risk": "Not checked / Risk",
}
SEE = " See .github/pull_request_template.md. Edit this PR's body; the check reruns on the edit. Don't close and reopen a copy, and don't rerun with no change."
SAME_PR = "Fix it on this PR: push to this branch. Don't close and reopen a copy, and don't rerun with no change."
SEATS_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "seats.txt")
SELF_TEST_ROSTER = ("Lyska", "Hester Quill", "Sidony Quire", "Calla Wrenfield", "Ines Varro")
SELF_TEST_REPO = "owner/caller"


class Options:
    def __init__(self, repo="", roster=(), full_names=False, test_tier_no_prod=False, tier=""):
        self.repo = repo
        self.full_names = full_names
        self.test_tier_no_prod = test_tier_no_prod
        self.tier = tier
        self.seats = {}
        self.full = {}
        for name in roster:
            words = name.split()
            if not words:
                continue
            first = words[0].lower()
            self.seats[first] = words[0]
            if len(words) > 1:
                self.full[" ".join(words).lower()] = first

    def seat_list(self):
        names = sorted(self.seats.values(), key=str.lower)
        return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " or " + names[-1]


def read_roster(path):
    with open(path, encoding="utf-8") as handle:
        return tuple(line.strip() for line in handle if line.strip())
HTML_NOTE = re.compile(r"<!--.*?-->", re.S)
FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})")
INLINE_CODE = re.compile(r"(`+)(?!`).*?(?<!`)\1", re.S)
HEADING = re.compile(r"^#{1,6}\s")
KEY_RX = re.compile(
    r"^\s*(?:\*\*|__)?(for dread|doer|grader|problem|fix|tested|not checked\s*/\s*risk)(?:\*\*|__)?\s*:\s*(?:\*\*|__)?(.*)$",
    re.I,
)
ISSUE_URL = r"https://github\.com/[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*/issues/[0-9]+"
ISSUE_LINE = re.compile(
    r"^\s*(?:\*\*|__)?issue(?:\*\*|__)?\s*:\s*(?:\*\*|__)?(" + ISSUE_URL + r")(?:\*\*|__)?\s*$",
    re.I,
)
CLOSING_RX = re.compile(
    r"(?i)\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?|part\s+of)\b[^\S\n]*:?[^\S\n]*"
    r"(?:#\d+|GH-\d+|[\w.-]+/[\w.-]+#\d+|https?://github\.com/[\w.-]+/[\w.-]+/issues/\d+)"
)
ISSUE_REPO = re.compile(
    r"https://github\.com/([A-Za-z0-9][A-Za-z0-9_.-]*)/([A-Za-z0-9][A-Za-z0-9_.-]*)/issues/[0-9]+",
    re.I,
)
MAX_NONEMPTY = 12


def foreign_issue_repo(line, opts):
    matched = ISSUE_LINE.match(line or "")
    if not matched:
        return None
    found = ISSUE_REPO.search(matched.group(1))
    if not found:
        return None
    wanted = opts.repo
    got = "%s/%s" % (found.group(1), found.group(2))
    if got.casefold() == wanted.casefold():
        return None
    return wanted


def strip_hidden(body):
    body = HTML_NOTE.sub("", body.replace("\r\n", "\n").replace("\r", "\n"))
    body = re.sub(r"<!--.*\Z", "", body, flags=re.S)
    kept = []
    fence = None
    for line in body.split("\n"):
        if fence is None:
            m = FENCE_OPEN.match(line)
            if m:
                fence = m.group(1)
                continue
            kept.append(line)
        elif re.match(r"^ {0,3}" + re.escape(fence[0]) + "{" + str(len(fence)) + r",}\s*$", line):
            fence = None
    return "\n".join(kept)


def normalize(text):
    cleaned = INLINE_CODE.sub(" ", text or "")
    cleaned = re.sub(r"[*_`>#|\[\]()]", " ", cleaned)
    cleaned = re.sub(r"^\s*([-+]|\d+\.)\s+", " ", cleaned, flags=re.M)
    return " ".join(cleaned.split()).strip().lower().rstrip(".:!")


def parse_actor(text, opts):
    cleaned = " ".join((text or "").split())
    if re.fullmatch(r"self-merge", cleaned, re.I):
        return "self-merge"
    if opts.full_names:
        m = re.fullmatch(r"([A-Za-z]+(?:\s+[A-Za-z]+)*)(?:\s+\([^()\s][^()]*\s+seat\))?", cleaned, re.I)
        if not m:
            return None
        key = m.group(1).lower()
        return key if key in opts.seats else opts.full.get(key)
    m = re.fullmatch(r"([A-Za-z]+)(?:\s+\([^)]*seat[^)]*\))?", cleaned, re.I)
    if m and m.group(1).lower() in opts.seats:
        return m.group(1).lower()
    return None


def read_repo_tier(path="README.md"):
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                matched = re.match(r"Repo tier:\s*(\S+)", line)
                if matched:
                    return matched.group(1)
    except OSError:
        return ""
    return ""


def template_grader_line(path):
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            if line.startswith("Grader:"):
                return line.strip()
    return ""


def with_grader(body, raw_line):
    return "\n".join(raw_line if line.startswith("Grader:") else line for line in body.split("\n"))


def has_placeholder_word(text):
    words = re.findall(r"[a-z0-9]+", normalize(INLINE_CODE.sub(" ", text or "")))
    joined = " ".join(words)
    return any(w in PLACEHOLDER_WORDS for w in words) or any(re.search(r"\b" + p + r"\b", joined) for p in PLACEHOLDER_PHRASES)


def is_real_text(text, placeholders=FIELD_PLACEHOLDERS, minimum=1):
    normalized = normalize(text)
    if not normalized or normalized in placeholders:
        return False
    if has_placeholder_word(text):
        return False
    if all(part.strip(" .,:;") in placeholders or not part.strip(" .,:;") for part in re.split(r"[\n,;]", normalized)):
        return False
    return len(re.findall(r"[a-z0-9]", normalized)) >= minimum


def canon(name):
    name = re.sub(r"\s*/\s*", "/", name.strip().lower())
    name = re.sub(r"\s+", " ", name)
    if name == "not checked/risk":
        return "not checked / risk"
    return name


def is_structural(line):
    return bool(HEADING.match(line) or KEY_RX.match(line) or ISSUE_LINE.match(line))


def check(body, opts):
    if not isinstance(body, str) or not body.strip():
        return ["PR body is empty; paste the template and fill in every line." + SEE]
    visible = strip_hidden(body)
    if not visible.strip():
        return ["PR body is empty; paste the template and fill in every line." + SEE]
    problems = []
    lines = visible.split("\n")
    nonempty = [ln.strip() for ln in lines if ln.strip()]
    if len(nonempty) > MAX_NONEMPTY:
        problems.append("PR body has %d non-blank lines; keep it to %d.%s" % (len(nonempty), MAX_NONEMPTY, SEE))
    found = {}
    issues = []
    seen_first = False
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        i += 1
        if not line:
            continue
        if not seen_first:
            seen_first = True
            km = KEY_RX.match(line)
            if not km or canon(km.group(1)) != "for dread":
                problems.append("The first non-blank line must be `For Dread:`.%s" % SEE)
        if HEADING.match(line):
            problems.append("Heading %r is not allowed.%s" % (line, SEE))
            continue
        km = KEY_RX.match(line)
        if km:
            key = canon(km.group(1))
            val = re.sub(r"^(?:\*\*|__)+|(?:\*\*|__)+$", "", km.group(2).strip()).strip()
            if key == "fix" and i < len(lines):
                nxt = lines[i].strip()
                if nxt and not is_structural(nxt):
                    val = (val + "\n" + nxt).strip()
                    i += 1
            found.setdefault(key, []).append(val)
            continue
        if ISSUE_LINE.match(line):
            issues.append(line)
            continue
        problems.append("Remove line %r or fold it into a template line.%s" % (line, SEE))
    for key in REQUIRED:
        vals = found.get(key, [])
        label = LABELS[key]
        if not vals:
            problems.append("Missing `%s:`.%s" % (label, SEE))
        elif len(vals) > 1:
            problems.append("More than one `%s:` line.%s" % (label, SEE))
        elif not is_real_text(vals[0]):
            problems.append("`%s:` is empty or a placeholder.%s" % (label, SEE))
    if isinstance(body, str):
        hit = CLOSING_RX.search(body)
        if hit:
            problems.append("%r is not allowed. Replace it with `Issue: <url>`.%s" % (hit.group(0), SEE))
    if len(issues) != 1:
        problems.append(
            "Need exactly one `Issue:` line with one full issue URL "
            "(https://github.com/<owner>/<repo>/issues/<n>). Replace it with `Issue: <url>`.%s" % SEE
        )
    else:
        wanted = foreign_issue_repo(issues[0], opts)
        if wanted:
            problems.append(
                "The `Issue:` URL must point at this repo. Replace it with `Issue: https://github.com/%s/issues/<n>`.%s"
                % (wanted, SEE)
            )
    doers = found.get("doer") or []
    graders = found.get("grader") or []
    doer_actor = parse_actor(doers[0], opts) if len(doers) == 1 and is_real_text(doers[0]) else None
    grader_actor = parse_actor(graders[0], opts) if len(graders) == 1 and is_real_text(graders[0]) else None
    if doer_actor in opts.seats and grader_actor in opts.seats and doer_actor == grader_actor:
        problems.append("`Doer:` and `Grader:` must be different seats.%s" % SEE)
    if len(doers) == 1 and is_real_text(doers[0]) and doer_actor not in opts.seats:
        problems.append("`Doer:` must name a current seat: %s.%s" % (opts.seat_list(), SEE))
    if len(graders) == 1 and is_real_text(graders[0]) and grader_actor != "self-merge" and grader_actor not in opts.seats:
        problems.append("`Grader:` must be a current seat: %s, or exactly `self-merge`.%s" % (opts.seat_list(), SEE))
    if opts.test_tier_no_prod and str(opts.tier).strip().upper() == "TEST":
        for dread in found.get("for dread") or []:
            if re.search(r"\bPROD\b", dread, re.I):
                problems.append(
                    "This repo is TEST (README `Repo tier: TEST`), so `For Dread:` must not call this PR PROD or ask Dread to merge it. "
                    "Use `For Dread: Nothing, TEST: the seat merges.` or name his real action." + SEE
                )
                break
    return problems


def grader_trailer_problems(body, message, opts):
    body_raw = ""
    for line in strip_hidden(body or "").split("\n"):
        matched = KEY_RX.match(line.strip())
        if matched and canon(matched.group(1)) == "grader":
            body_raw = re.sub(r"^(?:\*\*|__)+|(?:\*\*|__)+$", "", matched.group(2).strip()).strip()
            break
    paragraphs = []
    current = []
    for line in (message or "").splitlines():
        if line.strip():
            current.append(line)
        elif current:
            paragraphs.append(current)
            current = []
    if current:
        paragraphs.append(current)
    trailers = []
    if len(paragraphs) > 1:
        for line in paragraphs[-1]:
            matched = re.match(r"Grader:\s*(.*)$", line.strip())
            if matched:
                trailers.append(matched.group(1).strip())
    same = " Don't close and reopen a copy, and don't rerun with no change."
    if not trailers:
        return ["The head commit has no `Grader:` line, but the PR body says `Grader: %s`. Push a new commit whose trailer names that grader.%s" % (body_raw, same)]
    for raw in trailers:
        if parse_actor(raw, opts) != parse_actor(body_raw, opts):
            return ["The head commit says `Grader: %s` but the PR body says `Grader: %s`. Make them name the same grader: edit this PR's body, or push a new commit whose trailer names the right grader.%s" % (raw, body_raw, same)]
    return []


def read_commit_message(sha):
    try:
        out = subprocess.run(
            ["git", "log", "-1", "--format=%B", sha],
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return out.stdout


def line_drop(text, prefix):
    return "\n".join(line for line in text.split("\n") if not line.startswith(prefix))


def wrap_keys(text):
    out = []
    for line in text.split("\n"):
        m = re.match(r"^(For Dread|Doer|Grader|Problem|Fix|Tested|Not checked / Risk):(.*)$", line)
        if m:
            out.append("**%s:**%s" % (m.group(1), m.group(2)))
        else:
            out.append(line)
    return "\n".join(out)


ISSUE_GOOD = "Issue: https://github.com/owner/caller/issues/344"
GOOD = "\n".join([
    "For Dread: Nothing, TEST: the seat merges.",
    ISSUE_GOOD,
    "",
    "Doer: Ines (Shard seat)",
    "Grader: Hester (QA seat)",
    "",
    "Problem: The checker still required the old long body.",
    "Fix: It now accepts only the short template.",
    "Tested: python3 gates/check_pr_body.py --self-test passed.",
    "Not checked / Risk: Old merged PR bodies stay on the section path.",
]) + "\n"

MISSING_PREFIXES = (
    "For Dread:",
    "Issue:",
    "Doer:",
    "Grader:",
    "Problem:",
    "Fix:",
    "Tested:",
    "Not checked / Risk:",
)

_LINES = GOOD.strip("\n").split("\n")
NOT_FIRST = "\n".join(_LINES[1:] + [_LINES[0]]) + "\n"

SELF_TEST_CASES = (
    (GOOD, True),
    (GOOD.replace("Grader: Hester (QA seat)", "Grader: self-merge"), True),
    (GOOD.replace("Grader: Hester (QA seat)", "Grader: Self-merge"), True),
    (GOOD.replace("Doer: Ines (Shard seat)", "Doer: Calla (Legal seat)"), True),
    (GOOD.replace("\n", "\r\n"), True),
    (GOOD.replace("For Dread: Nothing, TEST: the seat merges.", "For Dread: Merge (PROD). Merge #159 first."), True),
    (GOOD.replace("For Dread: Nothing, TEST: the seat merges.", "For Dread: Nothing"), True),
    (GOOD.replace(ISSUE_GOOD, "Part of #302, part of #305"), False),
    (GOOD.replace(ISSUE_GOOD, "Fixes owner/repo#12"), False),
    (GOOD.replace(ISSUE_GOOD, "Resolves #8, #9"), False),
    (GOOD.replace(ISSUE_GOOD, "Closes #1"), False),
    (GOOD.replace(ISSUE_GOOD, "cLoSeS #1"), False),
    (GOOD.replace(ISSUE_GOOD, "Fixes owner/repo#2"), False),
    (GOOD.replace(ISSUE_GOOD, "Resolves https://github.com/owner/caller/issues/2"), False),
    (GOOD.replace(ISSUE_GOOD, "Part of #3"), False),
    (GOOD.replace(ISSUE_GOOD, "Close #1"), False),
    (GOOD.replace(ISSUE_GOOD, "Closed #1"), False),
    (GOOD.replace(ISSUE_GOOD, "Fix #1"), False),
    (GOOD.replace(ISSUE_GOOD, "Fixed #1"), False),
    (GOOD.replace(ISSUE_GOOD, "Resolve #1"), False),
    (GOOD.replace(ISSUE_GOOD, "Resolved GH-2"), False),
    (GOOD.replace(ISSUE_GOOD, "Fix: #3"), False),
    (GOOD.replace(ISSUE_GOOD, "Issue: https://github.com/OWNER/Caller/issues/344"), True),
    (GOOD.replace(ISSUE_GOOD, "Issue: https://github.com/other/repo/issues/1"), False),
    (GOOD.replace(ISSUE_GOOD, "Issue: #5"), False),
    (GOOD + "Issue: https://github.com/owner/caller/issues/345\n", False),
    (GOOD.replace("Problem: The checker still required the old long body.", "Problem: the wording Closes #1 still auto-closes."), False),
    (GOOD + "Level: 2\n", False),
    (GOOD + "**Level:** 4 (lint/CI)\n", False),
    (GOOD.replace("Not checked / Risk:", "Not checked/Risk:"), True),
    (GOOD.replace(
        "Fix: It now accepts only the short template.\n",
        "Fix: It now accepts only the short template.\nThe second line is part of the fix.\n",
    ), True),
    (wrap_keys(GOOD), True),
    (GOOD + "```\nDoer: Ines (Shard seat)\n## Blast radius\n```\n", True),
    (GOOD + "<!--\nDoer: Ines (Shard seat)\n## Blast radius\n-->\n", True),
) + tuple((line_drop(GOOD, prefix), False) for prefix in MISSING_PREFIXES) + (
    (GOOD.replace("For Dread: Nothing, TEST: the seat merges.", "For Dread: TBD"), False),
    (GOOD.replace("For Dread: Nothing, TEST: the seat merges.", "For Dread: -"), False),
    (GOOD.replace("For Dread: Nothing, TEST: the seat merges.", "For Dread: fill in"), False),
    (GOOD.replace("For Dread: Nothing, TEST: the seat merges.", "For Dread:"), False),
    (NOT_FIRST, False),
    (GOOD.replace("Grader: Hester (QA seat)", "Grader: Rei (Stream seat)"), False),
    (GOOD.replace("Doer: Ines (Shard seat)", "Doer: Priya (Shard seat)"), False),
    (GOOD.replace("Doer: Ines (Shard seat)", "Doer: Calla Wrenfield (Legal seat)"), False),
    (GOOD.replace("Grader: Hester (QA seat)", "Grader: Hester (lead)"), False),
    (GOOD.replace("Doer: Ines (Shard seat)", "Doer: Marlo (Game seat)"), False),
    (GOOD.replace("Doer: Ines (Shard seat)", "Doer: self-merge"), False),
    (GOOD.replace("Doer: Ines (Shard seat)", "Doer: Hester (QA seat)").replace("Grader: Hester (QA seat)", "Grader: Ines self-merge"), False),
    (GOOD.replace("Grader: Hester (QA seat)", "Grader: self merge"), False),
    (GOOD.replace("Grader: Hester (QA seat)", "Grader: selfmerge"), False),
    (GOOD.replace("Grader: Hester (QA seat)", "Grader: Self-Merge!"), False),
    (with_grader(GOOD, "Grader: Hester (QA seat) if riskier (PROD tier, CI/gate/check/CI-run files, PII or secrets, or over ~150 changed lines); otherwise self-merge"), False),
    (GOOD.replace("Grader: Hester (QA seat)", "Grader: ines (shard seat)"), False),
    (GOOD.replace("Grader: Hester (QA seat)", "Grader: Ines"), False),
    (GOOD.replace("\nProblem:", "\n## What changed\nProblem:"), False),
    (GOOD + "Ships the docs as well.\n", False),
    (GOOD + "\n".join("Extra %d" % n for n in range(1, 6)) + "\n", False),
    ("<!--\n" + GOOD + "-->\n", False),
    ("", False),
    ("\n\n", False),
    (None, False),
)


FULL_NAME_CASES = (
    (GOOD.replace("Doer: Ines (Shard seat)", "Doer: Calla Wrenfield (Legal seat)"), True),
    (GOOD.replace("Doer: Ines (Shard seat)", "Doer: Ines Varro"), True),
    (GOOD.replace("Grader: Hester (QA seat)", "Grader: Hester (lead)"), False),
    (GOOD.replace("Grader: Hester (QA seat)", "Grader: Ines Varro (Shard seat)"), False),
    (GOOD.replace("Doer: Ines (Shard seat)", "Doer: Lyska Embervane"), False),
    (GOOD, True),
)


def self_test(template):
    failures = 0
    base = Options(SELF_TEST_REPO, SELF_TEST_ROSTER)
    for i, (body, expected_ok) in enumerate(SELF_TEST_CASES):
        problems = check(body, base)
        if (not problems) != expected_ok:
            failures += 1
            print("FAIL case %d expected %s body=%r -> %r" % (i, "pass" if expected_ok else "fail", body, problems))
        if not expected_ok and not all(p.endswith(SEE) for p in problems):
            failures += 1
            print("FAIL case %d message lacks the fix-here text: %r" % (i, problems))
    full = Options(SELF_TEST_REPO, SELF_TEST_ROSTER, full_names=True)
    for i, (body, expected_ok) in enumerate(FULL_NAME_CASES):
        problems = check(body, full)
        if (not problems) != expected_ok:
            failures += 1
            print("FAIL full-name case %d expected %s -> %r" % (i, "pass" if expected_ok else "fail", problems))
    over = check(GOOD + "\n".join("Extra %d" % n for n in range(1, 6)) + "\n", base)
    if not any("12" in problem for problem in over):
        failures += 1
        print("FAIL 13-line body did not report the 12-line limit: %r" % (over,))
    named = check(GOOD.replace("Doer: Ines (Shard seat)", "Doer: Priya"), base)
    if not any("Calla, Hester, Ines, Lyska or Sidony" in problem for problem in named):
        failures += 1
        print("FAIL unknown Doer message does not list the roster: %r" % (named,))
    if template and os.path.isfile(template):
        raw = template_grader_line(template)
        if not raw.startswith("Grader: <") or not raw.endswith(">"):
            failures += 1
            print("FAIL template Grader line is not a bracketed placeholder: %r" % (raw,))
        template_problems = check(with_grader(GOOD, raw), base)
        if not template_problems:
            failures += 1
            print("FAIL unedited template Grader line was accepted: %r" % (raw,))
        elif not all(problem.endswith(SEE) for problem in template_problems):
            failures += 1
            print("FAIL template Grader message lacks the fix-here text: %r" % (template_problems,))
    other = Options("other/repo", SELF_TEST_ROSTER)
    env_problems = check(GOOD, other)
    want = "Issue: https://github.com/other/repo/issues/<n>"
    if not env_problems or not any(want in problem for problem in env_problems):
        failures += 1
        print("FAIL repo other/repo did not name the fix: %r" % (env_problems,))
    elif not all(problem.endswith(SEE) for problem in env_problems):
        failures += 1
        print("FAIL repo message lacks the fix-here text: %r" % (env_problems,))
    swapped = check(GOOD, Options(SELF_TEST_REPO.swapcase(), SELF_TEST_ROSTER))
    if swapped:
        failures += 1
        print("FAIL case-insensitive repo rejected this repo: %r" % (swapped,))
    same_pr = "Don't close and reopen a copy, and don't rerun with no change."
    for body_raw, commit_raw, expected_ok in (("Hester", "Hester", True), ("Hester", "Lyska", False), ("Hester", None, False), ("self-merge", "self-merge", True)):
        msg = "subject\n\nDoer: Ines (Shard seat)\n" + ("" if commit_raw is None else "Grader: %s\n" % commit_raw)
        got = grader_trailer_problems(GOOD.replace("Grader: Hester (QA seat)", "Grader: " + body_raw), msg, base)
        if (not got) != expected_ok or (not expected_ok and not any(same_pr in problem for problem in got)):
            failures += 1
            print("FAIL grader trailer %r vs %r -> %r" % (body_raw, commit_raw, got))
    subject_line = "Grader: drop the 150-changed-lines risk trigger"
    with_trailers = subject_line + "\n\nbody text\n\nDoer: Ines\nGrader: Hester\n"
    subject_only = subject_line + "\n"
    mismatch_msg = subject_line + "\n\nbody text\n\nDoer: Ines\nGrader: self-merge\n"
    got_a = grader_trailer_problems(GOOD, with_trailers, base)
    got_b = grader_trailer_problems(GOOD, subject_only, base)
    got_c = grader_trailer_problems(GOOD, mismatch_msg, base)
    if got_a:
        failures += 1
        print("FAIL grader subject line counted as a trailer: %r" % (got_a,))
    if not got_b or not any("no `Grader:` line" in problem for problem in got_b) or not any(same_pr in problem for problem in got_b):
        failures += 1
        print("FAIL subject without a trailer block: %r" % (got_b,))
    if not got_c or not any("Grader: self-merge" in problem and "Grader: Hester (QA seat)" in problem for problem in got_c) or not any(same_pr in problem for problem in got_c):
        failures += 1
        print("FAIL trailer self-merge against body Hester: %r" % (got_c,))
    dread = "For Dread: Nothing, TEST: the seat merges."
    prod = GOOD.replace(dread, "For Dread: Merge (PROD)")
    prod_dot = GOOD.replace(dread, "For Dread: Merge (PROD).")
    on_test = Options(SELF_TEST_REPO, SELF_TEST_ROSTER, test_tier_no_prod=True, tier="TEST")
    on_prod = Options(SELF_TEST_REPO, SELF_TEST_ROSTER, test_tier_no_prod=True, tier="PROD")
    if not check(prod, on_test) or check(GOOD, on_test) or check(prod_dot, on_prod) or check(prod, base):
        failures += 1
        print("FAIL tier cases: %r / %r / %r / %r" % (check(prod, on_test), check(GOOD, on_test), check(prod_dot, on_prod), check(prod, base)))
    hester = GOOD.replace(dread, "For Dread: Nothing, TEST: Hester grades (gate change), then the seat merges.")
    hester_problems = check(hester, on_test)
    if hester_problems:
        failures += 1
        print("FAIL tier hester case: %r" % (hester_problems,))
    print("self-test: %d cases, %d failures" % (len(SELF_TEST_CASES) + len(FULL_NAME_CASES), failures))
    if failures:
        print("Change the checker or its self-test case named above so they agree. " + SAME_PR)
    return failures == 0


def main():
    parser = argparse.ArgumentParser(description="Fail when the PR body does not match the repo-loop template.")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--body-file")
    parser.add_argument("--head-commit")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument("--seats-file", default=SEATS_FILE)
    parser.add_argument("--template", default=os.path.join(".github", "pull_request_template.md"))
    parser.add_argument("--full-names", action="store_true")
    parser.add_argument("--test-tier-no-prod", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        return 0 if self_test(args.template) else 1
    if not args.repo.strip():
        print("::error::No repository named. Set GITHUB_REPOSITORY or pass --repo owner/name in the workflow step. " + SAME_PR)
        return 2
    opts = Options(args.repo.strip(), read_roster(args.seats_file), args.full_names, args.test_tier_no_prod, read_repo_tier())
    if args.body_file:
        with open(args.body_file, encoding="utf-8") as handle:
            body = handle.read()
    else:
        body = os.environ.get("PR_BODY")
    problems = check(body, opts)
    if args.head_commit:
        message = read_commit_message(args.head_commit)
        if message is None:
            problems.append(
                "Could not read head commit %s (`git log -1 --format=%%B`). Check out that sha on this branch and rerun. "
                "Don't close and reopen a copy, and don't rerun with no change." % args.head_commit
            )
        else:
            problems.extend(grader_trailer_problems(body, message, opts))
    for problem in problems:
        print("::error::" + problem)
    if problems:
        return 1
    print("PR body matches .github/pull_request_template.md.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
