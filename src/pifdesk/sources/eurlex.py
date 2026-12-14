# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""Parse a consolidated version of Regulation (EC) No 1223/2009 (Cellar XHTML) into plain records.

What comes out:

* the **amending acts** of the version ("►M40 COMMISSION REGULATION (EU) 2021/850 of 26 May 2021", CELEX, OJ date);
* the **entries of Annexes II–VI**: reference number, names, CAS / EC numbers, and per condition (the "(a)", "(b)"
  lettered sub-rows) the product type, the maximum concentration, other conditions and the label warning, each entry with
  the marker ("▼M40") of the act that last changed it;
* **numbered paragraphs** of the articles and of Annexes I and the Preamble to Annexes II–VI, for retrieval and citation.

The parser reads the structure of the Office's converter (classes such as ``modref``, ``title-annex-1``, ``no-parag``),
not the look of the page. Footnote calls inside cells are dropped. Anything it cannot place is skipped and counted, never
invented.
"""

from __future__ import annotations

import itertools
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from xml.etree.ElementTree import Element  # nosec B405 - only the type; parsing goes through defusedxml

from defusedxml.ElementTree import parse as safe_parse

from pifdesk.textnorm import fold

NS = "{http://www.w3.org/1999/xhtml}"
ANNEXES = ("II", "III", "IV", "V", "VI")
_ROMAN = re.compile(r"^ANNEX\s+([IVX]+)\b|^ALLEGATO\s+([IVX]+)\b")
_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12, "gennaio": 1, "febbraio": 2, "marzo": 3,
    "aprile": 4, "maggio": 5, "giugno": 6, "luglio": 7, "agosto": 8, "settembre": 9, "ottobre": 10,
    "novembre": 11, "dicembre": 12,
}  # fmt: skip


@dataclass
class Amendment:
    marker: str  # "M40" (amending act) or "C3" (corrigendum)
    celex: str
    title: str
    oj_date: str  # ISO date of the Official Journal, "" if not stated


@dataclass
class Condition:
    label: str  # "a", "b", ... or "" when the entry has a single condition
    product_type: str
    max_text: str
    other: str
    warning: str
    # footnotes called from a line of this condition: {"col": field, "line": the line, "id": "E0029", "text": …}
    notes: list[dict[str, str]] = field(default_factory=list)
    # when an entry lists several substances on rows of their own, each with its own conditions (V/3: the acid, then
    # its salts), the INCI names and CAS numbers of the substance this condition is for; empty = every substance
    substances: list[str] = field(default_factory=list)
    substance_cas: list[str] = field(default_factory=list)


@dataclass
class Entry:
    annex: str
    ref: str
    chemical_name: str
    inci: str  # "Name of Common Ingredients Glossary" (Annexes III, V, VI) or colour index / name (Annex IV)
    cas: list[str]
    ec: list[str]
    conditions: list[Condition]
    marker: str  # the ▼ marker in force before the entry: "B" (the original act), "M40", "C3", ...
    note: str = ""  # e.g. "REPLACED", "ADDED" from the marker's title
    colour: str = ""  # Annex IV: colour
    # one item per substance row of the entry (III/376: retinol, retinyl acetate, retinyl palmitate), each with the
    # identifiers of its own row
    members: list[dict[str, Any]] = field(default_factory=list)
    notes: list[dict[str, str]] = field(default_factory=list)  # footnotes called from the identification cells
    # from a footnote: products placed on the market from this date must comply; until then the previous wording
    # applies ('From 1 February 2025 cosmetic products containing that substance shall not be placed …')
    applies: dict[str, str] = field(default_factory=dict)


@dataclass
class Paragraph:
    pid: str  # "art10.1", "annexI.A.1", "pre.1"
    where: str  # human label: "Art. 10(1)", "Annex I, Part A, 1"
    text: str


@dataclass
class Parsed:
    title: str
    version_date: str
    amendments: list[Amendment] = field(default_factory=list)
    entries: list[Entry] = field(default_factory=list)
    paragraphs: list[Paragraph] = field(default_factory=list)
    skipped_rows: int = 0
    footnotes: dict[str, str] = field(default_factory=dict)  # id ("E0029") -> text

    def as_json(self) -> dict[str, Any]:
        return asdict(self)


# ── helpers ──────────────────────────────────────────────────────────────────────────────────────────────────────────


def cls(e: Element) -> str:
    return e.get("class", "")


def tag(e: Element) -> str:
    return e.tag.replace(NS, "")


CALL = re.compile(r"⟦(E\d+)⟧")


def text_of(e: Element, calls: bool = False) -> str:
    """Visible text without footnote calls (``<a href="#E0028">(9)</a>``); with ``calls`` a call is kept as the token
    ``⟦E0028⟧`` so that the line it belongs to can be told."""
    parts: list[str] = []

    def walk(x: Element) -> None:
        if tag(x) == "a" and ((x.get("href") or "").startswith("#") or is_marker(x)):
            href = x.get("href") or ""
            if calls and re.fullmatch(r"#E\d+", href):
                parts.append(f" ⟦{href[1:]}⟧")
            if x.tail:
                parts.append(x.tail)
            return
        if x.text:
            parts.append(x.text)
        for c in x:
            walk(c)
        if x.tail:
            parts.append(x.tail)

    if e.text:
        parts.append(e.text)
    for c in e:
        walk(c)
    return " ".join("".join(parts).replace("◄", " ").split())


_MARKER = re.compile(r"^[►▼]?\s*[MCA]\d+$")


def is_marker(a: Element) -> bool:
    """An inline amendment marker (``►M4``, ``▼M32``) inside a cell: a link to the amending act, not text of the law."""
    inner = "".join(a.itertext()).strip()
    return bool(_MARKER.match(inner)) and "celex" in (a.get("href") or "")


def inline_marker(el: Element | None) -> str:
    """The amendment marker written inside a cell (the reference cell of a replaced entry), or ''."""
    if el is None:
        return ""
    for a in el.iter(f"{NS}a"):
        if is_marker(a):
            return "".join(a.itertext()).replace("►", "").replace("▼", "").strip()
    return ""


def paragraphs_of(cell: Element, calls: bool = False) -> list[str]:
    ps = [text_of(p, calls) for p in cell.iter(f"{NS}p")]
    return [p for p in ps if p]


def footnotes(root: Element) -> dict[str, str]:
    """Every footnote of the document: the anchor ``<a id="E0029">`` and the paragraphs next to it."""
    parent = {c: p for p in root.iter() for c in p}
    out: dict[str, str] = {}
    for a in root.iter(f"{NS}a"):
        i = a.get("id", "")
        if re.fullmatch(r"E\d+", i) and a in parent:
            out[i] = " ".join(t for t in (text_of(x) for x in parent[a] if tag(x) == "p") if t)
    return out


def strip_calls(text: str) -> tuple[str, list[str]]:
    ids = CALL.findall(text)
    return " ".join(CALL.sub(" ", text).split()) if ids else text, ids


_PLACED = re.compile(
    r"(?:From|As from)\s+(\d{1,2}\s+[A-Za-z]+\s+\d{4})\b[^.]*?shall not be placed on the (?:Union|Community) market", re.I
)
_AVAILABLE = re.compile(
    r"(?:From|As from)\s+(\d{1,2}\s+[A-Za-z]+\s+\d{4})\b[^.]*?shall not be made available on the (?:Union|Community) market",
    re.I,
)
_UNTIL = re.compile(r"placed on the (?:Union|Community) market until\s+(\d{1,2}\s+[A-Za-z]+\s+\d{4})", re.I)
_UNTIL_AV = re.compile(r"made available on the (?:Union|Community) market until\s+(\d{1,2}\s+[A-Za-z]+\s+\d{4})", re.I)


def next_day(iso: str) -> str:
    from datetime import date, timedelta

    return (date.fromisoformat(iso) + timedelta(days=1)).isoformat()


def transition(note: str) -> dict[str, str]:
    """The dates of a transitional footnote: products placed on the market from ``placed_from`` must comply; products
    that do not comply may not be made available from ``available_from``. {} when the note gives no such dates."""
    out: dict[str, str] = {}
    m = _PLACED.search(note)
    if m and iso_date(m.group(1)):
        out["placed_from"] = iso_date(m.group(1))
    m = _AVAILABLE.search(note)
    if m and iso_date(m.group(1)):
        out["available_from"] = iso_date(m.group(1))
    m = _UNTIL.search(note)
    if m and iso_date(m.group(1)) and "placed_from" not in out:
        out["placed_from"] = next_day(iso_date(m.group(1)))
    m = _UNTIL_AV.search(note)
    if m and iso_date(m.group(1)) and "available_from" not in out:
        out["available_from"] = next_day(iso_date(m.group(1)))
    return out


def iso_date(text: str) -> str:
    """'25.4.2013' or '4 April 2013' -> '2013-04-25' / '2013-04-04'; '' when absent."""
    m = re.search(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b", text)
    if m:
        return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    m = re.search(r"\b(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})\b", text)
    if m and m.group(2).lower() in _MONTHS:
        return f"{m.group(3)}-{_MONTHS[m.group(2).lower()]:02d}-{int(m.group(1)):02d}"
    return ""


def split_ids(text: str, pattern: str) -> list[str]:
    return re.findall(pattern, text)


RANGE = re.compile(r"(?:^|(?<=\s))(?:da\s+|from\s+)?\(?([a-z])\)\s+(?:to|a|-|–)\s+\(?([a-z])\)", re.I)


def expand_range(m: re.Match[str]) -> str:
    first, last = m[1].lower(), m[2].lower()
    if not first < last <= "z":
        return m[0]
    return " ".join(f"({chr(c)})" for c in range(ord(first), ord(last) + 1))


_FOR = re.compile(r"^(?:For|Per)\s+((?:\(?[a-z]\)\s*)+):?\s*(.*)$", re.S)


_LABEL = r"\(?[a-z]\)(?:\((?:i{1,3}|iv)\)|(?:i{1,3}|iv)(?![a-z]))?"
_RUN = re.compile(rf"(?:^|(?<=\s))({_LABEL}(?:\s*(?:,|and|or|e|o)?\s*{_LABEL})*):?(?=\s|$)")
_ONE = re.compile(r"\(?([a-z])\)(?:\((i{1,3}|iv)\)|(i{1,3}|iv)(?![a-z]))?")


def label_runs(p: str) -> list[tuple[int, int, list[tuple[str, str]]]]:
    """Runs of condition labels in a paragraph: (start, end, [(letter, sub-item)]). At the start of the paragraph any
    run counts; inside it only a run after ':' or '.' or of two labels or more, followed by a capital ('… immediatamente.
    a), c), d) Portare guanti adeguati' in the Italian III/2a), so '(a)' quoted inside a sentence is left alone."""
    out = []
    for m in _RUN.finditer(p):
        labels = [(x[1], x[2] or x[3]) for x in _ONE.finditer(m[1])]
        if m.start():
            before = p[: m.start()].rstrip()
            after = p[m.end() :].lstrip()
            if not after[:1].isupper() or not (len(labels) > 1 or before.endswith((":", "."))):
                continue
        out.append((m.start(), m.end(), labels))
    return out


