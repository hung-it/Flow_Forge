"""Trusted handler contracts and deterministic immutable publication snapshots."""

import hashlib
import json
from typing import Any

from flowforge.contracts import WorkflowSpec
from flowforge.worker.handlers import current_handler


class InvalidHandlerBindings(ValueError):
    def __init__(self, node_index: int) -> None:
        super().__init__("Handler binding names must match required inputs")
        self.node_index = node_index


def snapshot(raw: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], str]:
    spec = WorkflowSpec.model_validate(raw)
    contracts: dict[str, Any] = {}
    for index, node in enumerate(spec.nodes):
        version, handler = current_handler(node.handler)
        if set(node.inputs) != set(handler.input_type.model_fields):
            raise InvalidHandlerBindings(index)
        contracts[node.handler] = {
            "version": version,
            "input": handler.input_type.model_json_schema(),
            "output": handler.output_type.model_json_schema(),
        }
    dag = spec.model_dump(mode="json")
    dag["nodes"].sort(key=lambda n: n["key"])
    dag["edges"].sort()
    encoded = json.dumps(
        {"dag": dag, "contracts": contracts},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode()
    return dag, contracts, hashlib.sha256(encoded).hexdigest()
