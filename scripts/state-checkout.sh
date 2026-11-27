#!/usr/bin/env bash
# Executed only on a fresh hosted runner, inside the private code checkout.
set -euo pipefail
test "${GITHUB_REPOSITORY_VISIBILITY}" = private
test -n "${STATE_CHECKOUT}"
test ! -e "${STATE_CHECKOUT}"
branch=studentjob-state
if git ls-remote --exit-code --heads origin "refs/heads/$branch" >/dev/null; then
  git fetch -q --no-tags --depth=1 origin "refs/heads/$branch"
  git worktree add -q --detach "$STATE_CHECKOUT" FETCH_HEAD
else
  result=$?
  test "$result" = 2
  git worktree add -q --detach "$STATE_CHECKOUT" HEAD
  git -C "$STATE_CHECKOUT" switch -q --orphan "$branch"
fi
git config user.name "StudentJobAgent"
git config user.email "studentjob-agent@users.noreply.github.com"
