#!/usr/bin/env bash
# Merges upstream Mailspring into a sync branch and resolves the conflicts that have a known
# answer. Anything else is left for review. See docs/upstream-sync.md.
set -euo pipefail

UPSTREAM_URL=https://github.com/Foundry376/Mailspring.git
UPSTREAM_REF=upstream/master
cd "$(git rev-parse --show-toplevel)"

case "${1:-}" in
  --verify)
    shift
    exec python3 scripts/upstream_policy.py verify "$@"
    ;;
  --resolve)
    shift
    exec python3 scripts/upstream_policy.py resolve "$@"
    ;;
  '') ;;
  *)
    echo "Usage: $0 [--verify | --resolve] [--base REF] [--upstream REF]" >&2
    exit 2
    ;;
esac

if [ -n "$(git status --porcelain)" ]; then
  echo "Commit or stash your changes first." >&2
  exit 1
fi

python3 scripts/upstream_policy.py check

git remote get-url upstream >/dev/null 2>&1 || git remote add upstream "$UPSTREAM_URL"
git config rerere.enabled true
git config rerere.autoupdate true
git config merge.conflictStyle zdiff3

git fetch upstream master

behind=$(git rev-list --count "HEAD..$UPSTREAM_REF")
if [ "$behind" -eq 0 ]; then
  echo "Already up to date with $UPSTREAM_REF."
  exit 0
fi
echo "Merging $behind upstream commits."

branch="sync/upstream-$(date +%Y-%m-%d)"
if git show-ref --verify --quiet "refs/heads/$branch"; then
  branch="$branch-$(git rev-parse --short "$UPSTREAM_REF")"
fi
git switch -c "$branch"

merge_failed=0
git merge --no-commit --no-ff "$UPSTREAM_REF" || merge_failed=1

# Apply declared redirects, deletions, manifest branding, and desktop substitutions first.
# Manifest resolution must precede lockfile regeneration, which reads package.json.
# The report includes incoming source and specs even when a redirect hides their diff.
python3 scripts/upstream_policy.py resolve

if [ "$merge_failed" -eq 1 ]; then
  for lockfile in package-lock.json app/package-lock.json; do
    if git status --porcelain -- "$lockfile" | grep -q '^UU'; then
      git checkout --theirs -- "$lockfile"
      npm install --package-lock-only --ignore-scripts --prefix "$(dirname "$lockfile")"
      git add "$lockfile"
    fi
  done
fi

remaining=$(git diff --name-only --diff-filter=U)
echo
if [ -n "$remaining" ]; then
  echo "Resolve these by hand, then follow the remaining steps:"
  echo "$remaining" | sed 's/^/  /'
  echo
fi
echo "Next, on $branch:"
echo "  git add <resolved files>"
echo "  scripts/sync-upstream.sh --verify"
echo "  npm run typecheck && npm run lint:check && npm test"
echo "  python3 -m unittest discover -s scripts -p 'test_upstream_policy.py'"
echo "Install dependencies first if package manifests or lockfiles changed."
echo "  git commit"
echo "  git switch master && git merge --ff-only $branch && git push origin master"
