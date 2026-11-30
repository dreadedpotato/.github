# Org CI template

This repo holds the org's reusable CI template and issue forms.
Repo tier: TEST

## PR identity check

The PR body carries exactly one `Doer:` line and one `Grader:` line on different seats. Grader may be `self-merge` for a TEST PR that needs no grade, and otherwise must differ from Doer. Self-merge is TEST only; PROD needs a named grader. Seats are matched after Unicode NFKC normalization, removing invisible format characters, collapsing spaces, and ignoring case. The key is case-insensitive, so `doer:` counts and a second one is a duplicate. Lines inside HTML comments in the PR body are ignored.

After those comments are stripped, the PR body must start with a non-blank line `For Dread:` plus text, stay within 12 non-blank lines, and include one `Tested:` line with non-empty text. Current seats come from seats.txt on main. A roster change is a one-line PR to seats.txt. When the caller repository is dreadedpotato/.github and seats.txt is in the checkout, the check reads that file so the roster PR checks itself. A first name alone is fine, and a trailing parenthetical is ignored. Grader may instead be exactly `self-merge`. Retired names, including Rei, Priya, and Lyska Embervane, fail. The body must link an issue in the same repo on its own line, `Issue: https://github.com/<owner>/<repo>/issues/<n>`, and must not use a closing keyword (`Close`, `Closes`, `Closed`, `Fix`, `Fixes`, `Fixed`, `Resolve`, `Resolves`, `Resolved` before an issue reference, even inside an HTML comment), so a merge never closes the issue before it is validated. The default PR template for org repos without their own is `.github/PULL_REQUEST_TEMPLATE.md`.

Every failure names the exact fix. A failing run ends with: Fix it on this same PR: edit the PR body or push the fix to this branch. Do not close and reopen a copy. Do not rerun CI without a change.

TEST PRs self-merge when CI is green, the PR-body check passes, and `Tested:` links live output for a visible change (`Grader: self-merge`). Risky PRs (PROD, CI, gates, checks, the template, PII, or secrets) need Hester's Grade: PASS first. PROD merges are Dread's.

Every commit's author email must equal allowed-email. Its committer email must equal allowed-email or be GitHub's web-flow committer `noreply@github.com`, which signs merges made in the GitHub web UI.

The check runs on pull_request and pull_request_target, and posts a notice and skips on other events like push. `allowed-email` reads `vars.CI_ALLOWED_EMAIL` from the caller repository or organization settings by default. `with:` inputs still override, and the check fails closed when it is empty.

## Calling this workflow

Each repo calls this reusable workflow from a short caller workflow. CI runs on every repo. Runners clean up after themselves. Read values from settings variables and do not hardcode them. Keep machine details out of caller READMEs. Callers must list `edited` in pull_request types so a body edit re-runs the body check, and wrap number variables in fromJSON:

```yaml
on:
  pull_request:
    types: [opened, synchronize, reopened, edited]
jobs:
  ci:
    uses: dreadedpotato/.github/.github/workflows/repo-ci.yml@<sha>
    with:
      runner: ${{ vars.CI_RUNNER_LABEL || 'ubuntu-latest' }}
      max-file-mb: ${{ fromJSON(vars.CI_MAX_FILE_MB || '10') }}
```

Checkout does not download Git LFS objects, so LFS files stay pointer files and pass the file-size check. The limit is an integer number of bytes, including when max-file-mb is a decimal such as 2.5.

## Shared gate scripts

`gates/` holds one copy of the pull request gate scripts, so a repo calls them instead of keeping its own: `check_no_secrets.sh` (tested by `test_check_no_secrets.sh`), `check_no_comments.py`, `check_pr_body.py` and `grader.py`. `tests/test_gates.py` runs them in this repo's CI.

A caller checks this repo out at a full commit SHA beside its own checkout and runs the scripts from its own root:

```yaml
      - uses: actions/checkout@v4
        with:
          repository: dreadedpotato/.github
          ref: <sha>
          path: .org-gates
          persist-credentials: false
      - run: python3 .org-gates/gates/check_no_comments.py --all
```

Per-repo settings are explicit, never silent:

- `check_no_comments.py`: `NO_COMMENTS_CONFIG` names the repo's JSON (exempt paths, extra directives, self-test cases). Unset means no repo settings. `--all` scans every tracked file; without it only lines added between `--base` and `--head` are checked.
- `check_pr_body.py`: reads `PR_BODY` and `GITHUB_REPOSITORY`. Seats come from `seats.txt` in this checkout (`--seats-file` overrides). `--full-names` accepts a full seat name such as `Calla Wrenfield`. `--test-tier-no-prod` rejects a `For Dread:` line that names PROD on a TEST repo. `--head-commit <sha>` requires the head commit's `Grader:` trailer to match the body.
- `grader.py check|relay --config <json>`: the JSON sets `min_sha_chars`, `grader_logins`, the paths that count as gates (`gate_prefixes`, `gate_files`, `gate_basename_prefixes`, `gate_suffixes`, plus the files CI runs, found with `run_dirs` and `run_detectors`), `check_events`, and whether a tier-line change is risky (`tier_line_risk`), a `grader` check run is posted (`post_check_run`), and a failed `pull_request_target` run is rerun after a grade comment (`rerun_on_comment`). A missing or unknown key fails the run.
