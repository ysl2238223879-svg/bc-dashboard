#!/usr/bin/env bash
# Receipts have already been verified and staged. Never run experimental code with a write token.
set -euo pipefail
branch=refs/heads/research/v2-spot-exit-01
[[ "$GITHUB_REF" == "$branch" && "$GITHUB_EVENT_NAME" == push ]]
[[ "$(git rev-parse HEAD)" == "$GITHUB_SHA" ]]
if git diff --cached --quiet; then echo "No changes"; exit 0; fi
case "$1" in
  paper) allowed='^research/shadow07\.json$' ;;
  queue) allowed='^research/(queue|decisions/[A-Za-z0-9_-]+)\.json$' ;;
  *) exit 1 ;;
esac
git diff --cached --no-renames --name-only | while read -r name; do
  [[ "$name" =~ $allowed ]] || { echo "Refusing $name"; exit 1; }
done
[[ -z "$(git diff --cached --name-only --diff-filter=DTRU)" ]]
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
patch="$RUNNER_TEMP/verified.patch"
git diff --cached --binary > "$patch"
auth=$(printf 'x-access-token:%s' "$GH_TOKEN" | base64 -w0)
echo "::add-mask::$auth"
remote_git() {
  GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=http.https://github.com/.extraheader \
    GIT_CONFIG_VALUE_0="AUTHORIZATION: basic $auth" git "$@"
}
for attempt in 1 2 3; do
  remote_git fetch --no-tags origin "$branch"
  tip=$(git rev-parse FETCH_HEAD)
  git merge-base --is-ancestor "$GITHUB_SHA" "$tip"
  if [[ "$tip" != "$GITHUB_SHA" ]]; then
    # Only tolerate an independent publisher or a request in the other lane.
    changed=$(git diff --name-only --no-renames "$GITHUB_SHA" "$tip")
    if [[ "$1" == paper ]]; then
      if grep -Eq '^(research/(shadow07\.py|shadow07\.json|paper_request\.json|paper_tick\.py|publish\.sh)|\.github/workflows/research-paper\.yml)$' <<< "$changed"; then
        echo "Paper inputs changed; receipt retained"; exit 1
      fi
    elif grep -Evq '^(research/(shadow07|paper_request)\.json|research/README\.md)$' <<< "$changed"; then
      echo "Research inputs changed; receipt retained"; exit 1
    fi
  fi
  git read-tree "$tip"
  git apply --cached "$patch"
  commit=$(git commit-tree "$(git write-tree)" -p "$tip" -m "Archive verified $1 receipt from run $GITHUB_RUN_ID ($GITHUB_SHA)")
  if remote_git push origin "$commit:$branch"; then echo "Archived $commit"; exit 0; fi
  sleep "$attempt"
done
exit 1
