#!/bin/sh
set -eu

# Arguments come from the trusted workflow or protected CI configuration.
inputs=${1:?Contract input directory required}
output=${2:?Evidence output directory required}
image=${GUARDIAN_IMAGE:?Guardian image digest required}
printf '%s\n' "$image" |
    grep -Eq '^registry\.gitlab\.com/hung-it/api_contract_guardian/guardian-cli@sha256:[a-f0-9]{64}$'
printf '%s\n' "${GUARDIAN_BASELINE_SHA:?}" | grep -Eq '^[a-f0-9]{40}$'
printf '%s\n' "${GUARDIAN_CANDIDATE_SHA:?}" | grep -Eq '^[a-f0-9]{40}$'
printf '%s\n' "${GUARDIAN_SOURCE_SHA:?}" | grep -Eq '^[a-f0-9]{40}$'
printf '%s\n' "${GUARDIAN_CI_RUN_ID:?}" | grep -Eq '^[1-9][0-9]{0,18}$'
case "${GUARDIAN_CI_PROVIDER:?}" in
    github) ;;
    gitlab) printf '%s\n' "${GUARDIAN_CI_JOB_ID:?}" | grep -Eq '^[1-9][0-9]{0,18}$' ;;
    *) exit 5 ;;
esac
test -s "$inputs/base.json"
test -s "$inputs/candidate.json"
test -s "$inputs/policy.yml"
mkdir -p "$output"
output=$(cd "$output" && pwd)
inputs=$(cd "$inputs" && pwd)
docker pull "$image"
revision=$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$image")
test "$revision" = "$GUARDIAN_SOURCE_SHA"
chmod a+rx "$inputs"
chmod a+r "$inputs/base.json" "$inputs/candidate.json" "$inputs/policy.yml"
chmod a+rwx "$output"
code=0
docker run --rm --network none --cap-drop ALL --read-only --pids-limit 128 \
    --memory 768m --tmpfs /tmp:rw,nosuid,nodev,mode=1777,size=64m \
    --mount "type=bind,source=$inputs,target=/inputs,readonly" \
    --mount "type=bind,source=$output,target=/output" \
    -e GUARDIAN_BASELINE_SHA -e GUARDIAN_CANDIDATE_SHA -e GUARDIAN_CI_PROVIDER \
    -e GUARDIAN_CI_RUN_ID -e GUARDIAN_CI_JOB_ID "$image" compare \
    --base /inputs/base.json --candidate /inputs/candidate.json \
    --policy /inputs/policy.yml --input-root /inputs --out /output || code=$?
verdict=$(jq -er '.status' "$output/report.json")
case "$code:$verdict" in
    0:PASS|2:FAIL|2:INDETERMINATE|3:INDETERMINATE|4:INDETERMINATE|5:INDETERMINATE) ;;
    *) exit 5 ;;
esac
jq -e --arg provider "$GUARDIAN_CI_PROVIDER" --arg run "$GUARDIAN_CI_RUN_ID" \
    --arg job "${GUARDIAN_CI_JOB_ID:-}" --arg base "$GUARDIAN_BASELINE_SHA" --arg candidate "$GUARDIAN_CANDIDATE_SHA" \
    '.provenance | .ci_provider == $provider and .pipeline_id == $run and
     (.ci_job_id // "") == $job and .baseline_commit_sha == $base and .candidate_commit_sha == $candidate' \
    "$output/report.json" >/dev/null
hash=$(sha256sum "$output/report.json")
jq -n --arg provider "$GUARDIAN_CI_PROVIDER" --arg run "$GUARDIAN_CI_RUN_ID" \
    --arg candidate "$GUARDIAN_CANDIDATE_SHA" --arg baseline "$GUARDIAN_BASELINE_SHA" \
    --arg image "${image#*@}" --arg verdict "$verdict" --arg report "sha256:${hash%% *}" \
    '{provider:$provider,run_id:$run,candidate_sha:$candidate,baseline_sha:$baseline,image_digest:$image,verdict:$verdict,report_sha256:$report}' \
    > "$output/evidence.json"
exit "$code"
