# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""The graph view: on every demo neighbourhood no two labels intersect, every label stays inside the drawing, and the
server's layout equals the one recorded for the JavaScript module (tests/js/graphs.json)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from pifdesk import charts

FIXTURE = Path(__file__).parent / "js" / "graphs.json"
CASES = json.loads(FIXTURE.read_text(encoding="utf-8"))


def intersect(a: tuple[float, ...], b: tuple[float, ...]) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def assert_clean(lay: dict[str, Any]) -> None:
    boxes = charts.label_boxes(lay)
    for i, a in enumerate(boxes):
        assert a[0] >= 0 and a[2] <= lay["w"] and a[1] >= 0 and a[3] <= lay["h"], a
        for b in boxes[i + 1 :]:
            assert not intersect(a, b), (a, b)


def test_fixture_covers_the_demo_graphs() -> None:
    assert len(CASES) > 50
    assert any(n["kind"] == "act" for c in CASES for n in c["graph"]["nodes"])


@pytest.mark.parametrize("case", CASES, ids=[c["center"] for c in CASES])
def test_demo_graphs_have_no_overlapping_labels(case: dict[str, Any]) -> None:
    lay = charts.tree(case["graph"], case["center"])
    assert lay == case["layout"]  # the JavaScript module must produce the same (tests/js/pif.test.mjs)
    assert_clean(lay)
    assert len(lay["nodes"]) == len(case["graph"]["nodes"])


def test_acts_are_shortened_to_their_number() -> None:
    assert (
        charts.short_label({"kind": "act", "label": "COMMISSION REGULATION (EU) 2021/850 of 26 May 2021"}) == "Reg. (UE) 2021/850"
    )
    assert (
        charts.short_label({"kind": "act", "label": "COMMISSION REGULATION (EU) No 344/2013 of 4 April 2013"})
        == "Reg. (UE) 344/2013"
    )
    assert charts.short_label({"kind": "act", "label": "Corrigendum"}) == "Corrigendum"
    assert charts.short_label({"kind": "entry", "label": "All. III/98 2021/850"}) == "All. III/98 2021/850"


@given(st.integers(1, 40), st.integers(0, 10), st.text(min_size=1, max_size=120))
def test_any_star_or_chain_stays_clean(n: int, chain: int, label: str) -> None:
    nodes = [{"id": f"n{i}", "kind": "entry", "label": f"{label} {i}"} for i in range(n)]
    edges = [{"from": "n0", "to": f"n{i}", "rel": "voce"} for i in range(1, n)]
    edges += [{"from": f"n{i}", "to": f"n{i + 1}", "rel": "x"} for i in range(1, min(n - 1, chain))]
    nodes.append({"id": "lonely", "kind": "cas", "label": "x" * 300})
    lay = charts.tree({"nodes": nodes, "edges": edges}, "n0")
    assert_clean(lay)
    assert [n["center"] for n in lay["nodes"]].count(True) == 1
