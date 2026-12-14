# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""Evidence retrieval over the regulation, the annex entries and the SCCS paragraphs.

Two rankers, fused by adding their max-normalised scores (BM25 weight 1, n-grams 0.35):

* **BM25** on folded tokens (Italian and English stopwords, crude suffix trimming); exact legal terms and numbers matter;
* **hashed character n-grams** (3-5 characters of the folded text, hashed into 2^15 dimensions, L2-normalised, cosine).
  This is a deterministic stand-in for neural embeddings, chosen because no model can be downloaded here; it catches
  spelling variants and Italian/English cognates ("fenossietanolo" / "phenoxyethanol"), not meaning. It is named
  honestly in the README and compared with BM25 alone in the evals.

Then **graph expansion**: an annex entry in the results brings the paragraphs of the SCCS opinions on the same
ingredient that best match the query, and an SCCS paragraph brings the annex entries of its ingredient.
"""

from __future__ import annotations

import json
import math
import zlib
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from pifdesk.store import Store, view
from pifdesk.textnorm import fold, tokens

DIM = 1 << 15
NGRAM_WEIGHT = 0.35  # score fusion: max-normalised BM25 + 0.35 x max-normalised n-gram cosine
# Acronyms of the trade, expanded in queries (Italian and English forms of the same notion).
EXPAND = {
    "pif": "fascicolo informativo sul prodotto product information file",
    "cpsr": "relazione sulla sicurezza del prodotto cosmetico safety report",
    "inci": "elenco degli ingredienti list of ingredients",
    "cmr": "cancerogene mutagene tossiche per la riproduzione carcinogenic mutagenic toxic for reproduction",
    "noael": "noael no observed adverse effect level",
    "mos": "margin of safety margine di sicurezza",
}


# everyday wording -> the regulation's own words (the official Italian says 'da sciacquare' / 'da non sciacquare')
EXPAND_PHRASES = {
    "senza risciacquo": "prodotto da non sciacquare",
    "da non risciacquare": "prodotto da non sciacquare",
    "da risciacquare": "prodotto da sciacquare",
    "a risciacquo": "prodotto da sciacquare",
    "si intende per": "significa definizione",  # a definition question: the regulation defines with 'significa'
    "cosa significa": "significa definizione",
    "definizione di": "significa",
    "fascicolo informativo": "documentazione informativa sul prodotto",  # the everyday name of the PIF
    "fascicolo del prodotto": "documentazione informativa sul prodotto",
    "fascicolo": "documentazione informativa",
    "leave-on": "prodotto da non sciacquare",
    "rinse-off": "prodotto da sciacquare",
}


def expanded_words(query: str) -> set[str]:
    """The words of the query that the tables above translate into the regulation's own words."""
    f = fold(query)
    return {w for w in f.split() if w in EXPAND} | {w for k in EXPAND_PHRASES if k in f for w in k.split()}


def expand_query(query: str) -> str:
    f = fold(query)
    extra = [EXPAND[w] for w in set(f.split()) if w in EXPAND]
    extra += [v for k, v in EXPAND_PHRASES.items() if k in f]
    return " ".join([query, *extra])


@dataclass
class Doc:
    id: str  # "it:art11.2", "en:art11.2", "III/98", "SCCS/1601/18§41"
    kind: str  # "articolo", "allegato", "sccs"
    title: str
    text: str
    lang: str
    meta: dict[str, str] = field(default_factory=dict)


@dataclass
class Hit:
    doc: Doc
    score: float
    why: str  # "bm25+ngram", "bm25", "ngram", "grafo"


def ngram_vector(text: str) -> dict[int, float]:
    t = f" {fold(text)} "
    counts: Counter[int] = Counter()
    for n in (3, 4, 5):
        for i in range(len(t) - n + 1):
            g = t[i : i + n]
            counts[zlib.crc32(g.encode()) % DIM] += 1
    norm = math.sqrt(sum(v * v for v in counts.values())) or 1.0
    return {k: v / norm for k, v in counts.items()}


def cosine(a: dict[int, float], b: dict[int, float]) -> float:
    if len(a) > len(b):
        a, b = b, a
    return sum(v * b.get(k, 0.0) for k, v in a.items())


LABELS = {
    "it": (
        "Allegato {annex}, voce {ref}",
        "Sostanza",
        "Tipo di prodotto",
        "Concentrazione massima",
        "Altre condizioni",
        "Avvertenze",
    ),
    "en": ("Annex {annex}, entry {ref}", "Substance", "Product type", "Maximum concentration", "Other", "Warnings"),
}