def labelled(paras: list[str]) -> dict[str, str]:
    """Paragraphs of a cell -> {letter: text}; '*' holds what applies to every letter.

    Both '(a) text' (English) and 'a) text b) text' inside one paragraph (Italian) are read; a run of labels with no
    text between them ('(a) (b) (c)') applies to the text that follows, also in the next paragraphs. A sub-item of a
    letter ('(a)(i)', 'a)ii') marks its lines '[i] …' so that the checker can tell general from professional use.
    """
    out: dict[str, list[str]] = {}
    current: list[tuple[str, str]] = [("*", "")]

    def add(group: list[tuple[str, str]], text: str) -> None:
        for letter, sub in group:
            out.setdefault(letter, []).append(f"[{sub}] {text}" if sub else text)

    # '(i) 8 % (ii) 11 %' (Italian 'i) 8 % ii) 11 %') are sub-items of a condition, not conditions
    roman = any(re.search(r"(?:^|[\s(])ii\)", p) for p in paras)
    norm = []
    for p in paras:
        if roman:
            p = re.sub(r"(?:^|(?<=\s))\(?(i{1,3}|iv)\)", r"[\1]", p)
        # '(a) to (e):' / 'da a) a e):': every letter of the range (III/297)
        p = RANGE.sub(expand_range, p)
        norm.append(p)
    for p in norm:
        shared = _FOR.match(re.sub(r"(\(?[a-z]\))\s+(?:and|or|e|o)\s+(?=\(?[a-z]\))", r"\1 ", p))
        if shared:
            # 'For (a) (b): text' / 'Per a) e b): testo': text shared by the listed conditions (text may follow below)
            current = [(x, "") for x in re.findall(r"([a-z])\)", shared.group(1))]
            if shared.group(2).strip():
                add(current, shared.group(2).strip())
            continue
        runs = label_runs(p)
        pos = 0
        for start, end, labels in runs:
            text = p[pos:start].strip()
            if text:
                add(current, text)
            current, pos = labels, end
        text = p[pos:].strip()
        if text:
            add(current, text)
    return {k: "\n".join(v) for k, v in out.items()}


