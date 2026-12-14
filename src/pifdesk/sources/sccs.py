# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""An SCCS opinion (public PDF) -> numbered paragraphs with page numbers.

The running header of each page (opinion number, "Final Opinion", title line, rule, page number) is removed; the cover,
the "About Scientific Committees" page and the table of contents are skipped; paragraphs are cut at blank lines, short
fragments are joined to the next one and long ones are split at sentence ends, so that a citation such as
"SCCS/1601/18 §42 (p. 21)" points at a passage a person can find in the PDF.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from pypdf import PdfReader

MIN_LEN, MAX_LEN = 220, 1400


@dataclass
class SccsParagraph:
    pid: str  # "SCCS/1601/18§42"
    opinion: str
    n: int
    page: int
    text: str

    def as_json(self) -> dict[str, Any]:
        return asdict(self)


def clean_page(text: str, opinion: str) -> list[str]:
    """Lines of a page without the running header and footer."""
    lines = [ln.rstrip() for ln in text.splitlines()]
    out: list[str] = []
    for i, ln in enumerate(lines):
        s = ln.strip()
        head = i < 8 and (
            s.startswith(opinion)
            or s in ("Final Opinion", "Final version", "Opinion")
            or s.startswith("Opinion on ")
            or set(s) <= {"_"}
            or s.isdigit()
        )
        if head:
            continue
        out.append(ln)
    return out


def blocks(lines: list[str]) -> list[str]:
    out: list[str] = []
    cur: list[str] = []
    for ln in lines:
        if not ln.strip():
            if cur:
                out.append(" ".join(" ".join(cur).split()))
                cur = []
            continue
        cur.append(ln.strip())
    if cur:
        out.append(" ".join(" ".join(cur).split()))
    return [b for b in out if b]


def split_long(text: str) -> list[str]:
    if len(text) <= MAX_LEN:
        return [text]
    parts = re.split(r"(?<=[.;])\s+(?=[A-Z(])", text)
    out, cur = [], ""
    for p in parts:
        if cur and len(cur) + len(p) + 1 > MAX_LEN:
            out.append(cur)
            cur = p
        else:
            cur = f"{cur} {p}".strip()
    if cur:
        out.append(cur)
    return out


def skip_page(text: str) -> bool:
    low = text.lower()
    return "table of contents" in low or "about scientific committees" in low or ("the sccs adopted" in low and len(text) < 900)


_PEOPLE = re.compile(r"\b(?:Dr|Prof)\.?\s+[A-Z]")


def about_people(text: str) -> bool:
    """Acknowledgements and member lists name people: they are not kept (no personal data in the repository)."""
    low = text.lower()
    return len(_PEOPLE.findall(text)) >= 2 or low.startswith(("acknowledgments", "acknowledgements")) or "@" in text


def paragraphs(path: Path, opinion: str) -> list[SccsParagraph]:
    reader = PdfReader(str(path))
    out: list[SccsParagraph] = []
    pending, pending_page = "", 0
    for page_no, page in enumerate(reader.pages, start=1):
        raw = page.extract_text() or ""
        if skip_page(raw):
            continue
        for b in blocks(clean_page(raw, opinion)):
            if pending:
                b = f"{pending} {b}"
                page_used = pending_page
            else:
                page_used = page_no
            if len(b) < MIN_LEN:
                pending, pending_page = b, page_used
                continue
            pending = ""
            if about_people(b):
                continue
            for chunk in split_long(b):
                out.append(SccsParagraph(f"{opinion}§{len(out) + 1}", opinion, len(out) + 1, page_used, chunk))
    if pending:
        out.append(SccsParagraph(f"{opinion}§{len(out) + 1}", opinion, len(out) + 1, pending_page, pending))
    return out
