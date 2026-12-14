# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""The label solver against an independent linear-programming solver (HiGHS via scipy), on random labels."""

from __future__ import annotations

from fractions import Fraction

import pytest
from hypothesis import given
from hypothesis import strategies as st

from pifdesk import reverse as rv
from pifdesk.desk import Desk, apply_assumptions

linprog = pytest.importorskip("scipy.optimize").linprog


def lp(items: list[rv.Item], k: int, j: int, sense: int) -> float | None:
    """Minimum (sense=1) or maximum (sense=-1) of x_j with the 1 % line after the k-th non-colorant."""
    n = len(items)
    idx = [i for i, it in enumerate(items) if not it.colorant]
    bounds = []
    for i, it in enumerate(items):
        lo, hi = float(it.lo), float(it.hi)
        if i in idx:
            if idx.index(i) < k:
                lo = max(lo, 1.0)
            else:
                hi = min(hi, 1.0)
        bounds.append((lo, hi))
    chain = idx[:k]
    a_ub, b_ub = [], []
    for a in range(len(chain) - 1):
        row = [0.0] * n
        row[chain[a + 1]], row[chain[a]] = 1.0, -1.0
        a_ub.append(row)
        b_ub.append(0.0)
    c = [0.0] * n
    c[j] = float(sense)
    r = linprog(c, A_ub=a_ub or None, b_ub=b_ub or None, A_eq=[[1.0] * n], b_eq=[100.0], bounds=bounds, method="highs")
    return None if r.status != 0 else float(r.fun) * sense


@st.composite
def labels(draw: st.DrawFn) -> list[rv.Item]:
    m = draw(st.integers(1, 7))
    r = draw(st.integers(0, 2))
    items = [rv.Item(f"x{i}") for i in range(m)] + [rv.Item(f"CI {77000 + i}", colorant=True) for i in range(r)]
    for it in items:
        if draw(st.booleans()) and draw(st.booleans()):
            it.hi = Fraction(draw(st.sampled_from([1, 2, 5, 30, 100])))
        if draw(st.integers(0, 6)) == 0:
            it.lo = Fraction(draw(st.sampled_from([0, 1, 2, 10])))
    return items


@given(labels())
def test_bounds_equal_the_lp_optimum_and_witnesses_are_valid(items: list[rv.Item]) -> None:
    m = sum(1 for it in items if not it.colorant)
    for k in range(m + 1):
        fr = rv.frame(items, k)
        for j in range(len(items)):
            hi_lp, lo_lp = lp(items, k, j, -1), lp(items, k, j, 1)
            if fr is None:
                assert hi_lp is None
                continue
            assert hi_lp is not None and lo_lp is not None
            t_hi, t_lo = rv.solve_t(fr, j, low=True), rv.solve_t(fr, j, low=False)
            assert t_hi is not None and t_lo is not None
            assert abs(float(t_hi) - hi_lp) < 1e-6 and abs(float(t_lo) - lo_lp) < 1e-6
            for t, low in ((t_hi, True), (t_lo, False)):
                w = rv.witness(fr, j, t, low)
                assert sum(w) == 100 and w[j] == t
                assert all(fr.lo[i] <= w[i] <= fr.hi[i] for i in range(len(w)))
                assert all(w[fr.chain[a]] >= w[fr.chain[a + 1]] for a in range(len(fr.chain) - 1))


@given(labels())
def test_analysis_is_the_union_over_line_positions(items: list[rv.Item]) -> None:
    an = rv.analyse(items)
    for iv in an.intervals:
        j = iv.position - 1
        his = [h for k in an.feasible_k if (h := lp(items, k, j, -1)) is not None]
        los = [lo for k in an.feasible_k if (lo := lp(items, k, j, 1)) is not None]
        assert abs(float(iv.hi.value) - max(his)) < 1e-6
        assert abs(float(iv.lo.value) - min(los)) < 1e-6