def conditions_from(pt: list[str], mx: list[str], other: list[str], warn: list[str]) -> list[Condition]:
    cells = [labelled(c) for c in (pt, mx, other, warn)]
    # letters from product type and maximum; an entry that letters its conditions only in 'Other' and the warnings
    # (III/8a: '(a) General use', '(b) Professional use') takes them from there
    letters = sorted({k for c in cells[:2] for k in c if k != "*"}) or sorted({k for c in cells for k in c if k != "*"})
    if not letters:
        pt0, mx0, other0, warn0 = (c.get("*", "") for c in cells)
        return [Condition("", pt0, mx0, other0, warn0)]

    def pick(c: dict[str, str], letter: str) -> str:
        both = [c.get("*", ""), c.get(letter, "")]
        return "\n".join(x for x in both if x)

    out = [
        Condition(letter, pick(cells[0], letter), pick(cells[1], letter), pick(cells[2], letter), pick(cells[3], letter))
        for letter in letters
    ]
    # a letter named only in 'Other' or the warnings of this row ('For (a) and (b): …' next to '(a)') is a part of
    # a condition another row defines: kept as '+b' with its own text only, joined by merge_letters (or dropped)
    extra = sorted({k for c in cells[2:] for k in c if k != "*"} - set(letters))
    out += [Condition("+" + letter, "", "", cells[2].get(letter, ""), cells[3].get(letter, "")) for letter in extra]
    return out


