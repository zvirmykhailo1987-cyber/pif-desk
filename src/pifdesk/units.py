# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""Concentrations as exact decimals.

Every concentration in the product is a ``Decimal`` percentage by weight (w/w) of the finished product. Text such as
``"0,5 %"``, ``"5000 ppm"``, ``"1 g/100 g"`` or ``"20 mg/kg"`` is parsed exactly; anything else is ``None`` (unknown),
never a guess. Rounding happens only for display, at four decimals, half up, as a formula sheet would print it.
"""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

HUNDRED = Decimal(100)
QUANT = Decimal("0.0001")

_NUM = r"(\d{1,7}(?:[.,]\d{1,8})?)"
_PATTERNS: list[tuple[re.Pattern[str], Decimal]] = [
    (re.compile(rf"^{_NUM}\s*%\s*(?:w/w|p/p|m/m)?$"), Decimal(1)),
    (re.compile(rf"^{_NUM}\s*ppm$"), Decimal("0.0001")),
    (re.compile(rf"^{_NUM}\s*mg/kg$"), Decimal("0.0001")),
    (re.compile(rf"^{_NUM}\s*g/100\s*g$"), Decimal(1)),
    (re.compile(rf"^{_NUM}\s*g/kg$"), Decimal("0.1")),
    (re.compile(rf"^{_NUM}\s*mg/g$"), Decimal("0.1")),
    (re.compile(rf"^{_NUM}$"), Decimal(1)),  # a bare number in a formula column is a percentage
]


def to_decimal(token: str) -> Decimal | None:
    """'0,5' or '0.5' -> Decimal('0.5'); a thousands separator or anything odd -> None."""
    token = token.strip()
    if not re.fullmatch(r"\d{1,7}(?:[.,]\d{1,8})?", token):
        return None
    try:
        return Decimal(token.replace(",", "."))
    except InvalidOperation:  # pragma: no cover - the pattern above admits only valid literals
        return None


def parse_percent(text: str) -> Decimal | None:
    """A concentration as written in a formula or a sheet -> percent w/w, or None when it is not one exact value."""
    t = " ".join(text.strip().lower().replace(" ", " ").split())
    for pattern, factor in _PATTERNS:
        m = pattern.match(t)
        if m:
            value = to_decimal(m.group(1))
            if value is None:  # pragma: no cover - guarded by the pattern
                return None
            pct = value * factor
            return pct if pct <= HUNDRED else None
    return None


_LIMIT = re.compile(r"(\d{1,6}(?:[.,]\d{1,6})?)\s*(%|ppm|mg/kg)", re.I)
_LIMIT_FACTOR = {"%": Decimal(1), "ppm": Decimal("0.0001"), "mg/kg": Decimal("0.0001")}


def parse_limit(text: str) -> Decimal | None:
    """The first concentration in an annex cell as % w/w: '0,5 % (as acid)' -> 0.5, '100 mg/kg' -> 0.01, '5ppm' -> 0.0005;
    None if the cell has none."""
    m = _LIMIT.search(text or "")
    if not m:
        return None
    v = to_decimal(m.group(1))
    return None if v is None else v * _LIMIT_FACTOR[m.group(2).lower()]


_AS = [
    re.compile(r"\(\s*(?:expressed\s+|calculated\s+)?as\s+([^)]{1,60})\)", re.I),
    re.compile(r"\b(?:calculated|expressed)\s+as\s+([A-Za-z0-9][A-Za-z0-9 ]{0,40}?)\s*(?:[.,;(]|$)", re.I | re.M),
    re.compile(r"\(\s*(acid)\s*\)", re.I),
]


def expressed_as(text: str) -> str:
    """'0,2 % (as zinc)' -> 'zinc', '0,15 % calculated as F' -> 'f', '2,5 % (acid)' -> 'acid'; '' when on the substance."""
    for rx in _AS:
        m = rx.search(text or "")
        if m:
            return m.group(1).strip().lower()
    return ""


def show(value: Decimal | None) -> str:
    """Display form: '0,5000 %' -> '0,5'; None -> '—'. Italian decimal comma, trailing zeros removed."""
    if value is None:
        return "—"
    q = value.quantize(QUANT, rounding=ROUND_HALF_UP)
    s = format(q.normalize(), "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s.replace(".", ",")


def formula_total(values: list[Decimal]) -> Decimal:
    return sum(values, Decimal(0))


def sums_to_hundred(values: list[Decimal], tolerance: Decimal = Decimal(0)) -> bool:
    """Exact check: the declared percentages add up to 100 within ``tolerance`` (zero by default)."""
    return abs(formula_total(values) - HUNDRED) <= tolerance


_OTHER_LIMIT = re.compile(
    r"(?:maximum concentration|concentrazione massima)[^%]{0,120}?(?:must not exceed|not exceed|non deve superare|non superi)\s*"
    r"(\d{1,3}(?:[.,]\d{1,6})?)\s*%(?:\s*(?:calculated|expressed|calcolat[ao]|espress[ao])\s+(?:as|come)\s+[^.;\n]{1,40})?",
    re.I,
)


def limit_in_other(text: str) -> tuple[Decimal | None, str]:
    """A limit written in the 'Other' column ('the maximum concentration applied to hair must not exceed 2 % calculated
    as free base') -> (2, 'the matching words'); (None, '') when there is none."""
    m = _OTHER_LIMIT.search(text or "")
    return (to_decimal(m.group(1)), m.group(0)) if m else (None, "")
