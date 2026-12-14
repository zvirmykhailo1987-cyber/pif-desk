# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""Turn the fetched documents (``data/raw/``) into the small slice kept in the repository (``data/eu/``).

    python -m pifdesk.sources.slice

Kept: Annexes III, IV, V and VI in full; from Annex II the entries named in ``data/eu/slice-config.json`` plus every
Annex II entry that differs between the loaded versions; the articles and annex texts listed there, in English and
Italian; the Italian wording of each condition (product type, other conditions, label warning) aligned by annex,
reference number and letter; the full titles of the amending acts (one SPARQL query to Cellar); the SCCS opinions as
numbered paragraphs.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Any

import httpx

from pifdesk.paths import EU, RAW
from pifdesk.sources import eurlex, sccs
from pifdesk.sources.fetch import SPARQL, USER_AGENT

ACTS_QUERY = """PREFIX cdm: <http://publications.europa.eu/ontology/cdm#>
SELECT ?celex ?title WHERE {{
  VALUES ?celex {{ {values} }}
  ?w cdm:resource_legal_id_celex ?celex .
  ?e cdm:expression_belongs_to_work ?w ;
     cdm:expression_uses_language <http://publications.europa.eu/resource/authority/language/ENG> ;
     cdm:expression_title ?title .
}}"""
CMR_WORDS = ("carcinogenic, mutagenic or toxic for reproduction", "classified as CMR")


def act_titles(celexes: list[str], client: httpx.Client) -> dict[str, str]:
    values = " ".join(f'"{c}"^^<http://www.w3.org/2001/XMLSchema#string>' for c in celexes if c.isalnum())
    r = client.get(
        SPARQL, params={"query": ACTS_QUERY.format(values=values)}, headers={"Accept": "application/sparql-results+json"}
    )
    r.raise_for_status()
    return {b["celex"]["value"]: b["title"]["value"] for b in r.json()["results"]["bindings"]}


def entry_key(e: eurlex.Entry) -> tuple[str, str]:
    return e.annex, e.ref


SCOPED = ("product_type", "other", "warning")


def partition(values: list[str]) -> list[int]:
    """Which conditions share the same text: [0, 0, 1] = the first two the same, the third its own."""
    seen: dict[str, int] = {}
    return [seen.setdefault(v, len(seen)) for v in values]


def scope_mismatch(e: eurlex.Entry, it: eurlex.Entry) -> list[str]:
    """Columns where the two languages give the same text to different groups of conditions: a qualifier on one row in
    English but copied to every row in Italian (or the reverse) means one language was read wrongly; that column's
    Italian wording is then not used."""
    out = []
    for f in SCOPED:
        en_p = partition([getattr(c, f).strip() for c in e.conditions])
        it_p = partition([getattr(c, f).strip() for c in it.conditions])
        if en_p != it_p:
            out.append(f)
    return out


def letters(e: eurlex.Entry) -> list[str]:
    """Condition letters; a single condition is the same whether it is lettered '(a)' or not (Italian III/93)."""
    return [""] if len(e.conditions) == 1 else [c.label for c in e.conditions]


def merge_italian(en: list[eurlex.Entry], it: list[eurlex.Entry]) -> list[dict[str, Any]]:
    """English entries with the Italian wording of each condition, aligned by (annex, ref) and then by position (the
    conditions are in the same order in both texts; letters are checked to match)."""
    by_key: dict[tuple[str, str], eurlex.Entry] = {}
    for x in it:
        by_key.setdefault(entry_key(x), x)  # a reference the Italian text repeats (III/71): the first one
    out = []
    for e in en:
        d = asdict(e)
        other = by_key.get(entry_key(e))
        if other is not None and (sorted(other.cas) != sorted(e.cas) or letters(other) != letters(e)):
            other = None  # numbering or structure differs between the languages: the Italian text is not used
        d["it_aligned"] = other is not None
        mismatch = scope_mismatch(e, other) if other is not None else []
        d["it_scope_mismatch"] = mismatch
        for c, ic in zip(d["conditions"], other.conditions if other else [None] * len(e.conditions), strict=True):
            c["product_type_it"] = ic.product_type if ic and "product_type" not in mismatch else ""
            c["other_it"] = ic.other if ic and "other" not in mismatch else ""
            c["warning_it"] = ic.warning if ic and "warning" not in mismatch else ""
            c["notes_it"] = ic.notes if ic else []
        d["chemical_name_it"] = other.chemical_name if other else ""
        out.append(d)
    return out


def keep_paragraph(pid: str, articles: set[str]) -> bool:
    head = pid.split(".", 1)[0]
    return head in articles or pid.startswith(("annexI.", "pre."))


