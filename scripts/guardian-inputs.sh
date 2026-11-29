#!/bin/sh
set -eu

repo=${1:?Repository required}
output=${2:?Contract input directory required}
base=${GUARDIAN_BASELINE_SHA:?}
candidate=${GUARDIAN_CANDIDATE_SHA:?}
printf '%s\n' "$base" | grep -Eq '^[a-f0-9]{40}$'
printf '%s\n' "$candidate" | grep -Eq '^[a-f0-9]{40}$'
mkdir -p "$output"

extract() {
    entry=$(git -C "$repo" ls-tree "$1" -- "$2")
    case "${entry%% *}" in
        100644|100755) ;;
        *) echo "Missing regular contract file $2 at $1" >&2; return 5 ;;
    esac
    size=$(git -C "$repo" cat-file -s "$1:$2")
    test "$size" -gt 0 && test "$size" -le 5242880
    git -C "$repo" show "$1:$2" > "$3"
}

extract "$base" openapi/flowforge.json "$output/base.json"
extract "$base" .guardian.yml "$output/policy.yml"
extract "$candidate" openapi/flowforge.json "$output/candidate.json"
