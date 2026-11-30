#!/usr/bin/env bash
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
checker="$here/check_no_secrets.sh"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
git init -q
mkdir -p scripts
cp "$checker" scripts/check_no_secrets.sh
printf '%s\n' "# fixture" > README.md
git add -A
if ! bash scripts/check_no_secrets.sh; then
  echo "FAIL: clean tree did not pass"
  exit 1
fi
k="PASS"
k="${k}WORD"
printf '%s=%s\n' "FAKE_DB_${k}" "notarealsecret0000" > planted.env
git add planted.env
out="$(bash scripts/check_no_secrets.sh 2>&1)" && rc=0 || rc=$?
v="notareal"
v="${v}secret0000"
if [ "$rc" -eq 0 ] || ! grep -F -q "planted.env:1" <<< "$out"; then
  echo "FAIL: planted secret was not caught"
  exit 1
fi
if grep -F -q -- "$v" <<< "$out"; then
  echo "FAIL: checker printed the secret value"
  exit 1
fi
git rm -q --cached -f planted.env
rm -f planted.env
k="pass"
k="${k}word"
v="notareal"
v="${v}secret2222"
printf '%s=%s\n' "$k" "$v" > lower_plain.env
git add lower_plain.env
out="$(bash scripts/check_no_secrets.sh 2>&1)" && rc=0 || rc=$?
if [ "$rc" -eq 0 ] || ! grep -F -q "lower_plain.env:1" <<< "$out"; then
  echo "FAIL: lower_plain was not caught"
  exit 1
fi
if grep -F -q -- "$v" <<< "$out"; then
  echo "FAIL: checker printed the secret value"
  exit 1
fi
git rm -q --cached -f lower_plain.env
rm -f lower_plain.env
v="notareal"
v="${v}secret3333"
printf '%s=%s\n' "db_${k}" "$v" > lower_prefixed.env
git add lower_prefixed.env
out="$(bash scripts/check_no_secrets.sh 2>&1)" && rc=0 || rc=$?
if [ "$rc" -eq 0 ] || ! grep -F -q "lower_prefixed.env:1" <<< "$out"; then
  echo "FAIL: lower_prefixed was not caught"
  exit 1
fi
if grep -F -q -- "$v" <<< "$out"; then
  echo "FAIL: checker printed the secret value"
  exit 1
fi
git rm -q --cached -f lower_prefixed.env
rm -f lower_prefixed.env
v="notareal"
v="${v}secret4444"
printf '%s = "%s"\n' "$k" "$v" > lower_spaced_quoted.cfg
git add lower_spaced_quoted.cfg
out="$(bash scripts/check_no_secrets.sh 2>&1)" && rc=0 || rc=$?
if [ "$rc" -eq 0 ] || ! grep -F -q "lower_spaced_quoted.cfg:1" <<< "$out"; then
  echo "FAIL: lower_spaced_quoted was not caught"
  exit 1
fi
if grep -F -q -- "$v" <<< "$out"; then
  echo "FAIL: checker printed the secret value"
  exit 1
fi
echo "test_check_no_secrets: OK"
