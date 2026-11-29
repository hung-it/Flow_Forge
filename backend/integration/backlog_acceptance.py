"""Measure same-generation recovery from a broker backlog in a disposable stack."""

import asyncio
import json
import math
import secrets
import sys
from statistics import median
from urllib.parse import unquote, urlsplit
from uuid import UUID

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from telemetry_acceptance import API, eventually

from flowforge.auth.service import bootstrap
from flowforge.config import Settings

RUNS = 10
NODES = 100
TOTAL = RUNS * NODES


async def enqueue(client, engine):
    email = f"backlog-{secrets.token_hex(6)}@example.com"
    password = secrets.token_urlsafe(24)
    await bootstrap(engine, email, password)
    login = await client.post(API + "/auth/login", headers={"X-FlowForge-CSRF": "1"},
                              json={"email": email, "password": password})
    client.headers["Authorization"] = "Bearer " + login.raise_for_status().json()["access_token"]

    async def post(path, data, headers=None):
        return (await client.post(API + path, json=data, headers=headers)).raise_for_status().json()

    project = await post("/projects", {"name": "Backlog benchmark"})
    workflow = await post(f"/projects/{project['id']}/workflows", {"name": "Backlog workload"})
    path = f"/workflows/{workflow['id']}"
    dag = {"schema_version": 1, "name": "backlog", "edges": [], "nodes": [
        {
            "key": f"validate_{index:03}", "handler": "validate_document", "timeout_seconds": 90,
            "inputs": {"document": {"source": "run_input", "pointer": "/document"}},
        }
        for index in range(NODES)
    ]}
    saved = await client.put(API + path + "/draft", json={"expected_revision": 1, "dag": dag})
    saved.raise_for_status()
    await post(path + "/versions", {"draft_revision": 2})
    await asyncio.gather(*(
        post(path + "/runs", {"version": 1, "input": {
            "document": {"title": "Synthetic backlog", "content": "Verifiable document."},
        }}, {"Idempotency-Key": f"backlog-{index}"}) for index in range(RUNS)
    ))
    return {"workflow": workflow["id"], "runs": RUNS, "nodes_per_run": NODES}


async def queue_stats(client, settings):
    broker = urlsplit(settings.rabbitmq_url)
    credentials = (unquote(broker.username or ""), unquote(broker.password or ""))
    response = await client.get(
        "http://rabbitmq:15672/api/queues/%2F/flowforge.tasks.v1", auth=credentials,
    )
    return response.raise_for_status().json()


async def wait_redrive(client, engine, settings, workflow):
    async def ready():
        async with engine.connect() as conn:
            row = (await conn.execute(text("""
                SELECT count(*) FILTER (
                           WHERE e.dispatch_generation=1 AND e.last_redriven_at IS NOT NULL
                       ) AS redriven,
                       max(EXTRACT(EPOCH FROM (e.last_redriven_at-e.created_at))) AS backlog_seconds
                FROM outbox_events e JOIN task_runs t ON t.id=e.task_run_id
                JOIN workflow_runs r ON r.id=t.run_id WHERE r.workflow_id=:workflow
            """), {"workflow": workflow})).one()
        if row.redriven != TOTAL:
            return None
        queue = await queue_stats(client, settings)
        if queue.get("messages_ready", 0) < 2 * TOTAL:
            return None
        return {"redriven_events": row.redriven, "backlog_seconds": float(row.backlog_seconds),
                "ready_before_workers": queue["messages_ready"]}

    result = await eventually(ready, "redrive records and queued broker deliveries", 210)
    assert result["backlog_seconds"] >= 60
    return result


async def collect(client, engine, settings, workflow):
    params = {"workflow": workflow}
    lock_samples = []
    async with asyncio.timeout(240):
        while True:
            async with engine.connect() as conn:
                lock_samples.append(await conn.scalar(text("""
                    SELECT count(*) FROM pg_stat_activity
                    WHERE datname=current_database() AND wait_event_type='Lock'
                """)))
                runs = (await conn.execute(text("""
                    SELECT status, EXTRACT(EPOCH FROM (finished_at-created_at)) AS seconds
                    FROM workflow_runs WHERE workflow_id=:workflow
                """), params)).all()
            assert not any(row.status in {"FAILED", "CANCELED"} for row in runs)
            if len(runs) == RUNS and all(row.status == "SUCCEEDED" for row in runs):
                break
            await asyncio.sleep(0.1)

    async def drained():
        queue = await queue_stats(client, settings)
        empty = queue.get("messages") == 0 and all(
            queue.get(key, 0) == 0 for key in ("messages_ready", "messages_unacknowledged")
        )
        return queue if empty else None

    queue = await eventually(drained, "broker backlog drain", 60)
    async with engine.connect() as conn:
        counts = (await conn.execute(text("""
            SELECT count(*) AS tasks,
                   count(*) FILTER (WHERE t.status='SUCCEEDED' AND t.result_json IS NOT NULL
                       AND t.attempt_count=1 AND t.dispatch_generation=1
                       AND attempts.total=1 AND attempts.succeeded=1) AS once,
                   CAST(COALESCE(sum(attempts.total), 0) AS bigint) AS attempts
            FROM task_runs t JOIN workflow_runs r ON r.id=t.run_id
            CROSS JOIN LATERAL (
                SELECT count(*) AS total,
                       count(*) FILTER (WHERE a.status='SUCCEEDED'
                           AND a.attempt_no=1 AND a.dispatch_generation=1) AS succeeded
                FROM task_attempts a WHERE a.task_run_id=t.id
            ) attempts
            WHERE r.workflow_id=:workflow
        """), params)).one()
    assert counts.tasks == counts.once == counts.attempts == TOTAL, counts
    durations = sorted(float(row.seconds) for row in runs)
    return {
        "runs_succeeded": len(runs),
        "tasks_succeeded": counts.once,
        "attempts": counts.attempts,
        "extra_task_attempts": counts.attempts - TOTAL,
        "run_seconds_p50": median(durations),
        "run_seconds_p95": durations[math.ceil(0.95 * len(durations)) - 1],
        "postgres_lock_samples": len(lock_samples),
        "postgres_samples_with_lock_wait": sum(n > 0 for n in lock_samples),
        "max_postgres_lock_waiters": max(lock_samples),
        "remaining_broker_messages": queue["messages"],
    }


async def main():
    settings = Settings()
    engine = create_async_engine(settings.database_url)
    phase, *args = sys.argv[1:]
    try:
        async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
            if phase == "enqueue":
                output = await enqueue(client, engine)
            elif phase == "wait-redrive":
                output = await wait_redrive(client, engine, settings, UUID(args[0]))
            elif phase == "collect":
                output = await collect(client, engine, settings, UUID(args[0]))
            else:
                raise ValueError("Expected enqueue, wait-redrive or collect.")
        print(json.dumps(output))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
