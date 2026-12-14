# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""SYNTHETIC ingredient names as people write them, with the truth: the CAS number of the ingredient meant, or none.

Variants: the exact name, other case and spacing, a synonym, the CAS number alone, name plus CAS, one or two typing
errors, a CAS number with a wrong check digit, another name the annex text gives (chemical name, INN, the Italian
text's name), an everyday Italian name, and invented names. Same author as the resolver: circular (README).
"""

from __future__ import annotations

import random
from typing import Any

from pifdesk.store import Store
from pifdesk.synth.world import PLAIN_INGREDIENTS
from pifdesk.textnorm import cas_valid

INVENTED = ["Estratto di Radice Lunare", "Olio di Stella Marina Blu", "Complesso Botanico X-7", "Polvere di Corallo Rosa",
            "Aqua Mirabilis Forte", "Peptide Lucente 9", "Fiore di Nebbia Bianca", "Burro di Noce Celeste"]  # fmt: skip


# everyday Italian names (written by hand from Italian labels and the Italian text of the regulation)
ITALIAN = [("acido salicilico", "69-72-7"), ("perossido di idrogeno", "7722-84-1"), ("fluoruro di sodio", "7681-49-4"),
           ("acido benzoico", "65-85-0"), ("sorbato di potassio", "24634-61-5"), ("benzoato di sodio", "532-32-1"),
           ("acido borico", "10043-35-3"), ("idrochinone", "123-31-9"), ("acido sorbico", "110-44-1"),
           ("alcool benzilico", "100-51-6"), ("fenossietanolo", "122-99-6"), ("acido lattico", "50-21-5"),
           # round 3, from the Italian text and Italian labels: names no Italian cell gives as such (a person decides)
           ("salicilato di metile", "119-36-8"), ("acido kojico", "501-30-4"), ("alfa-arbutina", "84380-01-8"),
           ("retinolo", "68-26-8"), ("cloruro di cetrimonio", "112-02-7")]  # fmt: skip

# hand-written, round 3: the chemical name an Annex II entry gives (no INCI name in the entry), and the INCI name of the
# same substance, which only a synonym list keyed by CAS connects (PubChem: not marked as INCI, so a person decides)
CHEMICAL = [("2-(4-tert-Butylbenzyl)propionaldehyde", "80-54-6"), ("bis(2-Ethylhexyl) phthalate", "117-81-7")]
BY_SYNONYM = [("Butylphenyl Methylpropional", "80-54-6"), ("Quinol", "123-31-9")]
# words that name a kind of material, not a substance: never an automatic match
GENERIC = ["Oil", "Extract", "Salts", "Acid", "Olio", "Estratto"]

# hand-written: names LESS specific than the annex name (the plain mineral vs its nano form, an oil without the plant
# part). The annex entry may not be the one meant, so no automatic match: a person decides (expect_cas None)
LOOSE = ["Hydroxyapatite", "Citrus Limon Oil", "Eucalyptus Globulus Oil", "Narcissus Poeticus"]


def typo(name: str, rng: random.Random, edits: int) -> str:
    s = list(name)
    for _ in range(edits):
        letters = [i for i, c in enumerate(s) if c.isalpha()]
        if len(letters) < 4:
            break
        i = rng.choice(letters[1:-1])
        op = rng.choice(["swap", "drop", "double"])
        if op == "swap" and i + 1 < len(s):
            s[i], s[i + 1] = s[i + 1], s[i]
        elif op == "drop":
            del s[i]
        else:
            s.insert(i, s[i])
    return "".join(s)


def bad_cas(cas: str) -> str:
    head, check = cas.rsplit("-", 1)
    return f"{head}-{(int(check) + 3) % 10}"


def generate(store: Store, seed: int = 20261202, n_base: int = 60) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    pool: list[tuple[str, str, list[str]]] = []  # (name, cas, synonyms)
    rows = store.q(
        "SELECT i.name, min(x.value) AS cas FROM ingredient i JOIN ident x ON x.ingredient_id = i.id"
        " JOIN ingredient_entry ie ON ie.ingredient_id = i.id JOIN entry e ON e.id = ie.entry_id"
        " WHERE x.kind = 'cas' AND e.annex IN ('III', 'V', 'VI') AND length(i.name) BETWEEN 6 AND 40 GROUP BY i.id ORDER BY i.name"
    )
    annex: list[tuple[str, str, list[str]]] = [(r["name"], r["cas"], []) for r in rows if cas_valid(r["cas"])]
    # one CAS can stand for several ingredients (a name and its nano form): keep the names a CAS identifies alone
    by_cas: dict[str, int] = {}
    for _n, c, _s in annex:
        by_cas[c] = by_cas.get(c, 0) + 1
    annex = [a for a in annex if by_cas[a[1]] == 1]
    # an ordinary ingredient no annex entry regulates (water, glycerin) is not an ingredient the checks can know: its
    # truth is none; a plain name whose CAS number is an annex ingredient's (talc) keeps that CAS
    annex_cas = {c for _n, c, _s in annex} | {
        r["value"] for r in store.q(
            "SELECT DISTINCT x.value FROM ident x JOIN ingredient i ON i.id = x.ingredient_id WHERE x.kind = 'cas' AND i.origin = 'annex'"
        )
    }  # fmt: skip
    plain = [(str(p["inci"]), str(p["cas"][0]), list(p["synonyms"])) for p in PLAIN_INGREDIENTS if p["cas"]]
    pool = rng.sample(annex, min(n_base - len(plain) // 2, len(annex))) + rng.sample(plain, len(plain) // 2)
    out: list[dict[str, Any]] = []
    for name, cas, syns in pool:
        kind = rng.choice(["exact", "case", "cas_only", "name_cas", "typo1", "typo2", "bad_cas", "synonym"])
        if kind == "synonym" and not syns:
            kind = "case"
        text, given_cas = name, ""
        if kind == "case":
            text = "  ".join(name.upper().split()) if rng.random() < 0.5 else name.lower()
        elif kind == "cas_only":
            text, given_cas = "", cas
        elif kind == "name_cas":
            given_cas = cas
        elif kind == "typo1":
            text = typo(name, rng, 1)
        elif kind == "typo2":
            text = typo(name, rng, 2)
        elif kind == "bad_cas":
            given_cas = bad_cas(cas)
        elif kind == "synonym":
            text = rng.choice(syns)
        known = cas in annex_cas
        out.append(
            {"text": text, "cas": given_cas, "expect_cas": cas if known else None, "variant": kind if known else "ordinary"}
        )
    # names the primary text itself gives (chemical names, INN, the Italian text's names) and everyday Italian names
    for name, cas, _s in rng.sample(annex, min(15, len(annex))):
        aliases = [r["value"] for r in store.q(
            "SELECT DISTINCT x.value FROM ident x JOIN ingredient i ON i.id = x.ingredient_id JOIN ident c"
            " ON c.ingredient_id = i.id WHERE c.kind = 'cas' AND c.value = ? AND x.kind IN ('chem', 'it') ORDER BY x.value",
            (cas,))
            if r["value"].lower() != name.lower()]  # fmt: skip
        if aliases:
            out.append({"text": rng.choice(aliases), "cas": "", "expect_cas": cas, "variant": "annex_alias"})
    loaded = {r["value"] for r in store.q("SELECT DISTINCT value FROM ident WHERE kind = 'cas'")}
    for text, cas in ITALIAN:
        out.append({"text": text, "cas": "", "expect_cas": cas if cas in loaded else None, "variant": "italian"})
    for inv in INVENTED:
        out.append({"text": inv, "cas": "", "expect_cas": None, "variant": "invented"})
    for loose in LOOSE:
        out.append({"text": loose, "cas": "", "expect_cas": None, "variant": "less_specific"})
    for text, cas in CHEMICAL:
        out.append({"text": text, "cas": "", "expect_cas": cas if cas in loaded else None, "variant": "chemical_name"})
    for text, cas in BY_SYNONYM:
        out.append({"text": text, "cas": "", "expect_cas": cas if cas in loaded else None, "variant": "inci_by_cas"})
    for text in GENERIC:
        out.append({"text": text, "cas": "", "expect_cas": None, "variant": "generic"})
    return out
