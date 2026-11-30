from __future__ import annotations

from pathlib import Path

import pytest

from harness.config import SessionConfig, load_config
from harness.guardrails import rule_ids

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def config() -> SessionConfig:
    return load_config(ROOT / "config" / "risk_limits.yaml", known_rules=rule_ids())