# ── grid of a table with row/colspans ───────────────────────────────────────────────────────────────────────────────


def nested_list(el: Element) -> bool:
    return any(cls(d) == "grid-container grid-list" for d in el.iter(f"{NS}div") if d is not el)


def grid_rows(table: Element) -> list[tuple[list[Element | None], list[bool], Element]]:
    """Rows of the table as cells per column; ``origin[i]`` is False where the cell is carried down by a rowspan."""
    carry: dict[int, tuple[Element, int]] = {}
    rows: list[tuple[list[Element | None], list[bool], Element]] = []
    width = 0
    for tr in table.iter(f"{NS}tr"):
        cells: list[Element | None] = []
        origin: list[bool] = []
        col = 0
        tds = [td for td in tr if tag(td) in ("td", "th")]
        own = sum(int(td.get("colspan", "1") or 1) for td in tds)
        if width and own >= width and len(tds) > 1:
            carry.clear()  # a row that fills every column cannot inherit cells from the rows above (converter over-counts)
        width = max(width, own)
        if len(tds) == 1 and int(tds[0].get("colspan", "1") or 1) >= 4:
            # a full-width row (the ▼M marker of an amending act): the converter counts it inside rowspans
            for c in list(carry):
                el, left = carry[c]
                if left <= 1:
                    del carry[c]
                else:
                    carry[c] = (el, left - 1)
            rows.append(([tds[0]], [True], tr))
            continue
        it = iter(tds)
        while True:
            if col in carry:
                el, left = carry[col]
                cells.append(el)
                origin.append(False)
                if left <= 1:
                    del carry[col]
                else:
                    carry[col] = (el, left - 1)
                col += 1
                continue
            td = next(it, None)
            if td is None:
                break
            span = int(td.get("colspan", "1") or 1)
            rs = int(td.get("rowspan", "1") or 1)
            for k in range(span):
                cells.append(td)
                origin.append(True)
                if rs > 1:
                    carry[col + k] = (td, rs - 1)
            col += span
        while col in carry:  # trailing carried cells
            el, left = carry[col]
            cells.append(el)
            origin.append(False)
            if left <= 1:
                del carry[col]
            else:
                carry[col] = (el, left - 1)
            col += 1
        rows.append((cells, origin, tr))
    return rows


_HEADERS = {
    "ref": ("reference number", "numero di riferimento", "numero d'ordine"),
    "chem": ("chemical name", "nome chimico", "denominazione chimica"),
    "inci": ("glossary", "glossario", "colour index number", "color index"),
    "cas": ("cas number", "numero cas"),
    "ec": ("ec number", "numero ce", "numero ec"),
    "colour": ("colour", "colorazione"),
    "pt": ("product type", "tipo di prodotto"),
    "max": ("maximum concentration", "concentrazione massima"),
    "other": ("other", "altre", "altro"),
    "warn": ("wording of conditions", "testo relativo alle modalit", "avvertenze"),
}


def header_map(texts: list[str]) -> dict[str, int]:
    """Column index of each known header; the first matching header wins, in the order above."""
    found: dict[str, int] = {}
    for i, t in enumerate(texts):
        low = t.lower()
        for key, needles in _HEADERS.items():
            if key in found:
                continue
            if key == "colour" and ("index" in low or "glossar" in low):
                continue
            if key == "other" and ("wording" in low or "testo relativo" in low):
                continue
            if any(n in low for n in needles):
                found[key] = i
                break
    return found


