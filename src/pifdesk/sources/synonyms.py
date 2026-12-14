# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""Synonyms of the loaded substances, by CAS number, from PubChem (``data/eu/synonyms.json``).

An Annex II entry often gives only a chemical name and a CAS number ('2-(4-tert-butylbenzyl) propionaldehyde',
80-54-6), while a formula uses the INCI name ('Butylphenyl Methylpropional'). PubChem lists the names a compound is
known by, the INCI name among them, but does not say which one is the INCI name. So a match on one of these names is
never automatic: the resolver offers the ingredient to a person (see ``resolve.py``).

    python -m pifdesk.sources.synonyms   # fetch what is missing (PUG REST, about 5 requests a second)

Each CAS number of the loaded slice is looked up once as a compound name
(``/rest/pug/compound/name/<CAS>/synonyms/JSON``); the first compound PubChem returns is kept with its CID. Registry
numbers and codes are dropped (CAS, EC, UNII, DTXSID, NSC …), and at most ``KEEP`` names are kept per compound, in
PubChem's own order (most used first): further down the list are trade names and spellings of mixtures.
"""

from __future__ import annotations

import json
import re
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from pifdesk.paths import EU
from pifdesk.store import GENERIC
from pifdesk.textnorm import fold

USER_AGENT = "pif-desk-build/0.1 (open-data research; reads public data once)"
PUG = "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/{}/synonyms/JSON"
KEEP = 30  # names kept per compound, in PubChem's order: the rest are trade names, codes and mixture spellings
_CODE = re.compile(
    r"^(?:\d{2,7}-\d{2}-\d$|\d{3}-\d{3}-\d$|inchi|"
    r"(?:unii|dtxsid|dtxcid|nsc|schembl|chembl|mfcd|akos|zinc|chebi|hsdb|ccris|einecs|brn|ai3|refchem|fema|wln|ncgc|"
    r"bdbm|cas|ec|epa|caswell|nci|tox21|smr|mls|bspbio|kbio|spectrum|prestwick|hy|cs|sr|ks|ds|bp|ft|bbl|stk|lp|sy|db|"
    r"q|d|c|s|t|a)[\s:_#=.-]*\d)",
    re.I,
)


# Depositors also list the products that contain a compound ('Kojic Acid 0.6%', 'Brightening Kojic Acid Cream') and
# names mangled by encoding ('f inverted question mark-Arbutin'): those name a product or nothing, not the substance.
_PRODUCT = re.compile(
    r"%|[|]|soap|\b(?:cream|creme|serum|lotion|gel|mask|shampoo|toner|spot|brightening|whitening|intimate|pads?|"
    r"pasds|cleansing|deodorant|underarms?|analytical|standard|inverted|question mark|pubchem\d*|bidd|orb\d+)\b",
    re.I,
)


def keep(name: str) -> bool:
    """A name someone could write in a formula, not a registry number, a database code or a product."""
    n = name.strip()
    if not 4 <= len(n) <= 80 or _CODE.match(n) or _PRODUCT.search(n):
        return False
    if re.fullmatch(r"[A-Z0-9-]{5,}", n) and re.search(r"\d", n):
        return False  # 'T7540GJV69'
    if re.search(r"[\[{]?\d+[\]}]?$", n) and re.search(r"(?i)\b(?:ec|cas|no\.?|number)\b", n):
        return False
    words = set(re.findall(r"[a-z]+", fold(n)))
    return bool(words) and not words <= GENERIC


def cas_numbers(eu: Path = EU) -> list[str]:
    out: set[str] = set()
    for p in sorted(eu.glob("regulation-*.json")):
        for e in json.loads(p.read_text(encoding="utf-8"))["entries"]:
            for m in [e, *(e.get("members") or [])]:
                out |= set(m.get("cas") or [])
    return sorted(out)


def fetch(cas: str, client: httpx.Client) -> dict[str, Any] | None:
    r = client.get(PUG.format(cas))
    if r.status_code == 404:
        return None
    r.raise_for_status()
    info = r.json()["InformationList"]["Information"][0]
    names = [s for s in info.get("Synonym", []) if keep(s)]
    return {"cid": info.get("CID"), "synonyms": list(dict.fromkeys(names))[:KEEP]}


def build(eu: Path = EU, client: httpx.Client | None = None, pause: float = 0.25) -> dict[str, int]:
    path = eu / "synonyms.json"
    doc: dict[str, Any] = (
        json.loads(path.read_text(encoding="utf-8"))
        if path.exists()
        else {
            "source": "PubChem PUG REST, /rest/pug/compound/name/<CAS>/synonyms/JSON (first compound returned)",
            "about": "Names PubChem lists for each CAS number of the loaded slice, codes and registry numbers removed, "
            f"at most {KEEP} per compound in PubChem's order. Not INCI names as such: a match goes to a person.",
            "retrieved": "",
            "by_cas": {},
        }
    )
    own = client or httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=60)
    counts = {"looked_up": 0, "found": 0, "not_found": 0}
    try:
        for cas in cas_numbers(eu):
            if cas in doc["by_cas"]:
                got = doc["by_cas"][cas]
                if got:  # the filter may have tightened since the names were fetched
                    got["synonyms"] = [x for x in got["synonyms"] if keep(x)]
                continue
            got = fetch(cas, own)
            counts["looked_up"] += 1
            counts["found" if got else "not_found"] += 1
            doc["by_cas"][cas] = got
            time.sleep(pause)
    finally:
        if client is None:
            own.close()
    if counts["looked_up"]:
        doc["retrieved"] = datetime.now(UTC).date().isoformat()
    doc["by_cas"] = dict(sorted(doc["by_cas"].items()))
    path.write_text(json.dumps(doc, indent=0, ensure_ascii=False) + "\n", encoding="utf-8")
    return counts


def main() -> None:  # pragma: no cover - network
    print(build())


if __name__ == "__main__":  # pragma: no cover
    main()