# what each annex lists (Art. 14(1)): the list an entry sits in says whether the substance is banned or allowed
ANNEX_LIST = {
    "it": {"II": "sostanze vietate", "III": "sostanze soggette a restrizioni", "IV": "coloranti ammessi",
           "V": "conservanti ammessi", "VI": "filtri UV ammessi"},
    "en": {"II": "prohibited substances", "III": "restricted substances", "IV": "allowed colorants",
           "V": "allowed preservatives", "VI": "allowed UV filters"},
}  # fmt: skip
NOTE_LABEL = {"it": "Nota", "en": "Note"}
LIST_LABEL = {"it": "Elenco", "en": "List"}


def _notes(v: Any) -> list[str]:
    out: list[str] = []
    for x in v or []:
        out.extend(_notes(x) if isinstance(x, list) else [str((x or {}).get("text") or "")])
    return [t for t in out if t]


def entry_text(annex: str, ref: str, data: dict[str, Any], lang: str) -> str:
    """An annex entry as labelled lines, one fact per line (the cells' own words after each label), then the list it
    sits in and its footnotes (a footnote carries the dates a ban or a restriction applies from)."""
    head, subst, ptype, mx, other, warn = LABELS[lang]
    it = lang == "it" and bool(data.get("it_aligned"))
    name = str(data.get("inci") or data.get("chemical_name") or "")
    parts = [head.format(annex=annex, ref=ref), f"{subst}: {name}"]
    if annex in ANNEX_LIST[lang]:
        parts.append(f"{LIST_LABEL[lang]}: {ANNEX_LIST[lang][annex]}")
    if data.get("cas"):
        parts.append("CAS " + ", ".join(str(c) for c in data["cas"]))
    notes = _notes(data.get("notes")) if lang == "en" else []  # the footnotes are in English; the Italian ones per cell
    for c in data.get("conditions") or []:
        lab = f"({c['label']}) " if c.get("label") else ""
        for key, label in ((("product_type_it" if it else "product_type"), ptype), ("max_text", mx),
                           (("other_it" if it else "other"), other), (("warning_it" if it else "warning"), warn)):  # fmt: skip
            value = " ".join(str(c.get(key, "")).split())
            if value:
                parts.append(f"{lab}{label}: {value}")
        notes += _notes(c.get("notes_it")) if it else (_notes(c.get("notes")) if lang == "en" else [])
    for n in dict.fromkeys(" ".join(n.split()) for n in notes):
        parts.append(f"{NOTE_LABEL[lang]}: {n}")
    return "\n".join(parts)


