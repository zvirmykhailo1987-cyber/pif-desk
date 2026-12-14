# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""Shared fixtures: one desk over the committed slice of EU data (built once), fresh workspaces per test."""

from __future__ import annotations

import os
from collections.abc import Iterator
from decimal import Decimal
from typing import Any

import pytest

os.environ.setdefault("PIF_MODEL_CALLS", "0")  # tests never call a model; fakes only
os.environ.setdefault("PIF_DEMO", "1")

from hypothesis import settings

from pifdesk.checks import Line
from pifdesk.desk import Desk

settings.register_profile("ci", max_examples=120, deadline=None)
settings.register_profile("fast", max_examples=20, deadline=None)  # the mutation check
settings.load_profile(os.environ.get("PIF_HYPOTHESIS", "ci"))


@pytest.fixture(scope="session")
def desk() -> Desk:
    return Desk()


@pytest.fixture
def ws(desk: Desk) -> Iterator[str]:
    w = desk.new_workspace("demo", seed=False)
    yield w
    desk.drop_workspace(w)


def lines(*rows: tuple[str, str, str]) -> list[Line]:
    """('Aqua', '98', 'solvente') rows -> formula lines; 'RM-xxx' names are raw materials."""
    return [Line(t, Decimal(p) if p else None, f, "", t.upper() if t.upper().startswith("RM-") else "") for t, p, f in rows]


def product_dict(
    name: str, kind: str, rows: list[tuple[str, str, str]], label: str = "", inci: str = "", **flags: Any
) -> dict[str, Any]:
    return {
        "name": name,
        "kind": kind,
        "lines": [{"text": t, "pct": p, "function": f} for t, p, f in rows],
        "label_it": label,
        "inci_label": inci,
        "flags": {
            "children_u3": flags.get("children_u3", False),
            "spray": flags.get("spray", False),
            "professional": flags.get("professional", False),
        },
    }
