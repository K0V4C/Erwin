"""Disabled-by-default unified two-maintainer operator package for Erwin (#100)."""

from __future__ import annotations

DEFAULT_ENABLED = False
DEFAULT_MODE = "disabled"

from factory.operator.config import OperatorConfig, load_operator_config

__all__ = [
    "DEFAULT_ENABLED",
    "DEFAULT_MODE",
    "OperatorConfig",
    "load_operator_config",
]