def build(raw: Path = RAW, out: Path = EU, client: httpx.Client | None = None) -> dict[str, Any]:
    config = json.loads((out / "slice-config.json").read_text(encoding="utf-8"))
    versions = config["versions"]
    parsed = {v: eurlex.parse(raw / f"{v}.xhtml") for v in versions}
    keys_by_version = {v: {entry_key(e): json.dumps(asdict(e), sort_keys=True) for e in p.entries} for v, p in parsed.items()}
    differing: set[tuple[str, str]] = set()
    all_keys = set().union(*keys_by_version.values())
    for k in all_keys:
        if len({kv.get(k) for kv in keys_by_version.values()}) > 1:
            differing.add(k)
    annex_ii = set(config["annex_II_refs"])
    cas_wanted = set(config.get("annex_II_cas", []))

    def wanted(e: eurlex.Entry) -> bool:
        if e.annex in config["annexes_full"]:
            return True
        return e.ref in annex_ii or entry_key(e) in differing or bool(cas_wanted & set(e.cas))

    italian = {v: eurlex.parse(raw / f"{v}.ita.xhtml") for v in versions if (raw / f"{v}.ita.xhtml").exists()}
    articles = set(config["articles"])
    markers = sorted({a.celex for p in parsed.values() for a in p.amendments if a.celex[:1] == "3" and a.celex.isalnum()})
    acts_path = out / "acts.json"
    titles: dict[str, str] = json.loads(acts_path.read_text(encoding="utf-8")) if acts_path.exists() else {}
    missing = [c for c in markers if c not in titles]
    if missing:
        own = client or httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=120)
        try:
            titles.update(act_titles(missing, own))
        finally:
            if client is None:
                own.close()
        acts_path.write_text(json.dumps(dict(sorted(titles.items())), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    summary: dict[str, Any] = {}
    for v, p in parsed.items():
        it = italian.get(v)
        entries = [e for e in p.entries if wanted(e)]
        doc = {
            "celex": v,
            "title": p.title,
            "version_date": p.version_date,
            "source": f"Cellar work, consolidated text {v} (see data/SOURCES.md)",
            "audit": eurlex.audit(p.entries),  # over the WHOLE parsed text, not only the slice
            "amendments": [
                {**asdict(a), "full_title": titles.get(a.celex, ""), "cmr": any(w in titles.get(a.celex, "") for w in CMR_WORDS)}
                for a in p.amendments
            ],
            "entries": merge_italian(entries, it.entries if it else []),
            "paragraphs": [asdict(x) for x in p.paragraphs if keep_paragraph(x.pid, articles)],
            "paragraphs_it": [asdict(x) for x in it.paragraphs if keep_paragraph(x.pid, articles)] if it else [],
        }
        doc["annex_II_selection"] = {
            "named_in_config": sorted((e.ref for e in entries if e.annex == "II" and e.ref in annex_ii), key=int),
            "by_cas_in_config": sorted(
                (e.ref for e in entries if e.annex == "II" and e.ref not in annex_ii and cas_wanted & set(e.cas)), key=int
            ),
            "changed_between_versions": sorted(
                (
                    e.ref for e in entries
                    if e.annex == "II" and e.ref not in annex_ii and not (cas_wanted & set(e.cas)) and entry_key(e) in differing
                ),
                key=int,
            ),
        }  # fmt: skip
        doc["audit"]["members_on_own_rows"] = [f"{e.annex}/{e.ref}" for e in p.entries if len(e.members) > 1]
        doc["audit"]["application_dates"] = {f"{e.annex}/{e.ref}": e.applies for e in p.entries if e.applies}
        doc["audit"]["cas_present"] = {
            a: f"{sum(1 for e in p.entries if e.annex == a and e.cas)} of {sum(1 for e in p.entries if e.annex == a)}"
            for a in eurlex.ANNEXES
        }
        if it:
            # whole text again: entries whose Italian version has another structure (the Italian wording is not used)
            whole = merge_italian([e for e in p.entries if e.annex != "II"], it.entries)
            doc["audit"]["italian_not_aligned"] = [f"{e['annex']}/{e['ref']}" for e in whole if not e["it_aligned"]]
            doc["audit"]["italian_scope_mismatch"] = {
                f"{e['annex']}/{e['ref']}": e["it_scope_mismatch"] for e in whole if e["it_scope_mismatch"]
            }
        path = out / f"regulation-{v}.json"
        path.write_text(json.dumps(doc, indent=0, ensure_ascii=False) + "\n", encoding="utf-8")
        summary[v] = {"entries": len(entries), "paragraphs": len(doc["paragraphs"]), "bytes": path.stat().st_size}
    opinions = []
    for ref, meta in config["sccs"].items():
        pdf = raw / (ref.replace("/", "_") + ".pdf")
        if not pdf.exists():
            summary[ref] = "not fetched"
            continue
        paras = sccs.paragraphs(pdf, ref)
        opinions.append({"ref": ref, **meta, "paragraphs": [x.as_json() for x in paras]})
        summary[ref] = len(paras)
    (out / "sccs.json").write_text(json.dumps(opinions, indent=0, ensure_ascii=False) + "\n", encoding="utf-8")
    return summary


def main() -> None:
    for k, v in build().items():
        print(k, v)


if __name__ == "__main__":
    main()