class Index:
    def __init__(self, store: Store) -> None:
        self.store = store
        self.docs: list[Doc] = []
        latest = store.one("SELECT celex FROM law_version ORDER BY version_date DESC LIMIT 1")
        law = latest["celex"] if latest else ""
        for r in store.q("SELECT * FROM paragraph WHERE law = ? ORDER BY pid", (law,)):
            self.docs.append(Doc(f"{r['lang']}:{r['pid']}", "articolo", r["place"], r["text"], r["lang"], {"law": law}))
        names: dict[str, list[str]] = {}
        for r in store.q(
            "SELECT DISTINCT e.annex || '/' || e.ref AS k, d.value FROM ingredient_entry ie JOIN entry e ON e.id = ie.entry_id"
            " JOIN ident d ON d.ingredient_id = ie.ingredient_id WHERE d.kind IN ('inci', 'synonym')"
        ):
            names.setdefault(r["k"], []).append(r["value"])
        for r in store.q(
            "SELECT e.id AS eid, e.annex, e.ref, ev.*, NULL AS act_title, 0 AS cmr FROM entry e"
            " JOIN entry_version ev ON ev.entry_id = e.id WHERE ev.valid_to IS NULL ORDER BY e.annex, e.ref"
        ):
            v = view(r)
            extra = [str(v.data.get("chemical_name_it") or ""), *sorted(set(names.get(v.key, [])))]
            text = "\n".join([*extra, entry_text(v.annex, v.ref, v.data, "it"), entry_text(v.annex, v.ref, v.data, "en")])
            self.docs.append(
                Doc(v.key, "allegato", f"Allegato {v.annex}, voce {v.ref} — {v.name}", text, "it+en",
                    {"entry_id": str(v.entry_id), "valid_from": v.valid_from, "act": v.act_celex})
            )  # fmt: skip
        for r in store.q("SELECT s.*, o.substance FROM sccs s JOIN opinion o ON o.ref = s.opinion ORDER BY s.opinion, s.n"):
            self.docs.append(
                Doc(r["pid"], "sccs", f"{r['opinion']} §{r['n']} (p. {r['page']}) — {r['substance']}", r["text"], "en",
                    {"opinion": r["opinion"], "page": str(r["page"])})
            )  # fmt: skip
        self.by_id = {d.id: d for d in self.docs}
        self.toks = [tokens(f"{d.title} {d.text}") for d in self.docs]
        self.df: Counter[str] = Counter()
        for t in self.toks:
            self.df.update(set(t))
        self.avg = sum(len(t) for t in self.toks) / max(1, len(self.toks))
        self.tf = [Counter(t) for t in self.toks]
        self.vecs = [ngram_vector(f"{d.title} {d.text[:1500]}") for d in self.docs]
        self.entry_of_opinion: dict[str, list[str]] = {}
        self.opinion_of_entry: dict[str, list[str]] = {}
        for r in store.q(
            "SELECT DISTINCT io.opinion, e.annex || '/' || e.ref AS k FROM ingredient_opinion io"
            " JOIN ingredient_entry ie ON ie.ingredient_id = io.ingredient_id JOIN entry e ON e.id = ie.entry_id"
        ):
            self.entry_of_opinion.setdefault(r["opinion"], []).append(r["k"])
            self.opinion_of_entry.setdefault(r["k"], []).append(r["opinion"])

    def bm25(self, query: str, k1: float = 1.2, b: float = 0.75) -> list[tuple[int, float]]:
        q = tokens(query)
        n = len(self.docs)
        out = []
        for i, tf in enumerate(self.tf):
            s = 0.0
            dl = len(self.toks[i])
            for t in q:
                f = tf.get(t, 0)
                if not f:
                    continue
                idf = math.log(1 + (n - self.df[t] + 0.5) / (self.df[t] + 0.5))
                s += idf * f * (k1 + 1) / (f + k1 * (1 - b + b * dl / self.avg))
            if s > 0:
                out.append((i, s))
        return sorted(out, key=lambda x: -x[1])

    def ngram(self, query: str) -> list[tuple[int, float]]:
        qv = ngram_vector(query)
        scored = [(i, cosine(qv, v)) for i, v in enumerate(self.vecs)]
        return sorted([x for x in scored if x[1] > 0.05], key=lambda x: -x[1])

    def search(self, query: str, k: int = 8, mode: str = "hybrid", kinds: tuple[str, ...] = (), expand: bool = True) -> list[Hit]:
        query = expand_query(query[:500])
        ranked: dict[int, float] = {}
        why: dict[int, set[str]] = {}
        lists: list[tuple[str, float, list[tuple[int, float]]]] = []
        if mode in ("hybrid", "bm25"):
            lists.append(("bm25", 1.0, self.bm25(query)[:50]))
        if mode in ("hybrid", "ngram"):
            lists.append(("ngram", NGRAM_WEIGHT if mode == "hybrid" else 1.0, self.ngram(query)[:50]))
        for name, weight, lst in lists:
            top = lst[0][1] if lst else 1.0
            for i, s in lst:
                ranked[i] = ranked.get(i, 0.0) + weight * s / top
                why.setdefault(i, set()).add(name)
        order = sorted(ranked, key=lambda i: -ranked[i])
        hits = [
            Hit(self.docs[i], round(ranked[i], 5), "+".join(sorted(why[i])))
            for i in order
            if not kinds or self.docs[i].kind in kinds
        ][:k]
        if expand:
            hits += self.expand(query, hits)
        return hits

    def expand(self, query: str, hits: list[Hit]) -> list[Hit]:
        seen = {h.doc.id for h in hits}
        extra: list[Hit] = []
        for h in hits:
            if h.doc.kind == "allegato":
                for op in self.opinion_of_entry.get(h.doc.id, []):
                    cands = [(i, s) for i, s in self.bm25(query) if self.docs[i].meta.get("opinion") == op][:2]
                    for i, s in cands:
                        if self.docs[i].id not in seen:
                            seen.add(self.docs[i].id)
                            extra.append(Hit(self.docs[i], round(s / 1000, 5), "grafo"))
            elif h.doc.kind == "sccs":
                for key in self.entry_of_opinion.get(h.doc.meta.get("opinion", ""), []):
                    if key in self.by_id and key not in seen:
                        seen.add(key)
                        extra.append(Hit(self.by_id[key], 0.0, "grafo"))
        return extra[:6]

    def doc_json(self, d: Doc) -> dict[str, object]:
        return {"id": d.id, "kind": d.kind, "title": d.title, "text": d.text[:1200], "lang": d.lang, **d.meta}


def dumps_hits(hits: list[Hit]) -> str:
    return json.dumps([{"id": h.doc.id, "score": h.score, "why": h.why, "title": h.doc.title} for h in hits], ensure_ascii=False)
