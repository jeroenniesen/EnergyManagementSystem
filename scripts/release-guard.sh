#!/usr/bin/env bash
# Resolve a *published* release to an immutable commit on main. The one exception
# is the release workflow's own reservation for the exact SHA that passed its CI.
set -euo pipefail

mode="${1:?expected latest, published, claim, reserved, newest or main}"
tag="${2:-}"
expected="${3:-}"
case "$mode" in
  newest)
    # A relay-first rollout can be live before its GitHub Release is public.
    # Run inside the promotion concurrency group, including on manual rebuilds.
    [[ "$tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]
    git ls-remote --refs --tags origin 'refs/tags/v*' | python3 -c '
import re, sys
def version(tag):
    return tuple(map(int, tag[1:].split(".")))
for line in sys.stdin:
    other = line.strip().split("refs/tags/")[-1]
    if re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", other) and version(other) > version(sys.argv[1]):
        sys.exit(f"Newer release tag {other} exists. Check pending publications before promotion.")
' "$tag"
    exit 0
    ;;
  latest)
    doc=$(gh api "repos/$GITHUB_REPOSITORY/releases/latest")
    tag=$(jq -er '.tag_name' <<<"$doc")
    [[ "$tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]
    ;;
  published|reserved|claim)
    [[ "$tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?$ ]]
    if [ "$mode" = published ]; then
      doc=$(gh api "repos/$GITHUB_REPOSITORY/releases/tags/$tag")
    else
      [[ "$expected" =~ ^[0-9a-f]{40}$ ]]
      if [ "$mode" = claim ]; then
        # A failed job may already have reserved this exact tag. Never move a ref.
        git fetch --quiet --no-tags origin refs/heads/main
        git merge-base --is-ancestor "$expected" FETCH_HEAD
        existing=$(git ls-remote --refs origin "refs/tags/$tag")
        if [ -z "$existing" ]; then
          gh api --method POST "repos/$GITHUB_REPOSITORY/git/refs" \
            -f ref="refs/tags/$tag" -f sha="$expected" --silent
        fi
        mode=reserved
      fi
    fi
    ;;
  main)
    git fetch --quiet --no-tags origin refs/heads/main
    git merge-base --is-ancestor HEAD FETCH_HEAD
    exit 0
    ;;
  *) exit 2 ;;
esac
if [ "$mode" != reserved ]; then
  jq -e --arg tag "$tag" '
    .tag_name == $tag and .draft == false and (.published_at | type == "string" and length > 0)
    and (.prerelease == false or ($tag | contains("-")))
  ' <<<"$doc" >/dev/null
fi
git fetch --quiet --no-tags origin "refs/tags/$tag"
commit=$(git rev-parse --verify "FETCH_HEAD^{commit}")
if [ -n "$expected" ] && [ "$expected" != "$commit" ]; then
  echo "Release tag no longer matches the verified commit" >&2
  exit 1
fi
git fetch --quiet --no-tags origin refs/heads/main
git merge-base --is-ancestor "$commit" FETCH_HEAD
printf '%s %s\n' "$tag" "$commit"
