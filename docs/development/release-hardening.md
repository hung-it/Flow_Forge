# Demo and release verification

## Local HTTPS demo

Use a certificate trusted by the browser for the demo hostname. Place `fullchain.pem` and `privkey.pem` in a directory outside the repository. The overlay publishes the dashboard on loopback and uses the same HTTPS origin for API requests.

```powershell
$env:FLOWFORGE_HTTPS_HOST = 'localhost'
$env:FLOWFORGE_HTTPS_ORIGIN = 'https://localhost:18443'
$env:FLOWFORGE_TLS_DIR = (Resolve-Path 'path/to/tls').Path
docker compose -f compose.yaml -f compose.https.yaml up -d --build --wait
```

The API trusts forwarding from the edge proxy's fixed address only. The proxy supplies the actual peer address and HTTPS scheme. Keep the API port private. Set `FLOWFORGE_HTTPS_HOST` to the certificate hostname and use the complete browser origin, including any nondefault port, in `FLOWFORGE_HTTPS_ORIGIN`. If the default edge subnet overlaps a local network, set `FLOWFORGE_HTTPS_SUBNET` and `FLOWFORGE_HTTPS_PROXY_IP` together. Reserve the high address for the proxy and keep unrelated containers off the edge network.

## GitHub contract check

Regenerate the versioned API snapshot whenever the contract changes.

```powershell
uv run --frozen --project backend python scripts/export_openapi.py openapi/flowforge.json
```

1. Review the initial snapshot, workflows and policy on `main`. Configure the repository variables `GUARDIAN_IMAGE` with the official Guardian registry reference by digest and `GUARDIAN_SOURCE_SHA` with the full Guardian commit used to build it. Obtain both from a successful protected GitLab pipeline and confirm the image's OCI revision label.
2. Install a dedicated GitHub App on this repository with repository Checks write permission. Set its ID in `GUARDIAN_APP_ID` and private key in the `GUARDIAN_APP_PRIVATE_KEY` secret of the `guardian-gate` environment. Limit deployments to `main` and protect ownership of the workflow and scripts.
3. Verify the workflow on a same-repository pull request targeting `main`. Require the `guardian-contract` status check on `main`, select the dedicated App as its source, and require the branch to be up to date. Verify a breaking change is blocked, a compatible change passes, and an advance of `main` produces a new check on the new test merge. Check both SHAs in the evidence artifact.

The PR signal has no repository permissions. The trusted workflow resolves the current GitHub test merge, exports it in a job without App credentials, and compares the checked-in snapshot with the generated contract. It obtains both the baseline and policy from the test merge's first parent. A separate job holds the App credential and verifies that the test merge is still current just before it publishes the check. For a manual rerun, dispatch the trusted workflow on `main` with the PR number.

When rerunning only failed jobs, `compare` downloads the exact artifact produced by the completed `export` job. If the artifact has expired, rerun the whole workflow to export it again. Dispatch a new run if the test merge changes.

## GitLab release evidence

Protect GitLab `main` and run the release candidate pipeline on the exact FlowForge SHA that will be released. Set `GUARDIAN_RELEASE_CANDIDATE=1` and `GUARDIAN_RELEASE_BASE_SHA` to the reviewed baseline commit with the OpenAPI snapshot and policy. Configure the same Guardian image digest and revision variables used by GitHub. Confirm the normal checks, Compose and recovery suite, and `guardian_release_evidence` job succeed. Record the full SHA, pipeline URL, test artifacts and Guardian digest before creating a tag or publishing release materials.

GitHub and GitLab evidence artifacts contain `report.json` and `evidence.json`. Publish the unmodified report to the Guardian project with `guardian publish`. A Guardian Maintainer can independently verify it while the CI artifact is available.

## Backlog measurements

Use a disposable Compose project with an isolated database and RabbitMQ queue. Start `api`, `scheduler` and `publisher` without any workers. Run the commands in order and take the workflow ID from the first output.

```text
docker compose exec -T api python integration/backlog_acceptance.py enqueue
docker compose exec -T api python integration/backlog_acceptance.py wait-redrive <workflow-id>
docker compose up -d --no-build --scale worker=4 worker
docker compose exec -T api python integration/backlog_acceptance.py collect <workflow-id>
```

The scenario submits ten runs concurrently with 100 runnable nodes per run. It waits for same-generation redrive after the 60-second threshold and then checks that each task has one successful attempt and that the broker queue drains. The JSON output includes end-to-end run p50 and p95 and sampled PostgreSQL lock waits. The sampled counts describe the observed run and can miss lock waits shorter than the sampling interval.