# ── the document ───────────────────────────────────────────────────────────────────────────────────────────────────


def parse(path: Path) -> Parsed:
    root = safe_parse(str(path)).getroot()
    title_el = root.find(f".//{NS}title")
    title = (title_el.text or "") if title_el is not None else ""
    out = Parsed(title=title.strip(), version_date=iso_date(title))
    out.amendments = amendments(root)
    body = root.find(f"{NS}body")
    if body is None:  # pragma: no cover - every Cellar XHTML has a body
        return out
    out.paragraphs = articles(body)
    out.footnotes = footnotes(root)
    annex_paragraphs, entries, skipped = annexes(body, out.footnotes)
    out.paragraphs += annex_paragraphs
    out.entries = entries
    out.skipped_rows = skipped
    return out


def amendments(root: Element) -> list[Amendment]:
    out: list[Amendment] = []
    seen: set[str] = set()
    for tr in root.iter(f"{NS}tr"):
        arrow = next((p for p in tr.iter(f"{NS}p") if cls(p) == "arrow"), None)
        if arrow is None:
            continue
        a = arrow.find(f"{NS}a")
        if a is None:
            continue
        marker = (a.text or "").replace("►", "").strip()
        if not re.fullmatch(r"[MCA]\d+", marker) or marker in seen:
            continue
        name = next((text_of(p) for p in tr.iter(f"{NS}p") if cls(p).startswith("title-fam-member")), "")
        cells = [text_of(td) for td in tr if tag(td) == "td"]
        seen.add(marker)
        out.append(Amendment(marker, (a.get("title") or "").split(":")[0].strip(), name, iso_date(cells[-1] if cells else "")))
    return out


def articles(body: Element) -> list[Paragraph]:
    out: list[Paragraph] = []
    for div in body.iter(f"{NS}div"):
        did = div.get("id", "")
        m = re.fullmatch(r"art_(\d+[a-z]?)", did)
        if not m:
            continue
        num = m.group(1)
        heading = next((text_of(p) for p in div.iter(f"{NS}p") if cls(p) == "stitle-article-norm"), "")
        numbered = [c for c in div if tag(c) == "div" and cls(c) == "norm"]
        if numbered:
            for c in numbered:
                n = next((text_of(s) for s in c if tag(s) == "span" and "no-parag" in cls(s)), "")
                n = re.sub(r"[►▼◄][A-Z]\d+\s*", "", n).strip(" .")
                body_text = text_of(c)
                pid = f"art{num}.{n or len(out)}"
                out.append(Paragraph(pid, f"Art. {num}({n})" if n else f"Art. {num}", f"{heading}. {body_text}".strip()))
        else:
            texts = [
                text_of(p) for p in div.iter(f"{NS}p") if cls(p) not in ("title-article-norm", "stitle-article-norm", "modref")
            ]
            text = " ".join(t for t in texts if t)
            if text:
                out.append(Paragraph(f"art{num}", f"Art. {num}", f"{heading}. {text}".strip()))
    return out


