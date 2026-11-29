import hashlib
import json
import math
import re
from decimal import Decimal, InvalidOperation
from typing import Never, cast
from uuid import UUID

type ExactJson = (
    None | bool | str | int | float | Decimal | list[ExactJson] | dict[str, ExactJson]
)


def _reject_constant(_: str) -> Never:
    raise ValueError("Non-finite JSON")


def _parse_stored_integer(value: str) -> int | Decimal:
    try:
        return int(value)
    except ValueError:
        # JSONB expands exponents, which can exceed Python's integer digit limit.
        return Decimal(value)


def load_exact_json(raw: str | bytes | bytearray, *, from_storage: bool = False) -> ExactJson:
    try:
        return cast(ExactJson, json.loads(
            raw, parse_float=Decimal, parse_int=_parse_stored_integer if from_storage else int,
            parse_constant=_reject_constant,
        ))
    except InvalidOperation as error:
        raise ValueError("Invalid JSON number") from error


def dump_exact_json(value: ExactJson) -> str:
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Non-finite JSON")
        approximate = float(value)
        if math.isfinite(approximate):
            legacy = repr(approximate)
            if Decimal(legacy) == value:
                return legacy
        # Keep every significant digit without rounding through Decimal's context.
        sign, digits, exponent = value.as_tuple()
        assert isinstance(exponent, int)
        coefficient = "".join(map(str, digits))
        significant = coefficient.rstrip("0")
        exponent += len(coefficient) - len(significant)
        return ("-" if sign else "") + significant + "e" + str(exponent)
    if isinstance(value, dict):
        return "{" + ",".join(
            json.dumps(key, ensure_ascii=False) + ":" + dump_exact_json(item)
            for key, item in sorted(value.items())
        ) + "}"
    if isinstance(value, list):
        return "[" + ",".join(map(dump_exact_json, value)) + "]"
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def resolve_pointer(value: ExactJson, pointer: str) -> ExactJson:
    if not pointer:
        return value
    if not pointer.startswith("/") or re.search(r"~(?![01])", pointer):
        raise ValueError("Invalid JSON Pointer")
    for raw in pointer[1:].split("/"):
        token = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(value, dict) and token in value:
            value = value[token]
        elif isinstance(value, list) and re.fullmatch(r"0|[1-9][0-9]*", token):
            index = int(token)
            if index >= len(value):
                raise ValueError("Array index out of range")
            value = value[index]
        else:
            raise ValueError("JSON Pointer does not resolve")
    return value


def fingerprint(workflow_id: UUID, version: int, value: dict[str, ExactJson]) -> str:
    canonical = dump_exact_json(
        {"workflow_id": str(workflow_id), "version": version, "input": value},
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
