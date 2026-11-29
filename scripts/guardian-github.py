"""Resolve GitHub test-merge commits and publish checks using the Guardian App."""

import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path


def api(path, data=None):
    repository = os.environ["GITHUB_REPOSITORY"]
    request = urllib.request.Request(
        f"https://api.github.com/repos/{repository}/{path}",
        headers={
            "Authorization": "Bearer " + os.environ["GH_TOKEN"],
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        data=None if data is None else json.dumps(data).encode(),
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.load(response)


def eligible(pr):
    return (
        pr["state"] == "open"
        and pr["base"]["ref"] == "main"
        and pr["base"]["repo"]["id"] == pr["head"]["repo"]["id"]
    )


def open_prs(event):
    if os.environ["GITHUB_EVENT_NAME"] == "workflow_dispatch":
        pr = int(event["inputs"]["pr"])
        return [pr] if pr > 0 else []
    run = event.get("workflow_run")
    linked = {}
    if run:
        if (
            run["conclusion"] != "success"
            or run["event"] != "pull_request"
            or (run.get("head_repository") or {}).get("id") != event["repository"]["id"]
        ):
            return []
        linked = {pr["number"]: pr["head"]["sha"] for pr in run["pull_requests"]}
    selected = []
    for page in range(1, 5):
        batch = api(f"pulls?state=open&base=main&per_page=100&page={page}")
        selected.extend(
            pr["number"] for pr in batch
            if eligible(pr) and (
                not run or pr["head"]["sha"] in (run["head_sha"], linked.get(pr["number"]))
            )
        )
        if len(batch) < 100:
            break
    if len(selected) > 256 or len(batch) == 100:
        raise RuntimeError("Too many open pull requests for a single gate run.")
    return selected


def resolve(number):
    for _ in range(8):
        pr = api(f"pulls/{number}")
        if not eligible(pr) or pr["mergeable"] is False:
            return None
        base = api("git/ref/heads/main")["object"]["sha"]
        candidate = pr["merge_commit_sha"]
        head = pr["head"]["sha"]
        if pr["mergeable"] and all(
            isinstance(sha, str) and re.fullmatch("[a-f0-9]{40}", sha)
            for sha in (base, candidate, head)
        ):
            parents = api(f"git/commits/{candidate}")["parents"]
            if [parent["sha"] for parent in parents] == [base, head]:
                return {"base": base, "candidate": candidate, "head": head}
        time.sleep(3)
    raise RuntimeError("GitHub has not computed a test merge against the current main.")


def output(key, value):
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
        stream.write(f"{key}={value}\n")


def publish(number):
    app_token = os.environ.pop("GUARDIAN_APP_TOKEN")
    current = resolve(number)
    if not current or current["candidate"] != os.environ["CANDIDATE"]:
        return
    os.environ["GH_TOKEN"] = app_token
    artifact = os.environ["ARTIFACT_ID"]
    success = os.environ["COMPARE_RESULT"] == "success" and artifact.isdecimal()
    run_id = os.environ["GITHUB_RUN_ID"]
    check = {
        "name": "guardian-contract",
        "head_sha": current["candidate"],
        "status": "completed",
        "conclusion": "success" if success else "failure",
        "details_url": f"https://github.com/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{run_id}",
        "output": {
            "title": "OpenAPI contract verified" if success else "OpenAPI contract gate failed",
            "summary": f"Baseline `{current['base']}` and test merge `{current['candidate']}`.",
        },
    }
    if artifact.isdecimal():
        check["external_id"] = f"{run_id}:{artifact}"
    api("check-runs", check)
    if not success:
        raise SystemExit(1)


if __name__ == "__main__":
    phase, *args = sys.argv[1:]
    if phase == "list":
        numbers = open_prs(json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8")))
        output("prs", json.dumps(numbers))
    elif phase == "resolve":
        for key, value in (resolve(int(args[0])) or {}).items():
            output(key, value)
    elif phase == "publish":
        publish(int(args[0]))
    else:
        raise ValueError("Unknown GitHub gate phase.")
