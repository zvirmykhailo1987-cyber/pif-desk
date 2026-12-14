# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""From an ingredient list as printed to the feasible concentration of each ingredient.

Article 19(1)(g): ingredients are listed in descending order of weight at the time they are added; those at 1 % or less
may follow in any order; colorants may follow in any order after the others. Nothing says where the 1 % line is. So for
every possible position ``k`` of the line (the first ``k`` are above 1 %, the rest at or below) the label gives linear
constraints:

    x1 >= x2 >= ... >= xk >= 1,   0 <= x(k+1..m) <= 1,   colorants >= 0,   sum = 100,

plus optional bounds a person states (a known concentration, "assume this preservative is at most 1 %"). For each ``k``
the minimum and maximum of each ingredient is a one-dimensional monotone problem: fix the ingredient at ``t`` and push the
others to their least (or greatest) values compatible with the order; the total is a non-decreasing, piecewise-linear
function of ``t``. It is solved exactly with fractions at its breakpoints. The interval of an ingredient is the union over
all feasible ``k``. Every bound comes with a witness: a complete formula that satisfies the label and reaches it.
The tests compare every bound with a linear-programming solver on random labels.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction

INF = Fraction(10**9)
HUNDRED = Fraction(100)
ONE = Fraction(1)


@dataclass
class Item:
    name: str
    colorant: bool = False
    lo: Fraction = Fraction(0)  # a person's stated bounds (default: none)
    hi: Fraction = HUNDRED


@dataclass
class Bound:
    value: Fraction
    k: int  # where the 1 % line was (number of ingredients above it)
    witness: list[Fraction]


@dataclass
class Interval:
    name: str
    position: int  # 1-based position on the label
    colorant: bool
    lo: Bound
    hi: Bound
    above_possible: bool  # can it be above 1 %?
    below_possible: bool

    def as_json(self) -> dict[str, object]:
        return {
            "name": self.name,
            "position": self.position,
            "colorant": self.colorant,
            "min_pct": str(dec(self.lo.value)),
            "max_pct": str(dec(self.hi.value)),
            "max_line_k": self.hi.k,
            "min_line_k": self.lo.k,
            "max_witness": [str(dec(w)) for w in self.hi.witness],
        }


@dataclass
class Analysis:
    items: list[Item]
    intervals: list[Interval] = field(default_factory=list)
    feasible_k: list[int] = field(default_factory=list)

    @property
    def feasible(self) -> bool:
        return bool(self.feasible_k)


def dec(x: Fraction, places: int = 4) -> Decimal:
    q = Decimal(1).scaleb(-places)
    return (Decimal(x.numerator) / Decimal(x.denominator)).quantize(q)


_CI = re.compile(r"^(?:CI\s*\d{5}|\[\s*\+/-\s*\])", re.I)


def parse_label(text: str) -> list[Item]:
    """'Aqua, Glycerin, ..., [+/- CI 77891, CI 77491]' -> items; colorants are CI numbers and what follows '[+/-'."""
    t = text.replace("\n", ",").replace(";", ",")
    t = re.sub(r"^\s*(?:ingredienti|ingredients|inci)\s*:\s*", "", t, flags=re.I)
    out: list[Item] = []
    in_maycontain = False
    for raw in t.split(","):
        s = raw.strip().strip(".")
        if not s:
            continue
        if s.startswith(("[+/-", "[±", "+/-")):
            in_maycontain = True
            s = re.sub(r"^\[?\s*(?:\+/-|±)\s*:?\s*", "", s)
        closing = s.endswith("]")
        s = s.rstrip("]").strip()
        if s:
            out.append(Item(s[:120], colorant=in_maycontain or bool(_CI.match(s))))
        if closing:
            in_maycontain = False
    return out[:200]


# ── one position of the 1 % line ─────────────────────────────────────────────────────────────────────────────────────


@dataclass
class Frame:
    """Bounds of every variable for one k; the first k (non-colorants) form a non-increasing chain."""

    lo: list[Fraction]
    hi: list[Fraction]
    chain: list[int]  # indices of the chain, in label order


def frame(items: list[Item], k: int) -> Frame | None:
    idx = [i for i, it in enumerate(items) if not it.colorant]
    lo = [it.lo for it in items]
    hi = [min(it.hi, HUNDRED) for it in items]
    for pos, i in enumerate(idx):
        if pos < k:
            lo[i] = max(lo[i], ONE)
        else:
            hi[i] = min(hi[i], ONE)
    chain = idx[:k]
    # order-consistent bounds: in the chain, a value is at most every bound before it and at least every bound after it
    for a in range(1, len(chain)):
        hi[chain[a]] = min(hi[chain[a]], hi[chain[a - 1]])
    for a in range(len(chain) - 2, -1, -1):
        lo[chain[a]] = max(lo[chain[a]], lo[chain[a + 1]])
    if any(lo[i] > hi[i] for i in range(len(items))):
        return None
    if sum(lo) > HUNDRED or sum(hi) < HUNDRED:
        return None
    return Frame(lo, hi, chain)


