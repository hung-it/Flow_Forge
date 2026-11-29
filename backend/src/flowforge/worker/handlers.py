import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import cast
from uuid import UUID

from pydantic import Field, JsonValue, field_validator

from flowforge.contracts import Contract


class Document(Contract):
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=12000)

    @field_validator("title", "content")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Must not be blank")
        return value


class Metadata(Contract):
    title: str = Field(min_length=1, max_length=200)
    character_count: int = Field(ge=0)


class Analysis(Contract):
    word_count: int = Field(ge=0)
    line_count: int = Field(ge=0)


class Summary(Contract):
    metadata: Metadata
    analysis: Analysis


class Report(Contract):
    summary: Summary
    report_text: str


class DocumentInput(Contract):
    document: Document


class ReportInput(Contract):
    summary: Summary


Output = dict[str, JsonValue]


@dataclass(frozen=True)
class TaskContext:
    run_id: UUID
    task_id: UUID
    attempt_no: int
    cancelled: asyncio.Event

    @property
    def side_effect_key(self) -> str:
        return f"task:{self.task_id}"


def execute_v1(handler: str, model: Contract, context: TaskContext) -> Output:
    """Pure demo handlers use the same schemas as publication."""
    if context.cancelled.is_set():
        raise asyncio.CancelledError
    if isinstance(model, DocumentInput):
        document = model.document
        if handler == "validate_document":
            return document.model_dump(mode="json")
        if handler == "extract_metadata":
            payload = {"title": document.title, "character_count": len(document.content)}
        else:
            payload = {
                "word_count": len(document.content.split()),
                "line_count": len(document.content.splitlines()),
            }
    elif isinstance(model, Summary):
        payload = model.model_dump(mode="json")
    else:
        summary = cast(ReportInput, model).summary
        payload = {
            "summary": summary.model_dump(mode="json"),
            "report_text": (
                f"{summary.metadata.title}: {summary.analysis.word_count} words, "
                f"{summary.analysis.line_count} lines, "
                f"{summary.metadata.character_count} characters"
            ),
        }
    return cast(Output, payload)


@dataclass(frozen=True)
class Handler:
    input_type: type[Contract]
    output_type: type[Contract]
    execute: Callable[[Contract, TaskContext], Output]


# Retain old registrations while workflow snapshots can reference them.
HANDLERS: dict[tuple[str, int], Handler] = {
    ("validate_document", 1): Handler(
        DocumentInput, Document, partial(execute_v1, "validate_document"),
    ),
    ("extract_metadata", 1): Handler(
        DocumentInput, Metadata, partial(execute_v1, "extract_metadata"),
    ),
    ("analyze_content", 1): Handler(
        DocumentInput, Analysis, partial(execute_v1, "analyze_content"),
    ),
    ("aggregate", 1): Handler(Summary, Summary, partial(execute_v1, "aggregate")),
    ("generate_report", 1): Handler(ReportInput, Report, partial(execute_v1, "generate_report")),
}


def current_handler(name: str) -> tuple[int, Handler]:
    version = max(version for handler, version in HANDLERS if handler == name)
    return version, HANDLERS[(name, version)]
