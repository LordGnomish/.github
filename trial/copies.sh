# The check on a copy of another repository: as it is, with a new entry for C, and with this entry in the base.
cd copy || exit 1
git config user.name x; git config user.email x@example.com
check() { echo; echo "=== $1"; python3 -I ../code-scan/code_scan.py; echo "ended with $?"; }
check "as it is, and it is main"
if git ls-files | grep -qE '\.(c|h)$'; then
  mkdir -p .github
  printf '[[elsewhere]]\nlanguage = "c-cpp"\nreason = "Only a trial."\nwaits_until = %s\n' "$(date -d '+10 days' +%F)" > .github/code-scan.toml
  git add .github/code-scan.toml; git commit -qm "An entry for C"
  export GITHUB_REF=refs/pull/1/merge
  check "a pull request that brings the entry for C"
  git commit -q --allow-empty -m "Something else"
  check "a pull request, and the base has the entry for C"
fi
echo; echo "=== the repository itself is as it was"; git status --short | head; df -h / | tail -1