def annexes(body: Element, notes: dict[str, str] | None = None) -> tuple[list[Paragraph], list[Entry], int]:
    """Walk the body in order: annex titles switch the current annex; tables in II–VI give entries."""
    paragraphs: list[Paragraph] = []
    entries: list[Entry] = []
    skipped = 0
    current = ""
    preamble = False
    part = ""
    section: Paragraph | None = None
    marker, note = "B", ""
    inside: set[Element] = set()  # list items nested in a numbered item of the Preamble: part of that item's text

    def close_section() -> None:
        nonlocal section
        if section is not None and section.text:
            paragraphs.append(section)
        section = None

    for el in body.iter():
        t = tag(el)
        c = cls(el)
        if t == "p" and c == "title-annex-1":
            close_section()
            txt = text_of(el)
            m = _ROMAN.match(txt)
            preamble = txt.lower().startswith(("preamble to annexes", "preambolo agli allegati", "preambolo degli allegati"))
            current = (m.group(1) or m.group(2)) if m else ("PRE" if preamble else "")
            part = ""
            marker, note = "B", ""
            continue
        if current in ("I", "PRE"):
            if t == "p" and c == "title-gr-seq-level-1":
                part = "B" if "PART B" in text_of(el).upper() or "PARTE B" in text_of(el).upper() else "A"
            elif t == "p" and c == "title-gr-seq-level-2" and current == "I":
                close_section()
                head = text_of(el)
                n = head.split(".", 1)[0].strip()
                section = Paragraph(f"annexI.{part or 'A'}.{n}", f"Annex I, Part {part or 'A'}, {n}", head)
            elif t == "p" and c in ("norm", "tbl-norm") and section is not None:
                section.text += " " + text_of(el)
            elif t == "div" and c == "grid-container grid-list" and current == "PRE" and el not in inside:
                n = text_of(el[0]).strip("() .") if len(el) else ""
                if not re.fullmatch(r"[a-z]|\d{1,2}", n):
                    continue  # a dash item outside a numbered one: not a paragraph of its own
                subs = [d for d in el.iter(f"{NS}div") if d is not el and cls(d) == "grid-container grid-list"]
                if any(re.fullmatch(r"\(?[a-z]\)?", text_of(d[0]).strip(" .")) for d in subs if len(d)):
                    continue  # '(1) For the purposes of …': its lettered items (a)…(k) are the paragraphs
                inside.update(subs)  # '— of the oral cavity, …' belongs to the definition (i) it completes
                body_text = text_of(el)
                if body_text:
                    paragraphs.append(Paragraph(f"pre.{n}", f"Preamble to Annexes II–VI, ({n})", body_text))
            continue
        if current not in ANNEXES or t != "table":
            continue
        got, n_skipped, marker, note = table_entries(el, current, marker, note, notes)
        entries += got
        skipped += n_skipped
    close_section()
    return paragraphs, entries, skipped


def table_entries(
    table: Element, annex: str, marker: str, note: str, notes: dict[str, str] | None = None
) -> tuple[list[Entry], int, str, str]:
    rows = grid_rows(table)
    cols: dict[str, int] = {}
    out: list[Entry] = []
    skipped = 0
    cur: Entry | None = None
    sub: list[Row] = []
    notes = notes or {}

    def flush() -> None:
        nonlocal cur, sub
        if cur is not None:
            cur.conditions = build_conditions(sub, cur.members)
            attach_notes(cur, notes)
            out.append(cur)
        cur, sub = None, []

    for cells, origin, tr in rows:
        ps = [p for p in tr.iter(f"{NS}p") if cls(p) == "modref"]
        if ps and len([td for td in tr if tag(td) == "td"]) == 1:
            a = ps[0].find(f"{NS}a")
            if a is not None and (a.text or "").strip():
                marker = (a.text or "").replace("▼", "").strip()
                tt = a.get("title") or ""
                note = tt.split(":", 1)[1].strip() if ":" in tt else ""
            continue
        texts = [text_of(c) if c is not None else "" for c in cells]
        if not cols:
            hm = header_map(texts)
            if "ref" in hm and len(hm) >= 3:
                cols = hm
            continue
        if any(h in " ".join(texts).lower() for h in ("reference number", "numero di riferimento", "numero d'ordine")):
            continue  # a repeated header
        if len(cells) <= max(cols.values()):
            skipped += 1
            continue

        def cell(key: str, cols: dict[str, int] = cols, cells: list[Element | None] = cells) -> list[str]:
            i = cols.get(key)
            if i is None:
                return []
            el = cells[i]
            return paragraphs_of(el, calls=True) if el is not None else []

        def own(key: str, cols: dict[str, int] = cols, origin: list[bool] = origin) -> bool:
            i = cols.get(key)
            return i is not None and origin[i]

        joined = "; ".join
        ref_text = latin_suffix(texts[cols["ref"]].strip())
        new = origin[cols["ref"]] and re.fullmatch(r"\d{1,4}[a-z]?", ref_text) is not None
        ident: dict[str, Any] = {
            "chemical_name": joined(cell("chem")),
            "inci": joined(cell("inci")),
            "cas": split_ids(joined(cell("cas")), r"\b\d{2,7}-\d{2}-\d\b"),
            "ec": split_ids(joined(cell("ec")), r"\b\d{3}-\d{3}-\d\b"),
        }
        if new:
            flush()
            own_marker = inline_marker(cells[cols["ref"]])
            if own_marker:
                marker, note = own_marker, ""
            cur = Entry(
                annex=annex,
                ref=ref_text,
                chemical_name=ident["chemical_name"],
                inci=ident["inci"],
                cas=list(ident["cas"]),
                ec=list(ident["ec"]),
                conditions=[],
                marker=marker,
                note=note,
                colour=joined(cell("colour")),
                members=[ident],
            )
        elif cur is None:
            skipped += 1
            continue
        elif any(own(k) for k in ("inci", "cas")) and (ident["inci"] or ident["cas"]):
            # a substance of the entry on a row of its own (III/376 retinyl acetate, V/3 the salts): its own names and
            # identifiers, joined to the entry's
            cur.members.append(ident)
            for k in ("chemical_name", "inci"):
                if ident[k] and ident[k] not in getattr(cur, k):
                    setattr(cur, k, f"{getattr(cur, k)}; {ident[k]}" if getattr(cur, k) else ident[k])
            cur.cas += [c for c in ident["cas"] if c not in cur.cas]
            cur.ec += [c for c in ident["ec"] if c not in cur.ec]
        if annex != "II":
            sub.append(
                Row(
                    cell("pt"), cell("max"), cell("other"), cell("warn"),
                    own_conditions=any(own(k) for k in ("pt", "max", "other", "warn")),
                    continues=not new and not own("pt") and not own("max"),
                    member=len(cur.members) - 1,
                )
            )  # fmt: skip
    flush()
    return out, skipped, marker, note


