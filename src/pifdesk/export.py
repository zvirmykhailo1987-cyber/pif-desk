# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""Export of the draft dossier as HTML and as DOCX, both marked "BOZZA — non è una valutazione della sicurezza".

The DOCX is written with the standard library (a minimal WordprocessingML package: content types, relationships, one
document part with a header), so no compiled XML library is needed. Timestamps inside the zip are fixed: the same draft
gives the same bytes.
"""

from __future__ import annotations

import io
import zipfile
from html import escape
from typing import Any
from xml.sax.saxutils import escape as xesc  # nosec B406 - only the escaping helper; nothing is parsed here

STAMP = (
    "BOZZA — non è una valutazione della sicurezza. Il valutatore della sicurezza decide e firma (Reg. (CE) 1223/2009, art. 10)."
)
ZIP_TIME = (2026, 1, 1, 0, 0, 0)


def blocks(run: dict[str, Any]) -> list[tuple[str, str]]:
    """The draft as (style, text) blocks: what both formats print, in order."""
    st = run["state"]
    prod = st["product"]
    out: list[tuple[str, str]] = [
        ("stamp", STAMP),
        ("title", f"Fascicolo informativo sul prodotto — {prod['name']}"),
        ("p", f"Data di riferimento della normativa: {st.get('date', '')} · versione: {st.get('report', {}).get('law', '')}"),
        ("p", f"Esito dei controlli del codice: {st.get('report', {}).get('status', '').replace('_', ' ')}"),
        ("h1", "Elenco di controllo del PIF (art. 11, par. 2)"),
    ]
    for c in st.get("checklist", []):
        out.append(("li", f"{c['item']}) {c['label']}: {c['status']}"))
    out.append(("h1", "Relazione sulla sicurezza — Parte A (bozza)"))
    reviews = st.get("reviews", {})
    for s in st.get("sections", []):
        rv = reviews.get(s["id"], {})
        verdict = {"accepted": "accettata", "edited": "modificata dal valutatore", "rejected": "respinta"}.get(
            rv.get("status", ""), "da rivedere"
        )
        out.append(("h2", f"{s['id']}. {s['title']} — {verdict}"))
        if rv.get("status") == "rejected":
            out.append(("note", f"Sezione respinta dal valutatore: {rv.get('note', '')}"))
            continue
        if rv.get("status") == "edited":
            for para in str(rv.get("text", "")).split("\n"):
                if para.strip():
                    out.append(("p", para.strip()))
            continue
        for x in s["sentences"]:
            if not x["kept"]:
                continue
            refs = "; ".join(f"{c['source']}: «{c['quote']}»" for c in x["citations"])
            out.append(("p", x["text"]))
            if refs:
                out.append(("cite", refs))
    out.append(("stamp", STAMP))
    return out


def to_html(run: dict[str, Any]) -> str:
    css = (
        "body{font:15px/1.55 system-ui,sans-serif;color:#1d1d24;background:#fff;max-width:820px;margin:32px auto;padding:0 16px}"
        ".stamp{border:2px solid #b3261e;color:#b3261e;padding:8px 12px;font-weight:600}"
        ".cite{font-size:12.5px;color:#555;border-left:3px solid #999;padding-left:8px;margin:-4px 0 10px}"
        ".note{color:#b3261e}h1{font-size:22px}h2{font-size:17px;margin-top:22px}"
    )
    parts = [
        f"<!doctype html><html lang='it'><head><meta charset='utf-8'><title>Bozza PIF</title><style>{css}</style></head><body>"
    ]
    for style, text in blocks(run):
        t = escape(text)
        parts.append(
            {
                "stamp": f"<p class='stamp'>{t}</p>",
                "title": f"<h1>{t}</h1>",
                "h1": f"<h1>{t}</h1>",
                "h2": f"<h2>{t}</h2>",
                "li": f"<p>• {t}</p>",
                "cite": f"<p class='cite'>{t}</p>",
                "note": f"<p class='note'>{t}</p>",
            }.get(style, f"<p>{t}</p>")
        )
    parts.append("</body></html>")
    return "\n".join(parts)


def _para(text: str, bold: bool = False, size: int = 22, color: str = "") -> str:
    props = ("<w:b/>" if bold else "") + (f'<w:color w:val="{color}"/>' if color else "") + f'<w:sz w:val="{size}"/>'
    return f'<w:p><w:r><w:rPr>{props}</w:rPr><w:t xml:space="preserve">{xesc(text)}</w:t></w:r></w:p>'


def to_docx(run: dict[str, Any]) -> bytes:
    body = []
    for style, text in blocks(run):
        body.append(
            {
                "stamp": _para(text, bold=True, color="B3261E"),
                "title": _para(text, bold=True, size=32),
                "h1": _para(text, bold=True, size=28),
                "h2": _para(text, bold=True, size=24),
                "cite": _para(text, size=18, color="555555"),
                "note": _para(text, color="B3261E"),
                "li": _para("• " + text),
            }.get(style, _para(text))
        )
    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    document = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document {ns}><w:body>{"".join(body)}'
        '<w:sectPr><w:headerReference w:type="default" r:id="rIdHeader"/></w:sectPr></w:body></w:document>'
    )
    header = f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:hdr {ns}>{_para(STAMP, bold=True, size=18, color="B3261E")}</w:hdr>'
    files = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            '<Override PartName="/word/header1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/>'
            "</Types>"
        ),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            "</Relationships>"
        ),
        "word/_rels/document.xml.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rIdHeader" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="header1.xml"/>'
            "</Relationships>"
        ),
        "word/document.xml": document,
        "word/header1.xml": header,
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, content in files.items():
            info = zipfile.ZipInfo(name, ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, content.encode("utf-8"))
    return buf.getvalue()