@given(st.lists(st.integers(1, 10_000), min_size=1, max_size=9))
def test_a_real_formula_always_lies_inside_its_label_intervals(parts: list[int]) -> None:
    total = sum(parts)
    conc = sorted((Fraction(100 * p, total) for p in parts), reverse=True)
    above = [c for c in conc if c > 1]
    below = [c for c in conc if c <= 1][::-1]  # any order at or below 1 %
    ordered = above + below
    items = [rv.Item(f"x{i}") for i in range(len(ordered))]
    an = rv.analyse(items)
    for iv, true in zip(an.intervals, ordered, strict=True):
        assert iv.lo.value <= true <= iv.hi.value


def test_closed_forms_without_assumptions() -> None:
    an = rv.analyse(rv.parse_label("Aqua, Glycerin, Cetearyl Alcohol, Phenoxyethanol, Parfum"))
    assert [iv.hi.value for iv in an.intervals] == [Fraction(100), Fraction(50), Fraction(100, 3), Fraction(25), Fraction(20)]
    assert an.intervals[0].lo.value == Fraction(20)  # Aqua is the largest of five that add to 100
    assert an.feasible and an.feasible_k == [1, 2, 3, 4, 5]


def test_parse_label_colorants_and_may_contain() -> None:
    items = rv.parse_label("Ingredienti: Aqua, Glycerin, [+/- CI 77891, CI 77491], Parfum.")
    assert [(it.name, it.colorant) for it in items] == [
        ("Aqua", False), ("Glycerin", False), ("CI 77891", True), ("CI 77491", True), ("Parfum", False),
    ]  # fmt: skip
    assert rv.parse_label("") == []


def test_assumptions_tighten_and_infeasible_is_reported(desk: Desk) -> None:
    items = rv.parse_label("Aqua, Glycerin, Salicylic Acid, Phenoxyethanol")
    notes = apply_assumptions(items, "Phenoxyethanol <= 1\nAqua >= 60\nGlycerin = 3\nnonsense\nUnicorn <= 2")
    assert (
        any("Ipotesi" in n for n in notes)
        and any("non letta" in n for n in notes)
        and any("non è nell'etichetta" in n for n in notes)
    )
    an = rv.analyse(items)
    sal = an.intervals[2]
    assert sal.hi.value <= 3  # below Glycerin's 3 %
    impossible = rv.parse_label("Aqua, Glycerin")
    apply_assumptions(impossible, "Aqua <= 10")
    assert not rv.analyse(impossible).feasible
    res = desk.label("Aqua, Glycerin, Salicylic Acid, Phenoxyethanol", "face_cream", "", "2026-11-01")
    flags = {r["name"]: r["flag"] for r in res["rows"]}
    assert flags["Salicylic Acid"] == "potrebbe superare" and flags["Glycerin"] == ""
    certain = desk.label("Isobutylparaben, Aqua", "face_cream", "", "2026-11-01")
    assert certain["rows"][0]["flag"] == "vietato"
    over = desk.label("Aqua, Salicylic Acid", "face_cream", "Salicylic Acid >= 5", "2026-11-01")
    assert {r["name"]: r["flag"] for r in over["rows"]}["Salicylic Acid"] == "supera certamente"
    within = desk.label(
        "Aqua, Glycerin, Cetearyl Alcohol, Panthenol, Allantoin, Xanthan Gum, Phenoxyethanol", "face_cream", "", "2026-11-01"
    )
    assert {r["name"]: r["flag"] for r in within["rows"]}["Phenoxyethanol"] == "potrebbe superare"
    assert "Massimo" in rv.explain(an.intervals[0], items)
    assert rv.dec(Fraction(1, 3)) == rv.dec(Fraction(3333, 10000))


def test_ci_numbers_are_colorants_anywhere() -> None:
    items = rv.parse_label("Aqua, CI 77891, Glycerin")
    assert [it.colorant for it in items] == [False, True, False]