@dataclass
class Row:
    pt: list[str]
    mx: list[str]
    other: list[str]
    warn: list[str]
    own_conditions: bool  # at least one condition cell starts on this row (not carried down by a rowspan)
    continues: bool  # product type and maximum carried from the row above: more 'Other'/warning text for it
    member: int  # the substance row of the entry this row belongs to


def build_conditions(rows: list[Row], members: list[dict[str, Any]]) -> list[Condition]:
    """Conditions of an entry from its rows. A row whose product type and maximum are carried down from the row above
    adds its 'Other' and warning lines to that condition (V/3: three restrictions of the acid on three rows); a row of
    another substance with conditions of its own (V/3: the salts) gives conditions scoped to that substance."""
    conds: list[Condition] = []
    member_of: list[int] = []
    for i, r in enumerate(rows):
        if i and not r.own_conditions:
            continue  # every cell carried down: nothing new (III/376: the rows of retinyl acetate and palmitate)
        got = conditions_from(r.pt, r.mx, r.other, r.warn)
        same_member = bool(member_of) and member_of[-1] == r.member
        if r.continues and same_member and conds and len(got) == 1 and not got[0].label and not conds[-1].label:
            for f in ("other", "warning"):
                have, extra = getattr(conds[-1], f), getattr(got[0], f)
                for line in extra.split("\n"):
                    if line and line not in have.split("\n"):
                        have = f"{have}\n{line}" if have else line
                setattr(conds[-1], f, have)
            continue
        conds += got
        member_of += [r.member] * len(got)
    names_of = {
        m: [x.strip() for x in re.split(r"[;,]\s*", str(members[m].get("inci") or "")) if x.strip()]
        or [str(members[m].get("chemical_name") or "")[:120]]
        for m in set(member_of)
    }

    def plain(x: str) -> str:
        return " ".join(fold(CALL.sub(" ", x)).split())

    def names_another(c: Condition, m: int) -> bool:
        text = plain(" ".join((c.product_type, c.max_text, c.other)))
        return any(plain(n) and plain(n) in text for k, ns in names_of.items() if k != m for n in ns)

    # conditions written for several substances together ('2,5 % for the individual concentrations or the sum of the
    # individual concentrations of cetrimonium chloride and steartrimonium chloride', III/286) are not scoped to the
    # substance whose row they happen to start on
    if len(set(member_of)) > 1 and not any(names_another(c, m) for c, m in zip(conds, member_of, strict=True)):
        for c, m in zip(conds, member_of, strict=True):
            c.substances = names_of[m]
            c.substance_cas = list(members[m].get("cas") or [])
    return merge_letters(dedupe(conds))


def attach_notes(e: Entry, notes: dict[str, str]) -> None:
    """Footnote calls (``⟦E0029⟧``) out of the text, into notes: on the entry (identification cells) or on the line of
    the condition they are called from; the transitional dates of the footnotes become ``applies``."""
    for k in ("chemical_name", "inci"):
        text, ids = strip_calls(getattr(e, k))
        setattr(e, k, text)
        e.notes += [{"col": k, "id": i, "text": notes.get(i, "")} for i in ids]
    for m in e.members:
        for k in ("chemical_name", "inci"):
            m[k] = strip_calls(str(m.get(k) or ""))[0]
    for c in e.conditions:
        for f in ("product_type", "max_text", "other", "warning"):
            lines = []
            for line in getattr(c, f).split("\n"):
                text, ids = strip_calls(line)
                lines.append(text)
                c.notes += [{"col": f, "line": text, "id": i, "text": notes.get(i, "")} for i in ids]
            setattr(c, f, "\n".join(lines))
        c.substances = [strip_calls(x)[0] for x in c.substances]
    dates: dict[str, str] = {}
    for n in e.notes + [n for c in e.conditions for n in c.notes]:
        for k, v in transition(n["text"]).items():
            dates[k] = max(dates.get(k, ""), v)  # several notes: the latest date (the rule fully in force)
    if dates:
        e.applies = {
            **dates,
            "note": next(n["id"] for n in e.notes + [n for c in e.conditions for n in c.notes] if transition(n["text"])),
        }


