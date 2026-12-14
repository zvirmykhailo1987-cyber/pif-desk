# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""Which ingredient is this? Name as written (INCI, chemical name, synonym, typo) and optional CAS -> an ingredient.

Only two outcomes are automatic: an exact identifier that points to exactly one ingredient (and, when a CAS number is
given, agrees with it). An identifier is an official name of an entry (glossary, chemical name, the Italian text) or a
synonym recorded in the data for that ingredient. Everything else, a near spelling, a name shared by two ingredients, a
CAS number that points elsewhere than the name, a generic word ('oil', 'extract', 'acid'), a name that is only part of
an official name, a rule translation from Italian, a synonym from PubChem, is **doubtful** and goes to a person with
the candidates; nothing found is **none**. An ordinary ingredient that no annex entry regulates (water, glycerin) is
**none** too: it is known, but there is nothing to identify it against.
"""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field

from pifdesk.store import GENERIC, Store
from pifdesk.textnorm import cas_valid, damerau, fold, inci_key

CERTAIN, DOUBTFUL, NONE = "certain", "doubtful", "none"


@dataclass
class Candidate:
    ingredient_id: int
    name: str
    why: str


@dataclass
class Resolution:
    text: str
    cas: str
    status: str
    ingredient_id: int | None
    name: str
    reason: str
    candidates: list[Candidate] = field(default_factory=list)

    def as_json(self) -> dict[str, object]:
        return {
            "text": self.text,
            "cas": self.cas,
            "status": self.status,
            "ingredient_id": self.ingredient_id,
            "name": self.name,
            "reason": self.reason,
            "candidates": [c.__dict__ for c in self.candidates],
        }


_SOUNDS = [("ph", "f"), ("th", "t"), ("y", "i"), ("k", "c"), ("ae", "e")]


def sound(key: str) -> str:
    """A key as it sounds: the spellings people swap when they write a name they heard ('ph'/'f', 'y'/'i'),
    doubled letters single."""
    for a, b in _SOUNDS:
        key = key.replace(a, b)
    return re.sub(r"(.)\1+", r"\1", key)


_IT_SPELLING = [("ph", "f"), ("th", "t"), ("ch", "c"), ("rh", "r"), ("kh", "c"), ("y", "i"), ("k", "c"), ("j", "g"),
                ("w", "v"), ("x", "s"), ("h", "")]  # fmt: skip


def it_spelling(key: str) -> str:
    """A key as Italian spells the same chemical word ('kojic' -> 'cogic', 'chlorhexidine' -> 'cloresidine',
    'hydroxy' -> 'idrossi' -> 'idrosi'): the letters Italian does not use or writes otherwise, doubled letters single."""
    for a, b in _IT_SPELLING:
        key = key.replace(a, b)
    return re.sub(r"(.)\1+", r"\1", key)


class Resolver:
    """Keeps the identifier index of a store in memory (a few thousand keys)."""

    def __init__(self, store: Store) -> None:
        self.store = store
        self.by_key: dict[str, set[int]] = {}
        self.by_cas: dict[str, set[int]] = {}
        self.names: dict[int, str] = {}
        for r in store.q("SELECT id, name FROM ingredient"):
            self.names[r["id"]] = r["name"]
        self.by_loose: dict[str, set[int]] = {}
        self.by_syn: dict[str, set[int]] = {}
        self.inci_of: dict[str, set[int]] = {}  # the INCI name (the entry's own name cell) of each ingredient
        self.cas_ids: dict[int, set[str]] = {}
        for r in store.q("SELECT ingredient_id, kind, key FROM ident WHERE ingredient_id IS NOT NULL"):
            # a less specific name of the ingredient ('loose') and a synonym from PubChem are never automatic matches
            kind = r["kind"]
            target = {"loose": self.by_loose, "pubchem": self.by_syn, "cas": self.by_cas, "ec": self.by_cas}.get(
                kind, self.by_key
            )
            target.setdefault(r["key"], set()).add(r["ingredient_id"])
            if kind == "inci":
                self.inci_of.setdefault(r["key"], set()).add(r["ingredient_id"])
            if kind == "cas":
                self.cas_ids.setdefault(r["ingredient_id"], set()).add(r["key"])
        for r in store.q(
            "SELECT ingredient_id, value FROM ident WHERE ingredient_id IS NOT NULL AND kind IN ('inci', 'chem', 'it')"
            " AND value LIKE '%[%'"
        ):
            # 'Silver (nano)' for 'Silver (nano) [1 nm < particle diameter ≤ 100 nm]': the name without the bracketed
            # definition of the form is the same substance in a form a person confirms (never an automatic match)
            short = inci_key(re.sub(r"\[[^\]]*\]", " ", r["value"]))
            if short and short != inci_key(r["value"]):
                self.by_loose.setdefault(short, set()).add(r["ingredient_id"])
        # ordinary ingredients of the synthetic world that no annex entry names: known, but nothing regulates them
        self.ordinary = {
            r["id"]
            for r in store.q(
                "SELECT id FROM ingredient WHERE origin = 'synthetic' AND id NOT IN (SELECT ingredient_id FROM ingredient_entry)"
            )
        }
        self.keys = sorted(self.by_key)
        self.by_it_spelling: dict[str, set[str]] = {}
        for k in self.keys:
            self.by_it_spelling.setdefault(it_spelling(k), set()).add(k)
        self.by_sound: dict[str, set[str]] = {}
        for k in self.keys:
            self.by_sound.setdefault(sound(k), set()).add(k)
        self.groups = store.group_rules()
        self.by_words: dict[frozenset[str], set[int]] = {}
        for r in store.q(
            "SELECT ingredient_id, value FROM ident WHERE ingredient_id IS NOT NULL AND kind NOT IN ('cas', 'ec', 'pubchem')"
        ):
            ws = word_set(r["value"])
            if len(ws) >= 2:
                self.by_words.setdefault(ws, set()).add(r["ingredient_id"])

    def candidates(self, ids: set[int], why: str) -> list[Candidate]:
        return [Candidate(i, self.names.get(i, "?"), why) for i in sorted(ids, key=lambda i: self.names.get(i, ""))]

    def synonym_conflict(self, key: str, ids: set[int]) -> set[int]:
        """Ingredients of another substance (no CAS number in common with ``ids``) that list ``key`` among their
        PubChem synonyms. A name that is the INCI name of the ingredient itself has no conflict: the regulation's own
        name cell wins. Any other official name a PubChem record gives a different substance ('(E)-3,7-dimethylocta-
        2,6-dienal' in the citral row is geranial's name; '2,5-diaminotoluene sulphate' in the base's row is the
        sulphate's) is shared, and a shared name is never automatic."""
        if not key or ids & self.inci_of.get(key, set()):
            return set()
        mine = {c for i in ids for c in self.cas_ids.get(i, set())}
        return {i for i in self.by_syn.get(key, set()) - ids if not (self.cas_ids.get(i, set()) & mine)}

    def near(self, key: str, text: str = "") -> list[tuple[int, str]]:
        """Keys within a small edit distance, closest first: 1 edit from 6 characters, 2 from 8 when no single word
        differs by more than one ('Mehyl eugenl' for 'Methyl eugenol'), so that two different words ('Sodium citrate' /
        'Sodium nitrite') are not taken for a typing error."""
        if len(key) < 6:
            return []
        cap = 1 if len(key) < 8 else 2
        # spelled as it sounds ('chlorfenesin' for 'chlorphenesin', 'glicerin' for 'glycerin'): one edit's worth
        out = [(1, k) for k in sorted(self.by_sound.get(sound(key), set())) if k != key]
        for k in self.keys:
            if abs(len(k) - len(key)) > cap or (k[0] != key[0] and k[:2] != key[:2][::-1]):
                continue
            d = damerau(key, k, cap)
            if d == 2 and not self.word_by_word(text, k):
                continue
            if d <= cap and (1, k) not in out:
                out.append((d, k))
        return sorted(set(out))

    def word_by_word(self, text: str, k: str) -> bool:
        """Two edits are a typing error only word by word: the written name and a name with key ``k`` have the same
        number of words, each at most one edit away (two in a word of 8 letters or more). A one-word name is one such
        word ('Chhlorhexiine' for 'Chlorhexidine'): two edits in a word that long are still a typing error, and the
        match only ever goes to a person."""
        written = [inci_key(w) for w in re.split(r"[\s/]+", text) if inci_key(w)]
        for iid in self.by_key.get(k, set()):
            name = [inci_key(w) for w in re.split(r"[\s/]+", self.names.get(iid, "")) if inci_key(w)]
            pairs = list(zip(name, written, strict=True)) if len(name) == len(written) >= 1 else []
            if pairs and all(damerau(a, b, 2) <= (2 if len(a) >= 8 else 1) for a, b in pairs):
                return True
        return False

    def resolve(self, text: str, cas: str = "") -> Resolution:
        r = self._resolve(text, cas)
        if r.status == CERTAIN and r.ingredient_id in self.ordinary:
            return Resolution(
                r.text, r.cas, NONE, r.ingredient_id, r.name, "ingrediente ordinario: nessuna voce degli allegati lo regola"
            )
        return r

    def _resolve(self, text: str, cas: str = "") -> Resolution:
        text = " ".join(text.split())[:200]
        cas = cas.strip()
        if not cas and cas_valid(text):
            cas, text = text, ""
        key = inci_key(text)
        cas_ids: set[int] = set()
        notes = []
        if cas:
            if cas_valid(cas):
                cas_ids = self.by_cas.get(cas, set())
            else:
                notes.append(f"CAS {cas} non valido (cifra di controllo)")
        name_ids = self.by_key.get(key, set()) if key else set()
        words_in = set(re.findall(r"[a-z]+", fold(text)))
        if key and words_in and words_in <= GENERIC:
            # 'Oil', 'Extract', 'Salts': a kind of material, not a substance
            vague = name_ids | self.by_loose.get(key, set()) | cas_ids
            if vague:
                return Resolution(text, cas, DOUBTFUL, None, "", "nome generico: da precisare", self.candidates(vague, "nome"))
            return Resolution(text, cas, NONE, None, "", "nome generico: non identifica una sostanza")
        if name_ids and cas_ids:
            both = name_ids & cas_ids
            if len(both) == 1:
                i = next(iter(both))
                return Resolution(text, cas, CERTAIN, i, self.names[i], "nome e CAS concordano")
            return Resolution(
                text, cas, DOUBTFUL, None, "", "nome e CAS indicano ingredienti diversi",
                self.candidates(name_ids, "nome") + self.candidates(cas_ids - name_ids, "CAS"),
            )  # fmt: skip
        if len(name_ids) == 1:
            i = next(iter(name_ids))
            reason = "nome esatto" + (f"; {notes[0]}" if notes else "")
            if cas and cas_valid(cas) and not cas_ids:
                return Resolution(
                    text, cas, DOUBTFUL, None, "", "nome esatto ma CAS sconosciuto", self.candidates(name_ids, "nome")
                )
            other = self.synonym_conflict(key, name_ids)
            if other:
                return Resolution(
                    text, cas, DOUBTFUL, None, "", "nome di una voce, ma PubChem lo dà anche a un'altra sostanza: da confermare",
                    self.candidates(name_ids, "nome") + self.candidates(other, "sinonimo"),
                )  # fmt: skip
            return Resolution(text, cas, CERTAIN, i, self.names[i], reason)
        if len(name_ids) > 1:
            return Resolution(
                text, cas, DOUBTFUL, None, "", "nome condiviso da più ingredienti", self.candidates(name_ids, "nome")
            )
        if not key and len(cas_ids) == 1:
            i = next(iter(cas_ids))
            return Resolution(text, cas, CERTAIN, i, self.names[i], "solo CAS, univoco")
        if cas_ids:
            return Resolution(text, cas, DOUBTFUL, None, "", "nome non trovato, CAS noto", self.candidates(cas_ids, "CAS"))
        loose = self.by_loose.get(key, set()) if key else set()
        if loose:
            return Resolution(
                text, cas, DOUBTFUL, None, "", "nome meno specifico di quello dell'allegato (altra forma?): da confermare",
                self.candidates(loose, "nome meno specifico"),
            )  # fmt: skip
        syn = self.by_syn.get(key, set()) if key else set()
        if syn:
            return Resolution(
                text, cas, DOUBTFUL, None, "", "sinonimo da PubChem (per numero CAS), non un nome INCI: da confermare",
                self.candidates(syn, "sinonimo"),
            )  # fmt: skip
        folded = " ".join(re.findall(r"[a-z0-9]+", fold(text)))
        for entry_key, gid, certain, doubtful in self.groups:
            if folded and certain.search(folded):
                return Resolution(
                    text, cas, CERTAIN, gid, self.names.get(gid, entry_key),
                    f"membro del gruppo della voce {entry_key} secondo la definizione del regolamento",
                )  # fmt: skip
            if folded and doubtful.search(folded):
                return Resolution(
                    text, cas, DOUBTFUL, None, "", f"forse nel gruppo della voce {entry_key}: da confermare",
                    self.candidates({gid}, "gruppo"),
                )  # fmt: skip
        words = word_set(text)
        if words and words in self.by_words and key:
            ids_w = self.by_words[words]
            return Resolution(
                text, cas, DOUBTFUL, None, "", "stesse parole in altro ordine: da confermare", self.candidates(ids_w, "parole")
            )
        # a rule translation from Italian is not an official name: at best a candidate for a person
        for english in it_to_en_all(text):
            ekey = inci_key(english)
            # as written, as Italian spells the English word ('acido cogico' -> 'kojic acid'), or a typing error away
            close = (
                self.by_key.get(ekey, set())
                or {i for k in self.by_it_spelling.get(it_spelling(ekey), set()) for i in self.by_key[k]}
                or {i for _d, k in self.near(ekey, english) for i in self.by_key[k]}
            )
            close = close - self.ordinary  # a new set: never shrink the index itself
            if close:
                return Resolution(
                    text, cas, DOUBTFUL, None, "", f"nome italiano tradotto ({english}): da confermare",
                    self.candidates(close, "traduzione"),
                )  # fmt: skip
        near = self.near(key, text) if key else []
        if near:
            best = near[0][0]
            ids: set[int] = set()
            for d, k in near:
                if d == best:
                    ids |= self.by_key[k]
            return Resolution(
                text, cas, DOUBTFUL, None, "", f"grafia vicina (distanza {best}): da confermare", self.candidates(ids, "grafia")
            )
        return Resolution(text, cas, NONE, None, "", "; ".join(notes) or "nessun ingrediente corrisponde")


def word_set(text: str) -> frozenset[str]:
    return frozenset(w for w in re.findall(r"[a-z0-9]+", fold(text)) if len(w) > 1)


IT_WORDS = {
    "acido": "acid", "ossido": "oxide", "biossido": "dioxide", "diossido": "dioxide", "idrossido": "hydroxide",
    "perossido": "peroxide", "cloruro": "chloride", "fluoruro": "fluoride", "bromuro": "bromide", "ioduro": "iodide",
    "solfato": "sulfate", "solfito": "sulfite", "nitrato": "nitrate", "nitrito": "nitrite", "carbonato": "carbonate",
    "bicarbonato": "bicarbonate", "fosfato": "phosphate", "citrato": "citrate", "lattato": "lactate", "benzoato": "benzoate",
    "sorbato": "sorbate", "salicilato": "salicylate", "acetato": "acetate", "stearato": "stearate", "sodio": "sodium",
    "potassio": "potassium", "calcio": "calcium", "magnesio": "magnesium", "zinco": "zinc", "titanio": "titanium",
    "alluminio": "aluminum", "ammonio": "ammonium", "ferro": "iron", "argento": "silver", "rame": "copper",
    "idrogeno": "hydrogen", "glicerina": "glycerin", "alcool": "alcohol", "alcol": "alcohol", "etilico": "ethyl",
    "benzilico": "benzyl", "cetilico": "cetyl", "stearilico": "stearyl", "olio": "oil", "burro": "butter", "cera": "wax",
    "estratto": "extract", "foglia": "leaf", "foglie": "leaf", "seme": "seed", "semi": "seed", "radice": "root",
    "fiore": "flower", "fiori": "flower", "frutto": "fruit", "acqua": "aqua", "metile": "methyl", "metilico": "methyl",
    "etile": "ethyl", "propile": "propyl", "butile": "butyl", "benzile": "benzyl", "fenile": "phenyl",
    "cetrimonio": "cetrimonium", "alfa": "alpha",
}  # fmt: skip
# Italian endings and the English ones they may stand for ('arbutina' -> 'arbutine' or 'arbutin')
_IT_SUFFIX = [("ico", ("ic",)), ("ato", ("ate",)), ("ito", ("ite",)), ("uro", ("ide",)), ("ina", ("ine", "in")), ("olo", ("ol",))]


def it_to_en(text: str) -> str:
    """An Italian chemical or INCI-style name in English word order, by fixed rules ('acido salicilico' -> 'salicylic acid',
    'cloruro di sodio' -> 'sodium chloride'); '' when nothing in it looks Italian. The first of it_to_en_all."""
    got = it_to_en_all(text)
    return got[0] if got else ""


def it_to_en_all(text: str) -> list[str]:
    """Every rule translation of an Italian name (an ending may stand for two English ones); [] when nothing in it
    looks Italian. A rule translation is a candidate for a person, never an automatic match."""
    words = re.findall(r"[a-z0-9-]+", fold(text))
    italian = set(IT_WORDS) | {"di", "del", "della", "dei"}
    if not words or not (set(words) & italian or any(w.endswith(it) for w in words for it, _ in _IT_SUFFIX)):
        return []

    def tr(w: str) -> list[str]:
        if "-" in w.strip("-"):  # 'alfa-arbutina': each part
            return ["-".join(ps) for ps in itertools.product(*(tr(x) for x in w.split("-")))]
        if w in IT_WORDS:
            return [IT_WORDS[w]]
        for it, ens in _IT_SUFFIX:
            if w.endswith(it) and len(w) >= len(it) + 3:
                return [w[: -len(it)] + en for en in ens]
        return [w]

    if words[0] == "acido":
        order = [*(w for w in words[1:] if w not in ("di", "del", "della")), "acido"]
    elif "di" in words:
        i = words.index("di")
        order = [*(w for w in words[i + 1 :] if w not in ("del", "della", "dei")), *words[:i]]
    else:
        order = words
    out = [" ".join(ws) for ws in itertools.product(*(["acid"] if w == "acido" else tr(w) for w in order))]
    return [x for x in dict.fromkeys(out) if fold(x) != fold(text)]


def naive_resolve(store: Store, text: str) -> int | None:
    """Baseline: case-insensitive string equality with an ingredient's INCI name, nothing else."""
    r = store.one("SELECT id FROM ingredient WHERE lower(name) = lower(?)", (text.strip(),))
    return int(r["id"]) if r else None
