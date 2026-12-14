# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""Text normalisation shared by resolution, retrieval and the verifier."""

from __future__ import annotations

import re
import unicodedata

_STOP = frozenset(
    [
        "a",
        "ad",
        "al",
        "alla",
        "alle",
        "agli",
        "ai",
        "all",
        "che",
        "chi",
        "ci",
        "con",
        "da",
        "dal",
        "dalla",
        "dalle",
        "dei",
        "del",
        "della",
        "delle",
        "di",
        "e",
        "ed",
        "gli",
        "i",
        "il",
        "in",
        "la",
        "le",
        "lo",
        "ma",
        "ne",
        "nei",
        "nel",
        "nella",
        "nelle",
        "non",
        "o",
        "per",
        "piu",
        "quale",
        "quali",
        "quando",
        "se",
        "si",
        "sono",
        "su",
        "sul",
        "sulla",
        "tra",
        "un",
        "una",
        "uno",
        "come",
        "cosa",
        "quanto",
        "questo",
        "questa",
        "ha",
        "hanno",
        "sia",
        "anche",
        "the",
        "of",
        "and",
        "or",
        "to",
        "for",
        "in",
        "on",
        "at",
        "by",
        "with",
        "as",
        "is",
        "are",
        "be",
        "which",
        "that",
        "this",
        "from",
        "an",
        "its",
        "it",
        "not",
        "may",
        "shall",
    ]
)


def fold(text: str) -> str:
    """Lowercase, strip accents, unify dashes and spaces."""
    t = unicodedata.normalize("NFKD", text.lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    t = re.sub(r"[‐-―−]", "-", t)
    return " ".join(t.split())


def inci_key(name: str) -> str:
    """Canonical key of an INCI or chemical name: letters and digits only ('Sodium Lauryl-Sulfate' -> 'sodiumlaurylsulfate')."""
    return re.sub(r"[^a-z0-9]", "", fold(name))


def tokens(text: str) -> list[str]:
    """Search tokens: folded words, numbers kept whole ('0,5' stays one token), stopwords dropped, crude stemming."""
    out = []
    for t in re.findall(r"\d+(?:[.,]\d+)?|[a-z]+", fold(text)):
        if t in _STOP:
            continue
        if t.isalpha() and len(t) > 5:
            t = re.sub(r"(azioni|azione|ations|ation|mente|ioni|ione|ing|ies|es|s|i|e|o|a)$", "", t)
        out.append(t)
    return out


def norm_quote(text: str) -> str:
    """For quote checking: folded, punctuation as spaces, single spaces."""
    return " ".join(re.sub(r"[^\w%]+", " ", fold(text)).split())


def quote_in(quote: str, passage: str) -> bool:
    q = norm_quote(quote)
    return len(q) >= 8 and q in norm_quote(passage)


_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")


def numbers_in(text: str) -> set[str]:
    """Numbers as written, normalised to a dot decimal and without trailing zeros ('0,50' -> '0.5')."""
    out = set()
    for n in _NUMBER.findall(text):
        v = n.replace(",", ".")
        if "." in v:
            v = v.rstrip("0").rstrip(".")
        out.add(v)
    return out


CAS_RE = re.compile(r"^(\d{2,7})-(\d{2})-(\d)$")


def cas_valid(cas: str) -> bool:
    """CAS registry number with a correct check digit."""
    m = CAS_RE.match(cas.strip())
    if not m:
        return False
    digits = (m.group(1) + m.group(2))[::-1]
    return sum((i + 1) * int(d) for i, d in enumerate(digits)) % 10 == int(m.group(3))


EC_RE = re.compile(r"^(\d{3})-(\d{3})-(\d)$")


def ec_valid(ec: str) -> bool:
    """EC (EINECS/ELINCS) number with a correct check digit."""
    m = EC_RE.match(ec.strip())
    if not m:
        return False
    digits = m.group(1) + m.group(2)
    return sum((i + 1) * int(d) for i, d in enumerate(digits)) % 11 % 10 == int(m.group(3))


def damerau(a: str, b: str, cap: int = 3) -> int:
    """Optimal string alignment distance, stopped early above ``cap`` (returns cap + 1)."""
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    prev2: list[int] = []
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        if min(cur) > cap:
            return cap + 1
        prev2, prev = prev, cur
    return min(prev[len(b)], cap + 1)