def assign(fr: Frame, j: int, t: Fraction, low: bool) -> list[Fraction]:
    """Every variable as low (or high) as the order allows, with variable j fixed at t."""
    x = list(fr.lo if low else fr.hi)
    x[j] = t
    if j in fr.chain:
        pos = fr.chain.index(j)
        for a, i in enumerate(fr.chain):
            if a < pos:
                x[i] = max(x[i], t)  # those before are at least t (their upper bounds are >= hi[j] >= t)
            elif a > pos:
                x[i] = min(x[i], t)  # those after are at most t (their lower bounds are <= lo[j] <= t)
    return x


def total(fr: Frame, j: int, t: Fraction, low: bool) -> Fraction:
    return sum(assign(fr, j, t, low), Fraction(0))


def solve_t(fr: Frame, j: int, low: bool) -> Fraction | None:
    """For low=True: the largest t with the least total <= 100 (the maximum of x_j).
    For low=False: the smallest t with the greatest total >= 100 (the minimum of x_j)."""
    a, b = fr.lo[j], fr.hi[j]
    if a > b:
        return None
    pts = sorted({a, b, *(v for v in fr.lo + fr.hi if a <= v <= b)})
    f = [total(fr, j, p, low) for p in pts]
    if low:
        if f[0] > HUNDRED:
            return None
        best = pts[0]
        for p0, p1, f0, f1 in zip(pts, pts[1:], f, f[1:], strict=False):
            if f1 <= HUNDRED:
                best = p1
                continue
            best = p0 + (HUNDRED - f0) * (p1 - p0) / (f1 - f0) if f1 != f0 else p0
            break
        return best
    if f[-1] < HUNDRED:
        return None
    best = pts[-1]
    for p0, p1, f0, f1 in zip(reversed(pts[:-1]), reversed(pts[1:]), reversed(f[:-1]), reversed(f[1:]), strict=False):
        if f0 >= HUNDRED:
            best = p0
            continue
        best = p1 - (f1 - HUNDRED) * (p1 - p0) / (f1 - f0) if f1 != f0 else p1
        break
    return best


def witness(fr: Frame, j: int, t: Fraction, low: bool) -> list[Fraction]:
    """A complete formula with x_j = t that sums to 100: start from the extreme assignment and move the others."""
    x = assign(fr, j, t, low)
    gap = HUNDRED - sum(x, Fraction(0))
    order = [i for i in range(len(x)) if i != j]
    if gap < 0:
        order.reverse()  # lower from the end of the chain, so that each value can follow the one after it
    # raise (gap > 0) or lower (gap < 0) the others one by one within their bounds and the chain order
    for i in order:
        if gap == 0:
            break
        lo_i, hi_i = fr.lo[i], fr.hi[i]
        if i in fr.chain:
            pos = fr.chain.index(i)
            if pos > 0:
                hi_i = min(hi_i, x[fr.chain[pos - 1]])
            if pos + 1 < len(fr.chain):
                lo_i = max(lo_i, x[fr.chain[pos + 1]])
        d = min(gap, hi_i - x[i]) if gap > 0 else max(gap, lo_i - x[i])
        x[i] += d
        gap -= d
    return x


def analyse(items: list[Item]) -> Analysis:
    out = Analysis(items)
    m = sum(1 for it in items if not it.colorant)
    frames = {k: f for k in range(m + 1) if (f := frame(items, k)) is not None}
    out.feasible_k = sorted(frames)
    pos_of = {i: p for p, i in enumerate(i for i, it in enumerate(items) if not it.colorant)}
    for j, it in enumerate(items):
        best_hi: Bound | None = None
        best_lo: Bound | None = None
        above = below = False
        for k, fr in frames.items():
            t_hi = solve_t(fr, j, low=True)
            t_lo = solve_t(fr, j, low=False)
            if t_hi is None or t_lo is None:
                continue
            if not it.colorant:
                if pos_of[j] < k:
                    above = True
                else:
                    below = True
            if best_hi is None or t_hi > best_hi.value:
                best_hi = Bound(t_hi, k, witness(fr, j, t_hi, low=True))
            if best_lo is None or t_lo < best_lo.value:
                best_lo = Bound(t_lo, k, witness(fr, j, t_lo, low=False))
        if best_hi is None or best_lo is None:
            continue
        out.intervals.append(Interval(it.name, j + 1, it.colorant, best_lo, best_hi, above, below))
    return out


def explain(iv: Interval, items: list[Item]) -> str:
    """Italian sentence: why the maximum is what it is, with the witness formula."""
    w = iv.hi.witness
    k = iv.hi.k
    top = ", ".join(f"{items[i].name} {dec(v, 2)} %" for i, v in enumerate(w) if v > 0)[:400]
    line = f"con la soglia dell'1 % dopo il {k}° ingrediente" if k else "con tutti gli ingredienti all'1 % o meno"
    return (
        f"Massimo {dec(iv.hi.value, 2)} %: è al {iv.position}° posto; {line}, la formula {top} rispetta "
        "l'ordine dell'etichetta e somma 100 %."
    )