def merge_letters(conds: list[Condition]) -> list[Condition]:
    """One condition per letter: an entry's rows each carry part of a lettered condition ('(a) General use' in one row,
    'For (a) and (b): … 2 %' in the next), so the parts of the same letter are joined in reading order."""
    out: list[Condition] = []
    by: dict[str, Condition] = {}
    pending: dict[str, list[Condition]] = {}  # '+b' parts seen before the row that defines (b)

    def join(first: Condition, c: Condition) -> None:
        for f in ("product_type", "max_text", "other", "warning"):
            have, new = getattr(first, f), getattr(c, f)
            if new and new not in have:
                setattr(first, f, f"{have}\n{new}" if have else new)

    for c in conds:
        if c.label.startswith("+"):
            letter = c.label[1:]
            if letter in by:
                join(by[letter], c)
            else:
                pending.setdefault(letter, []).append(c)
            continue
        first = by.get(c.label) if c.label else None
        if first is None:
            if c.label:
                by[c.label] = c
                for part in pending.pop(c.label, []):
                    join(c, part)
            out.append(c)
            continue
        join(first, c)
    return out  # parts of a letter no row defines are dropped


_LATIN = {"bis": "a", "ter": "b", "quater": "c", "quinquies": "d", "sexies": "e", "septies": "f", "octies": "g"}


def latin_suffix(ref: str) -> str:
    """The Italian text numbers inserted entries '8 bis', '8 ter' or '8 a' where the English has '8a', '8b'."""
    m = re.fullmatch(r"(\d{1,4})\s*(bis|ter|quater|quinquies|sexies|septies|octies)", ref, re.I)
    if m:
        return f"{m.group(1)}{_LATIN[m.group(2).lower()]}"
    m = re.fullmatch(r"(\d{1,4})\s+([a-z])", ref)
    return f"{m.group(1)}{m.group(2)}" if m else ref


def dedupe(conds: list[Condition]) -> list[Condition]:
    seen: set[tuple[object, ...]] = set()
    out = []
    for c in conds:
        key = (c.label, c.product_type, c.max_text, c.other, c.warning, tuple(c.substances))
        if key in seen:
            continue
        seen.add(key)
        out.append(c)
    return out


def audit(entries: list[Entry]) -> dict[str, Any]:
    """Structural check over every parsed entry: each reference once per annex, lettered conditions in order (a merged
    row restarts at '(a)'), and every limit either read as a percentage or listed as not readable."""
    from pifdesk.units import limit_in_other, parse_limit

    seen: dict[tuple[str, str], int] = {}
    order_breaks, unparsable, in_other, deleted = [], [], [], []
    for e in entries:
        seen[(e.annex, e.ref)] = seen.get((e.annex, e.ref), 0) + 1
        letters = [c.label for c in e.conditions if c.label]
        if any(b < a for a, b in itertools.pairwise(letters)):
            order_breaks.append(f"{e.annex}/{e.ref}")
        if "deleted" in f"{e.chemical_name} {e.inci}".lower():
            deleted.append(f"{e.annex}/{e.ref}")
        for c in e.conditions:
            if c.max_text.strip() and parse_limit(c.max_text) is None:
                unparsable.append(f"{e.annex}/{e.ref}{('(' + c.label + ')') if c.label else ''}: {c.max_text[:60]}")
            if not c.max_text.strip() and limit_in_other(c.other)[0] is not None:
                in_other.append(f"{e.annex}/{e.ref}{('(' + c.label + ')') if c.label else ''}")
    counts: dict[str, int] = {}
    for annex, _ref in seen:
        counts[annex] = counts.get(annex, 0) + 1
    return {
        "entries_by_annex": dict(sorted(counts.items())),
        "duplicate_refs": sorted(f"{a}/{r}" for (a, r), n in seen.items() if n > 1),
        "condition_order_breaks": order_breaks,
        "limits_not_readable": unparsable,
        "limits_in_other_column": in_other,
        "deleted_or_moved": deleted,
    }
