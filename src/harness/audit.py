"""JSONL is the source of truth. The evaluation report is derived from it."""

from __future__ import annotations

import json
import math
from pathlib import Path


def write_jsonl(path: Path, events: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as handle:
        for event in events:
            handle.write(json.dumps(_sanitize(event), separators=(",", ":")) + "\n")


def read_jsonl(path: Path) -> list[dict]:
    events: list[dict] = []
    with path.open() as handle:
        for line_no, line in enumerate(handle, start=1):
            text = line.strip()
            if not text:
                continue
            try:
                events.append(json.loads(text))
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_no} is not valid JSON") from exc
    if not events:
        raise ValueError(f"{path} has no events")
    return events


def _sanitize(value: object) -> object:
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return value
    if isinstance(value, dict):
        return {str(key): _sanitize(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_sanitize(item) for item in value]
    return value
