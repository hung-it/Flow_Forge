import re
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Header, Request, Response
from pydantic import BaseModel, Field, JsonValue
from sqlalchemy.exc import DBAPIError

from flowforge import observability as obs
from flowforge.auth.routes import CurrentUser
from flowforge.contracts import Contract
from flowforge.errors import ApiError
from flowforge.persistence import POSTGRES_INTEGER_MAX
from flowforge.projects.routes import Limit, Offset

from . import service
from .input import ExactJson, load_exact_json

router = APIRouter(prefix="/api/v1", tags=["runs"])

RunStatus = Literal["PENDING", "RUNNING", "SUCCEEDED", "FAILED", "CANCELED"]
TaskStatus = Literal[
    "PENDING",
    "READY",
    "QUEUED",
    "RUNNING",
    "RETRY_WAIT",
    "SUCCEEDED",
    "FAILED",
    "SKIPPED",
    "CANCELED",
]


class RunInput(Contract):
    version: int = Field(ge=1, le=POSTGRES_INTEGER_MAX)
    input: dict[str, JsonValue]


class RunAccepted(BaseModel):
    run_id: UUID
    status: RunStatus


class RunOutput(RunAccepted):
    project_id: UUID
    workflow_id: UUID
    workflow_version_id: UUID
    version: int
    created_by: UUID
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class TaskOutput(BaseModel):
    task_id: UUID
    node_key: str
    status: TaskStatus
    attempt_count: int
    predecessor_task_ids: list[UUID]


class AttemptOutput(BaseModel):
    attempt_no: int
    dispatch_generation: int
    worker_id: str
    status: Literal["RUNNING", "SUCCEEDED", "FAILED", "LOST", "CANCELED"]
    error_code: str | None
    started_at: datetime
    finished_at: datetime | None


def timestamp_filter(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.utcoffset() is not None:
            return parsed.astimezone(UTC)
    except (OverflowError, ValueError):
        pass
    raise ApiError(
        422, "INVALID_TIME_RANGE",
        "Use ISO 8601 timestamps with a time zone and a UTC year from 1 to 9999",
    )


@router.post("/workflows/{workflow_id}/runs", status_code=202, response_model=RunAccepted)
async def create(
    workflow_id: UUID,
    body: RunInput,
    request: Request,
    response: Response,
    actor: CurrentUser,
    idempotency_key: Annotated[list[str] | None, Header(alias="Idempotency-Key")] = None,
) -> dict[str, Any]:
    key = None
    if idempotency_key is not None:
        if len(idempotency_key) != 1 or not re.fullmatch(
            r"[A-Za-z0-9._~-]{1,128}", idempotency_key[0]
        ):
            raise ApiError(422, "INVALID_IDEMPOTENCY_KEY", "Invalid Idempotency-Key")
        key = idempotency_key[0]
    # FastAPI validated the public body model. Read the cached bytes for the exact number values.
    try:
        exact = cast(dict[str, ExactJson], load_exact_json(await request.body()))
    except (ValueError, RecursionError) as error:
        raise ApiError(422, "VALIDATION_ERROR", "Invalid run input JSON") from error
    with obs.span("run.create") as operation:
        try:
            result = await service.create(
                request.app.state.engine, actor, workflow_id, body.version,
                cast(dict[str, ExactJson], exact["input"]), key,
            )
        except DBAPIError as error:
            if getattr(error.orig, "sqlstate", None) != "22003":
                raise
            raise ApiError(
                422, "VALIDATION_ERROR", "Run input number exceeds the supported range"
            ) from error
        operation.set_attribute("flowforge.run.id", str(result["run_id"]))
    response.headers["Location"] = f"/api/v1/runs/{result['run_id']}"
    return result


@router.get("/runs", response_model=list[RunOutput])
async def listing(
    request: Request,
    actor: CurrentUser,
    project_id: UUID | None = None,
    limit: Limit = 20,
    offset: Offset = 0,
    workflow_id: UUID | None = None,
    status: RunStatus | None = None,
    created_from: str | None = None,
    created_to: str | None = None,
) -> list[dict[str, Any]]:
    start, end = timestamp_filter(created_from), timestamp_filter(created_to)
    if start is not None and end is not None and start >= end:
        raise ApiError(422, "INVALID_TIME_RANGE", "End must be after start")
    return await service.list_runs(
        request.app.state.engine, actor, project_id, limit, offset,
        workflow_id=workflow_id, status=status, created_from=start, created_to=end,
    )


@router.get("/runs/{run_id}", response_model=RunOutput)
async def detail(run_id: UUID, request: Request, actor: CurrentUser) -> dict[str, Any]:
    return await service.detail(request.app.state.engine, actor, run_id)


@router.post("/runs/{run_id}/cancel", response_model=RunOutput)
async def cancel(run_id: UUID, request: Request, actor: CurrentUser) -> dict[str, Any]:
    with obs.span("run.cancel", attributes={"flowforge.run.id": str(run_id)}):
        return await service.cancel(request.app.state.engine, actor, run_id)


@router.get("/runs/{run_id}/tasks", response_model=list[TaskOutput])
async def tasks(
    run_id: UUID,
    request: Request,
    actor: CurrentUser,
    limit: Limit = 20,
    offset: Offset = 0,
) -> list[dict[str, Any]]:
    return await service.tasks(request.app.state.engine, actor, run_id, limit, offset)


@router.get("/tasks/{task_id}/attempts", response_model=list[AttemptOutput])
async def attempts(
    task_id: UUID, request: Request, actor: CurrentUser, limit: Limit = 20, offset: Offset = 0,
) -> list[dict[str, Any]]:
    return await service.attempts(request.app.state.engine, actor, task_id, limit, offset)
