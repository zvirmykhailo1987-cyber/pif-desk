# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""A formula against Annexes II–VI as they stood on a date. Code decides; nothing here asks a model.

Findings, in Italian, each with the annex entry, its version and the act that last changed it:

* ``prohibited``: the substance is in Annex II (flagged CMR when the act that put it there is a CMR "omnibus" act);
* ``over_limit``: above the maximum concentration of the condition that covers the product;
* ``condition``: not allowed in this product type, for children under three, in oral or spray products, …;
* ``missing_warning``: a mandatory warning is not on the label, or a fragrance allergen above its threshold is not in the
  ingredient list;
* ``unknown``: anything the code cannot decide (an ingredient not identified, a supplier range across the limit, a limit
  expressed as another substance, a product type the vocabulary does not read, a date before the loaded law). Unknown is
  never compliant;
* ``formula_sum``: the formula does not add up to exactly 100 %;
* ``info``: conditions code cannot verify (pigmentary form, purity criteria…), listed for the person.

The product status is never "compliant": at best "no problem found by the checks run".
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

from pifdesk import producttype as pt
from pifdesk.paths import EU
from pifdesk.resolve import CERTAIN, NONE, Resolution, Resolver
from pifdesk.store import EntryView, Store
from pifdesk.textnorm import damerau, fold, inci_key, norm_quote
from pifdesk.units import HUNDRED, expressed_as, limit_in_other, parse_limit, parse_percent, show

BLOCKING = ("prohibited", "over_limit", "condition", "missing_warning", "formula_sum")
CLASSES = ("prohibited", "over_limit", "condition", "missing_warning", "unknown", "formula_sum", "info")
CLASS_IT = {
    "prohibited": "Vietato (All. II)",
    "over_limit": "Oltre il limite",
    "condition": "Condizione d'uso",
    "missing_warning": "Avvertenza o etichetta",
    "unknown": "Non determinabile",
    "formula_sum": "Somma della formula",
    "info": "Da verificare a mano",
}
FUNCTION_ANNEX = {"V": "conservante", "VI": "filtro UV", "IV": "colorante"}


def load_conversions(path: Path = EU / "formulas.json") -> dict[tuple[str, str], Decimal]:
    """Limits "expressed as" another species: the mass fraction of that species in the ingredient, computed from the
    molecular weights stored with their source (``data/eu/formulas.json``). Nothing else: a species without an entry
    there has no factor, and the checker says unknown. The ingredient itself named as the species ('salicylic acid',
    limit as acid) needs no factor and is handled where the limit is read."""
    if not path.exists():
        return {}
    doc = json.loads(path.read_text(encoding="utf-8"))
    out = {}
    for c in doc["conversions"]:
        factor = Decimal(c["species_mw"]) * int(c["units"]) / Decimal(c["ingredient_mw"])
        out[(inci_key(c["ingredient"]), inci_key(c["species"]))] = factor.quantize(Decimal("0.0001"))
    return out


CONVERSIONS = load_conversions()
_EQUIVALENT = re.compile(r"\s*\bequivalents?\b.*$|\s*\((?:re|ne)\)$", re.I)


def load_identities(path: Path = EU / "formulas.json") -> dict[str, dict[str, int]]:
    """Molecular formulas (PubChem, stored with their CID) of ingredients whose limit is written as their own formula
    ('6 % (as NH3)' for ammonia), as element counts by CAS number."""
    if not path.exists():
        return {}
    doc = json.loads(path.read_text(encoding="utf-8"))
    return {c["cas"]: elements(c["formula"]) for c in doc.get("identities", [])}


_FORMULA = re.compile(r"^(?:[A-Z][a-z]?\d*)+$")


def elements(formula: str) -> dict[str, int]:
    """'H3N' -> {'H': 3, 'N': 1}; {} when the text is not a plain formula."""
    if not _FORMULA.match(formula or ""):
        return {}
    out: dict[str, int] = {}
    for el, n in re.findall(r"([A-Z][a-z]?)(\d*)", formula):
        out[el] = out.get(el, 0) + int(n or 1)
    return out


IDENTITIES = load_identities()
# words that make a name a salt, a hydrate or a compound of the species rather than the species itself
SALT_WORD = re.compile(
    r"\b(?:sodium|potassium|calcium|magnesium|ammonium|lithium|zinc|strontium|alumin(?:i)?um|barium|copper|silver|"
    r"hcl|hydrochloride|dihydrochloride|hydrobromide|sulfate|sulphate|chloride|bromide|iodide|acetate|phosphate|citrate|"
    r"gluconate|glutamate|lactate|nitrate|hydroxide|peroxide|oxide|salts?|hydrate|sodio|potassio|calcio|magnesio|"
    r"ammonio|zinco|cloruro|solfato|acetato|fosfato|citrato|idrossido|perossido)\b",
    re.I,
)
_CLASS = {"base", "free", "phenol", "libera"}


def same_species(exp: str, name: str, texts: list[str], cas: set[str], max_text: str = "") -> bool:
    """Is the species a limit is "expressed as" the ingredient itself, so that no conversion factor is needed?

    * its name, or the name of its class the ingredient carries ('salicylic acid' as acid, 'thioglycolic acid' as
      thioglycolic acid, 'tetraaminopyrimidine sulfate' as sulfate), with nothing left in the ingredient's name that
      makes it a salt of the species ('zinc acetate' as zinc and 'strontium chloride' as strontium are not);
    * its free base or its phenol when the ingredient is not a salt ('quinine' as quinine base, 'o-phenylphenol' as
      phenol);
    * its own molecular formula, stored from PubChem by CAS number ('ammonia' as NH3).
    A written name that is a salt ('Ammonium hydroxide', 'cloruro di zinco') is never the species itself."""
    ew = set(re.findall(r"[a-z0-9]+", fold(exp)))
    nw = set(re.findall(r"[a-z0-9]+", fold(name)))
    if not ew:
        return True
    if any(SALT_WORD.search(t) and not set(re.findall(r"[a-z0-9]+", fold(t))) <= ew for t in texts):
        return False
    if ew <= nw:
        return not SALT_WORD.search(" ".join(sorted(nw - ew)))
    if SALT_WORD.search(name):
        return False
    if ew & _CLASS and ew - _CLASS <= nw and ("phenol" not in ew or any(w.endswith("phenol") for w in nw)):
        return True
    raw = re.search(re.escape(exp), max_text, re.I)
    want = elements(raw.group(0) if raw else "")
    return bool(want) and any(IDENTITIES.get(c) == want for c in cas)


@dataclass
class Line:
    """One line of the formula as given: a raw material of the catalogue, or an ingredient written directly."""

    text: str
    pct: Decimal | None
    function: str = ""
    cas: str = ""
    material: str = ""


@dataclass
class Contribution:
    text: str
    cas: str
    lo: Decimal
    hi: Decimal
    function: str
    line: int


@dataclass
class Finding:
    cls: str
    ingredient: str
    message: str
    entry: str = ""
    version_from: str = ""
    act: str = ""
    limit: str = ""
    concentration: str = ""
    condition: str = ""
    cmr: bool = False
    texts: list[str] = field(default_factory=list)  # the formula texts the finding comes from

    def as_json(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class IngredientResult:
    ingredient_id: int | None
    name: str
    lo: Decimal
    hi: Decimal
    functions: list[str]
    texts: list[str]
    entries: list[str] = field(default_factory=list)


_NAME_CHARS = re.compile(r"^[\w\s,.'()\[\]/+&*-]+$")


def readable_name(text: str) -> bool:
    """Could this be an ingredient name at all? INCI and chemical names are short runs of words, digits and the
    punctuation chemistry uses; a sentence, an instruction or a stray symbol is not a name, so it is not 'unlisted'
    but unknown (the person reads it)."""
    t = text.strip()
    return 0 < len(t) <= 80 and len(t.split()) <= 8 and bool(_NAME_CHARS.match(t)) and any(ch.isalpha() for ch in t)


# Lines that are not the name of one ingredient (HOLDOUT_FORMAT: 'a line that is not an ingredient name at all' is
# unknown): a reference to a document or an attachment, a quantity instead of a name, a mixture, a placeholder, two
# alternatives. Read on the folded text, in Italian and English, and only for a line the resolver does not read as an
# official name (V/39 is officially 'Mixture of 5-Chloro-2-methyl-isothiazol-3(2H)-one and …'); a whole-slice test
# keeps every INCI, chemical and Italian name of the loaded annexes and every ordinary ingredient clear of it.
_END = r"(?![a-z0-9])"
NOT_ONE_INGREDIENT: list[tuple[str, re.Pattern[str]]] = [
    ("rimanda a un documento", re.compile(
        r"\b(?:see|vedi|vedere|cfr|refer to|as per|come da|secondo|according to|in accordance with)\b"
        r"|\b(?:allegat[oaie]|attached|attachment|enclosed|specific(?:a|he)|specifications?|spec|schede?|datasheets?|"
        r"data sheets?|tds|sds|msds|coa|certificat\w*|documents?|documentazione|fornitor[ei]|suppliers?|vendors?|"
        r"produttor[ei]|manufacturers?)\b")),
    ("quantità al posto del nome", re.compile(
        r"(?:^|[\s(])(?:q\.?\s?b\.?|q\.?\s?s\.?(?:\s?p\.?)?|qsp)" + _END
        + r"|\b(?:quanto basta|quantum satis|ad 100|to 100|a 100|fino a 100|balance|bilanciamento|a saldo)" + _END)),
    ("miscela di più ingredienti", re.compile(r"\b(?:miscel[ae]|premiscel[ae]|mixtures?|blends?|premix|mix)\b")),
    ("segnaposto", re.compile(
        r"\b(?:tbd|tba|tbc|n\.?d\.?|n/a|da definire|da confermare|to be (?:defined|confirmed|determined)|unknown|"
        r"sconosciut[oaie]|ignot[oaie]|various|others?|altri|altre|other ingredients|etc|ecc|segreto|proprietary|"
        r"riservat[oaie]|confidential|xxx+)" + _END + r"|\?{2,}|\.{3}|…")),
    ("alternative", re.compile(r"\b(?:e/o|and/or|oppure)\b")),
]  # fmt: skip


def not_one_ingredient(text: str) -> str:
    """Why a formula line is not the name of one ingredient ('' when it may be one): 'vedi specifica fornitore
    allegata', 'see attached supplier specification', 'Aqua q.b.', 'miscela di oli essenziali', 'TBD'."""
    t = fold(text)
    return next((why for why, rx in NOT_ONE_INGREDIENT if rx.search(t)), "")


@dataclass
class Report:
    date: str
    law: str
    total: Decimal | None
    findings: list[Finding]
    ingredients: list[IngredientResult]
    resolutions: list[Resolution]
    unlisted: list[str] = field(default_factory=list)  # names that match nothing in the loaded data: not checked
    coverage: dict[str, tuple[int, int | None]] = field(default_factory=dict)

    def coverage_note(self) -> str:
        """The honest limit, once per product: what part of the annexes the checks could see."""
        parts = []
        for annex, (loaded, full) in self.coverage.items():
            if full and loaded < full:
                parts.append(f"Allegato {annex} caricato solo in parte: {loaded} di {full} voci")
        note = "; ".join(parts)
        if self.unlisted:
            names = ", ".join(self.unlisted[:12]) + ("…" if len(self.unlisted) > 12 else "")
            note += (". " if note else "") + (
                f"Non trovati nei dati caricati, quindi non controllati sul resto degli allegati: {names}"
            )
        return note

    @property
    def status(self) -> str:
        classes = {f.cls for f in self.findings}
        if classes & set(BLOCKING):
            return "non_conforme"
        if classes & {"unknown", "info"}:
            return "da_verificare"
        return "nessun_problema_rilevato"

    def counts(self) -> dict[str, int]:
        return {c: sum(1 for f in self.findings if f.cls == c) for c in CLASSES}

    def as_json(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "law": self.law,
            "status": self.status,
            "total": None if self.total is None else str(self.total),
            "counts": self.counts(),
            "findings": [f.as_json() for f in self.findings],
            "ingredients": [
                {
                    "ingredient_id": i.ingredient_id,
                    "name": i.name,
                    "min_pct": str(i.lo),
                    "max_pct": str(i.hi),
                    "functions": i.functions,
                    "lines": i.texts,
                    "entries": i.entries,
                }
                for i in self.ingredients
            ],
            "resolutions": [r.as_json() for r in self.resolutions],
            "unlisted": self.unlisted,
            "coverage_note": self.coverage_note(),
        }


def expand(lines: list[Line], materials: dict[str, dict[str, Any]]) -> tuple[list[Contribution], list[Finding]]:
    """Formula lines -> ingredient contributions (exact, or an interval when the supplier gives a range)."""
    out: list[Contribution] = []
    problems: list[Finding] = []
    for i, ln in enumerate(lines):
        if ln.pct is None:
            problems.append(Finding("unknown", ln.text, f"Riga {i + 1}: concentrazione non leggibile.", texts=[ln.text]))
            continue
        mat = materials.get(ln.material) if ln.material else None
        if ln.material and mat is None:
            problems.append(
                Finding("unknown", ln.text, f"Riga {i + 1}: materia prima {ln.material} non in catalogo.", texts=[ln.text])
            )
            continue
        if mat is None:
            out.append(Contribution(ln.text, ln.cas, ln.pct, ln.pct, ln.function, i))
            continue
        for comp in mat["composition"]:
            if "pct" in comp:
                lo = hi = Decimal(comp["pct"])
            else:
                lo, hi = Decimal(comp["range"][0]), Decimal(comp["range"][1])
            out.append(
                Contribution(
                    comp["inci"], comp.get("cas", ""), ln.pct * lo / HUNDRED, ln.pct * hi / HUNDRED,
                    comp.get("function") or ln.function, i,
                )
            )  # fmt: skip
    return out, problems


def inci_list(label: str) -> set[str]:
    return {inci_key(x) for x in label.replace(";", ",").split(",") if x.strip()}


def match_condition(product: pt.Product, conds: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, str]:
    """The first condition of an entry whose product type covers the product; else (None, the first text the
    vocabulary could not read, or '' when every condition plainly excludes the product)."""
    unsure = ""
    for c in conds or [{"label": "", "product_type": "", "max_text": "", "other": "", "warning": ""}]:
        a = pt.covers(c.get("product_type", ""), product)
        scope = pt.max_scope(c.get("max_text", ""))
        if a is not False and scope:
            b = True if pt.is_other(scope) else pt.covers(scope, product)
            a = False if b is False else (None if (a is None or b is None) else True)
        if a is None:
            unsure = unsure or (c.get("product_type") or scope)
            continue
        if a:
            if unsure and pt.is_other(c.get("product_type", "")):
                # 'Other products' means the products the conditions above do not cover: when one of them could not
                # be read (III/59 (a) 'Powdery products … for children under 3'), whether the product falls under it
                # or under 'Other' is not known
                return None, unsure
            return c, ""
    return None, unsure


class Checker:
    def __init__(self, store: Store, resolver: Resolver | None = None) -> None:
        self.store = store
        self.resolver = resolver or Resolver(store)

    def check(
        self,
        product: pt.Product,
        lines: list[Line],
        *,
        materials: dict[str, dict[str, Any]] | None = None,
        label_it: str = "",
        inci_label: str = "",
        date: str,
        confirmed: dict[str, int] | None = None,
    ) -> Report:
        """``confirmed`` maps an ingredient text (folded) to the ingredient a person chose for it."""
        law = self.store.law_at(date)
        findings: list[Finding] = []
        pcts = [ln.pct for ln in lines]
        total = None if any(p is None for p in pcts) else sum((p for p in pcts if p is not None), Decimal(0))
        if total is not None and total != HUNDRED:
            findings.append(
                Finding("formula_sum", "", f"La formula somma {show(total)} % invece di 100 %.", concentration=show(total))
            )
        if law is None:
            findings.append(Finding("unknown", "", f"Nessuna versione del regolamento caricata è in vigore al {date}."))
            return Report(date, "", total, findings, [], [])
        contributions, problems = expand(lines, materials or {})
        findings += problems
        resolutions: list[Resolution] = []
        unlisted: list[str] = []
        groups: dict[int, IngredientResult] = {}
        for c in contributions:
            res = self.resolver.resolve(c.text, c.cas)
            why = "" if res.status == CERTAIN else not_one_ingredient(c.text)
            if why and fold(c.text) not in (confirmed or {}):
                # an official name is a name ('Mixture of 5-Chloro-2-methyl-isothiazol-3(2H)-one and …' is V/39's)
                resolutions.append(res)
                findings.append(
                    Finding(
                        "unknown", c.text, f"Riga che non è il nome di un ingrediente ({why}): da verificare.", texts=[c.text]
                    )
                )
                continue
            chosen = (confirmed or {}).get(fold(c.text))
            if res.status != CERTAIN and chosen is not None:
                res.status, res.ingredient_id = CERTAIN, chosen
                res.name, res.reason = self.resolver.names.get(chosen, "?"), "confermato da una persona"
            resolutions.append(res)
            if res.status == NONE and not readable_name(c.text):
                findings.append(
                    Finding("unknown", c.text, "Riga non leggibile come nome di ingrediente: da verificare.", texts=[c.text])
                )
                continue
            if res.status == NONE and res.ingredient_id is not None:
                continue  # an ordinary ingredient the data knows, which no annex entry regulates (water, glycerin)
            if res.status == NONE:
                # matches nothing the loaded data knows (an ordinary unregulated ingredient, or one outside the slice):
                # not an alarm per ingredient; the product says once what was not checked (coverage_note)
                if c.text not in unlisted:
                    unlisted.append(c.text)
                continue
            if (
                res.status != CERTAIN
                and res.candidates
                and not any(self.store.entries_of(x.ingredient_id, date) for x in res.candidates)
            ):
                # doubtful, but every candidate is an ingredient no loaded annex entry regulates ('Glicerin' for
                # 'Glycerin'): whichever it is, nothing here would be checked; said once in the note, not an alarm
                maybe = ", ".join(x.name for x in res.candidates[:2])
                label = f"{c.text} (forse {maybe})"
                if label not in unlisted:
                    unlisted.append(label)
                continue
            if res.status != CERTAIN or res.ingredient_id is None:
                findings.append(
                    Finding("unknown", c.text, f"Ingrediente non identificato con certezza ({res.reason}).", texts=[c.text])
                )
                continue
            g = groups.setdefault(
                res.ingredient_id, IngredientResult(res.ingredient_id, res.name, Decimal(0), Decimal(0), [], [])
            )
            g.lo += c.lo
            g.hi += c.hi
            if c.function and c.function not in g.functions:
                g.functions.append(c.function)
            g.texts.append(c.text)
        labels = inci_list(inci_label)
        for g in groups.values():
            assert g.ingredient_id is not None
            entries = self.store.entries_of(g.ingredient_id, date)
            g.entries = [e.key for e in entries]
            findings += self.ingredient_findings(product, g, entries, label_it, labels)
        return Report(
            date, law["celex"], total, findings, list(groups.values()), resolutions, unlisted, self.store.coverage(law["celex"])
        )

    def ingredient_findings(
        self, product: pt.Product, g: IngredientResult, entries: list[EntryView], label_it: str, labels: set[str]
    ) -> list[Finding]:
        out: list[Finding] = []
        # one substance, several entries of the same annex for different product types (III/8a oxidative hair dyes,
        # III/8b eyelash products): the product falls under the one that covers it; the others are not violated
        # an entry for another physical form of the substance ('Silver (nano)', 'Silver (massive)' in Annex II next
        # to the colorant CI 77820, silver powder), reached only through the CAS number the forms share: it does not
        # govern a name that does not say that form; a person checks the particle size
        own = [e for e in entries if e.by_name and named_by_inci(e, g)]
        other_form = [e for e in entries if e not in own and other_form_entry(e, g, own)]
        for e in other_form:
            out.append(
                Finding(
                    "info", g.name,
                    f"Stesso numero CAS della voce {e.key} ({e.name[:90]}), che riguarda un'altra forma della sostanza: "
                    "verificare la forma e la dimensione delle particelle.",
                    entry=e.key, version_from=e.applies_from or e.valid_from, act=e.act_celex, texts=list(g.texts),
                )
            )  # fmt: skip
        entries = [e for e in entries if e not in other_form]
        covering = {e.annex for e in entries if e.annex != "II" and match_condition(product, e.conditions)[0] is not None}
        outside: set[str] = set()  # entries an Annex II exception names whose scope this product is outside of
        for e in (x for x in entries if x.annex == "II"):
            outside |= self.outside_exception(product, g, e, entries)
        by_function = function_entries(entries)
        for e in entries:
            base: dict[str, Any] = {
                "ingredient": g.name,
                "entry": e.key,
                "version_from": e.applies_from or e.valid_from,
                "act": e.act_celex,
                "cmr": e.cmr,
                "texts": list(g.texts),
            }
            if e.annex == "II":
                excepted = exception_refs(str(e.data.get("chemical_name", "")))
                named = [x for x in entries if x.annex != "II" and any(x.annex == a and r in ("", x.ref) for a, r in excepted)]
                if named and not {x.key for x in named} <= outside:
                    continue  # "… with the exception of entry N in Annex III", and the product is within (or maybe within) it
                cmr = " Sostanza CMR (art. 15): inserita da un atto CMR." if e.cmr else ""
                why = ""
                if named:
                    keys = ", ".join(x.key for x in named)
                    why = f" L'eccezione ({keys}) vale solo nel suo ambito, e questo prodotto ne è fuori."
                out.append(Finding("prohibited", message=f"{g.name} è nell'Allegato II (voce {e.ref}).{why}{cmr}", **base))
                continue
            if e.key in outside:
                continue  # the Annex II prohibition above is the finding: the excepted entry does not apply here
            if e.annex == "III" and e.key in by_function and (not g.functions or by_function[e.key] & set(g.functions)):
                # which row applies depends on the function: with none given the function annex's 'unknown' is the
                # finding (nothing else for this ingredient); used for that function, the function annex governs
                continue
            fn = FUNCTION_ANNEX.get(e.annex)
            if fn and fn not in g.functions:
                if not g.functions:
                    out.append(
                        Finding(
                            "unknown",
                            message=f"Funzione non dichiarata: l'Allegato {e.annex} vale solo se usato come {fn}.",
                            **base,
                        )
                    )
                continue
            conds = e.conditions
            if conds and all(pt.is_deleted(str(c.get("product_type", ""))) for c in conds):
                continue  # 'Moved or deleted': the row regulates nothing any more
            if e.annex in covering and match_condition(product, conds)[0] is None:
                continue
            if (
                e.annex == "III"
                and "conservante" in g.functions
                and any(r.code == "not_preservative" for c in conds for r in pt.restrictions(c.get("other", "")))
            ):
                continue  # used as a preservative: Annex V governs, not this entry
            out += self.condition_findings(product, g, e, conds, base, label_it, labels)
        return out

    def condition_findings(
        self,
        product: pt.Product,
        g: IngredientResult,
        e: EntryView,
        conds: list[dict[str, Any]],
        base: dict[str, Any],
        label_it: str,
        labels: set[str],
    ) -> list[Finding]:
        out: list[Finding] = []
        conds = for_substance(conds, g, self.cas_of(g))
        matched, unsure = match_condition(product, conds)
        if matched is None:
            if unsure:
                out.append(
                    Finding(
                        "unknown", message=f"Il tipo di prodotto della voce non è leggibile dal codice: «{unsure[:160]}».", **base
                    )
                )
            else:
                kinds = "; ".join(c.get("product_type", "") for c in conds)[:200]
                out.append(Finding("condition", message=f"Ammesso solo in: {kinds}. Non previsto per «{product.k.it}».", **base))
            return out
        label = matched.get("label", "")
        base = {**base, "condition": label}
        sub = sub_item(matched, product)
        max_text = only_sub(str(matched.get("max_text", "")), sub)
        limit = parse_limit(max_text)
        after_mixing = False
        if limit is None:
            # some entries give the limit in the 'Other' column ('… applied to hair must not exceed 2 % calculated as
            # free base'); after oxidative mixing it is the concentration ON THE HAIR, not in the product as sold
            other_text = only_sub(str(matched.get("other", "")), sub)
            limit, words = limit_in_other(other_text)
            if limit is not None:
                max_text = words
                after_mixing = bool(re.search(r"after mixing|dopo (?:la )?miscelazione|se mescolat", other_text, re.I))
        if limit is not None:
            factor = Decimal(1)
            exp = _EQUIVALENT.sub("", expressed_as(max_text)).strip() or equivalent_of(max_text, conds)
            if exp and not same_species(exp, g.name, g.texts, self.cas_of(g), max_text):
                got = CONVERSIONS.get((inci_key(g.name), inci_key(exp)))
                if got is None:
                    out.append(
                        Finding(
                            "unknown",
                            message=f"Limite espresso come «{exp}»: nessun fattore di conversione nei dati primari "
                            "(peso molecolare con fonte o nota del regolamento).",
                            limit=max_text,
                            **base,
                        )
                    )
                    limit = None
                else:
                    factor = got
            if limit is not None:
                lo, hi = g.lo * factor, g.hi * factor
                conc = show(lo) if lo == hi else f"{show(lo)}–{show(hi)}"
                ratio = mixing_ratio(label_it) if after_mixing else None
                if after_mixing and ratio is not None:
                    # the label states the ratio (product : developer): the concentration on the hair is known
                    lo, hi = lo * ratio, hi * ratio
                    conc = (show(lo) if lo == hi else f"{show(lo)}–{show(hi)}") + " dopo la miscelazione"
                    after_mixing = False
                if after_mixing and hi > limit:
                    # mixing with the developer only dilutes: at or under the limit in the product is enough; above
                    # it, the answer depends on the mixing ratio, which neither the formula nor the label gives
                    out.append(
                        Finding(
                            "unknown",
                            message=f"{conc} % nel prodotto; il limite di {show(limit)} % vale sui capelli dopo la "
                            "miscelazione: serve il rapporto di miscelazione.",
                            limit=show(limit),
                            concentration=conc,
                            **base,
                        )
                    )
                elif after_mixing:
                    pass
                elif lo > limit:
                    out.append(
                        Finding(
                            "over_limit",
                            message=f"{conc} % oltre il massimo di {show(limit)} %.",
                            limit=show(limit),
                            concentration=conc,
                            **base,
                        )
                    )
                elif hi > limit:
                    out.append(
                        Finding(
                            "unknown",
                            message=f"L'intervallo del fornitore ({conc} %) comprende il limite di {show(limit)} %: serve il dato esatto.",
                            limit=show(limit),
                            concentration=conc,
                            **base,
                        )
                    )
        other = only_sub(str(matched.get("other", "")), sub)
        verified = False
        for r in pt.restrictions(other):
            verified = True
            if r.code == "label_list":
                thr = pt.label_threshold(other, product)
                if thr is None:
                    continue
                t = Decimal(thr)
                if inci_key(g.name) in labels:
                    continue
                if g.lo > t:
                    out.append(
                        Finding(
                            "missing_warning",
                            message=f"Sopra {show(t)} %: {g.name} deve comparire nell'elenco degli ingredienti.",
                            **base,
                        )
                    )
                elif g.hi > t:
                    out.append(
                        Finding(
                            "unknown",
                            message=f"Non si sa se supera {show(t)} %: obbligo di indicarlo in etichetta da verificare.",
                            **base,
                        )
                    )
            elif (hit := pt.violates3(r, product)) is True:
                out.append(Finding("condition", message=f"Condizione della voce non rispettata: «{r.text[:180]}».", **base))
            elif hit is None:
                out.append(
                    Finding(
                        "unknown",
                        message=f"Il tipo di prodotto non basta a dire se vale la condizione «{r.text[:160]}».",
                        **base,
                    )
                )
        if other and not verified:
            out.append(Finding("info", message=f"Condizione da verificare: «{other[:200]}».", **base))
        out += warning_findings(matched, e, product, g, sub, label_it, base)
        return out

    def outside_exception(self, product: pt.Product, g: IngredientResult, e: EntryView, entries: list[EntryView]) -> set[str]:
        """Keys of the entries an Annex II entry excepts ('Hydroquinone, with the exception of entry 14 in Annex III')
        whose scope this product is certainly outside: none of their product types covers it, or the ingredient is
        declared for another function than the one their annex regulates. There Annex II applies (Art. 14(1)(a))."""
        refs = exception_refs(str(e.data.get("chemical_name", "")))
        out = set()
        for x in entries:
            if x.annex == "II" or not any(x.annex == a and r in ("", x.ref) for a, r in refs):
                continue
            fn = FUNCTION_ANNEX.get(x.annex)
            if fn and g.functions and fn not in g.functions:
                out.add(x.key)
                continue
            matched, unsure = match_condition(product, for_substance(x.conditions, g, self.cas_of(g)))
            if matched is None and not unsure:
                out.add(x.key)
        return out

    def cas_of(self, g: IngredientResult) -> set[str]:
        if g.ingredient_id is None:
            return set()
        return {r["value"] for r in self.store.idents(g.ingredient_id) if r["kind"] == "cas"}


# words that name a physical form of a substance in an entry's name; Italian and English, to one form each
_FORMS = [
    ("nano", re.compile(r"\bnano\b|\bnanomateria\w*|\bnanoparticell\w*|\bnanoparticle\w*", re.I)),
    ("massive", re.compile(r"\bmassive\b|\bmassicci\w*", re.I)),
    ("colloidal", re.compile(r"\bcolloidal\w*", re.I)),
    ("powder", re.compile(r"\bpowder\w*|\bpolver\w*", re.I)),
    ("fibre", re.compile(r"\bfib(?:re|er|ra)s?\b", re.I)),
]


def forms_of(text: str) -> set[str]:
    """The physical forms a name states ('Silver (nano) [1 nm < …]' -> {'nano'})."""
    return {form for form, rx in _FORMS if rx.search(text or "")}


def named_by_inci(e: EntryView, g: IngredientResult) -> bool:
    """Is the ingredient one of the entry's own INCI names (or its CI number), not only a name its chemical-name cell
    shares with another entry ('Titanium dioxide' is the chemical name of VI/27a 'Titanium Dioxide (nano)')?"""
    cells = [x.strip() for x in re.split(r"[;,]", str(e.data.get("inci") or "")) if x.strip()]
    keys = {inci_key(x) for x in cells} | {inci_key(f"CI {x}") for x in cells if x[:1].isdigit()}
    return inci_key(g.name) in keys or any(inci_key(t) in keys for t in g.texts)


def entry_forms(e: EntryView) -> set[str]:
    return forms_of(" ".join(str(e.data.get(k) or "") for k in ("chemical_name", "inci", "chemical_name_it")))


def other_form_entry(e: EntryView, g: IngredientResult, own: list[EntryView]) -> bool:
    """Is an entry about a form of the substance that the ingredient is not? Its names state one or more forms
    ('Silver (nano)', 'Silver (massive)'), and none of them is stated by the ingredient's name, its formula texts
    (INCI names a nanomaterial '(nano)', Art. 19(1)(g)) or the entries that name it (CI 77820 is silver powder)."""
    named = entry_forms(e)
    mine = forms_of(" ".join([g.name, *g.texts])).union(*(entry_forms(x) for x in own))
    return bool(named) and not named & mine


def function_entries(entries: list[EntryView]) -> dict[str, set[str]]:
    """Annex III entries whose application depends on the function the ingredient is used for, with the functions for
    which another annex governs instead: a row 'for purposes other than inhibiting the development of micro-organisms'
    when the substance has an Annex V entry (climbazole III/310 and V/32), and a row with the same substance and form
    as an entry of Annex IV, V or VI (silver powder: III/379 toothpaste and mouthwash, IV/142 as a colorant in lip
    products and eye shadow)."""
    fn = {
        e.key: FUNCTION_ANNEX[e.annex]
        for e in entries
        if e.annex in FUNCTION_ANNEX and not all(pt.is_deleted(str(c.get("product_type", ""))) for c in e.conditions or [{}])
    }
    if not fn:
        return {}
    out: dict[str, set[str]] = {}
    for e in entries:
        if e.annex != "III":
            continue
        got: set[str] = set()
        if "V" in {k.split("/")[0] for k in fn} and any(
            r.code == "not_preservative" for c in e.conditions for r in pt.restrictions(c.get("other", ""))
        ):
            got.add(FUNCTION_ANNEX["V"])
        mine = fold(str(e.data.get("chemical_name") or ""))
        for x in entries:
            if x.key in fn and mine and fold(str(x.data.get("chemical_name") or "")) == mine:
                got.add(fn[x.key])
        if got:
            out[e.key] = got
    return out


_EXCEPTION = re.compile(r"\b(?:with the exception of|except)\b(.*)$", re.I | re.S)
_ANNEX_REF = re.compile(r"(?:\bentry\s+(\d+[a-z]?)\s+(?:in|of)\s+)?\bAnnex\s+(III|IV|V|VI)\b", re.I)


def exception_refs(chemical_name: str) -> list[tuple[str, str]]:
    """(annex, entry or '') an Annex II name excepts: 'with the exception of entry 14 in Annex III' -> [('III', '14')],
    'except those special cases included in Annex V' -> [('V', '')]."""
    m = _EXCEPTION.search(chemical_name or "")
    if not m:
        return []
    return [(a.upper(), r or "") for r, a in _ANNEX_REF.findall(m.group(1))]


def for_substance(conds: list[dict[str, Any]], g: IngredientResult, cas: set[str]) -> list[dict[str, Any]]:
    """An entry whose substances have conditions of their own (V/3: the acid, then its salts): only the conditions of
    the substance the ingredient is. When it is none of them by name or CAS, every condition is kept.

    Lettered conditions '(a) … (d)' are the product types of the whole entry: when the table puts a different
    substance on each lettered row (III/24 of 2026: six zinc salts beside four product types), the substance is the
    row of the name column, not the scope of the letter, and every lettered condition binds every substance."""
    if not any(c.get("substances") for c in conds):
        return conds
    lettered = [c for c in conds if c.get("label")]
    if len({tuple(c.get("substances") or []) for c in lettered}) > 1:
        conds = [{**c, "substances": [], "substance_cas": []} if c.get("label") else c for c in conds]
        if not any(c.get("substances") for c in conds):
            return conds
    keys = {inci_key(g.name)} | {inci_key(t) for t in g.texts}
    mine = [
        c for c in conds if keys & {inci_key(x) for x in c.get("substances") or []} or cas & set(c.get("substance_cas") or [])
    ]
    return mine or conds


def equivalent_of(max_text: str, conds: list[dict[str, Any]]) -> str:
    """A limit given in equivalents of a reference substance ('0,05 % Retinol Equivalent (RE)', then '0,3 % RE' in the
    next condition): the reference substance, or ''."""
    m = re.search(r"\b([A-Za-z][\w-]*)\s+equivalents?\b", max_text, re.I)
    if m:
        return m[1]
    for c in conds:
        for name, abbr in re.findall(r"\b([A-Za-z][\w-]*)\s+equivalents?\s*\((\w+)\)", str(c.get("max_text", "")), re.I):
            if re.search(rf"%\s*{re.escape(abbr)}\b", max_text):
                return str(name)
    return ""


_SUB = re.compile(r"^\[(i{1,3}|iv)\]\s*")


def sub_item(cond: dict[str, Any], product: pt.Product) -> str | None:
    """A condition split into general and professional use by sub-items ('(a)(i) General use … (ii) Professional
    use', III/2a): the sub-item that covers the product. None when the condition has no such split."""
    general = professional = None
    for line in f"{cond.get('product_type', '')}\n{cond.get('other', '')}".split("\n"):
        m = _SUB.match(line)
        if not m:
            continue
        rest = line[m.end() :].lower()
        if "professional" in rest:
            professional = m[1]
        elif "general" in rest:
            general = m[1]
    if general is None and professional is None:
        return None
    return professional if product.professional else general


def only_sub(text: str, sub: str | None) -> str:
    """The lines of a cell that apply to a sub-item: lines without one, and lines of that one (prefix removed). With
    no sub-item every line is kept, prefix removed."""
    out = []
    for line in text.split("\n"):
        m = _SUB.match(line)
        if m and sub is not None and m[1] != sub:
            continue
        out.append(line[m.end() :] if m else line)
    return "\n".join(out)


_RATIO_ON_LABEL = re.compile(
    r"(?:mixing ratio|rapporto di miscelazione|miscelare|mix)[^0-9\n]{0,40}(\d+(?:[.,]\d+)?)\s*[:+]\s*(\d+(?:[.,]\d+)?)", re.I
)


def mixing_ratio(label: str) -> Decimal | None:
    """The share of this product in the mixture from a ratio printed on the label ('Rapporto di miscelazione 1:1' ->
    0.5): the first number is the product, the second the developer, as the annex wording uses it. None if absent."""
    m = _RATIO_ON_LABEL.search(label or "")
    if not m:
        return None
    a, b = (Decimal(x.replace(",", ".")) for x in (m[1], m[2]))
    return a / (a + b) if a > 0 and b >= 0 else None


def note_scope(note: str, product: pt.Product, g: IngredientResult) -> bool | None:
    """Does a footnote attached to a warning line leave the warning in force for this product? True / False, or None
    when it depends on something the formula does not say (the purpose of a UV filter at 0,5 % or less)."""
    t = fold(note)
    if re.search(r"\b(?:solely|only|soltanto|solo)\b.*\b(?:children|bambini)\b", t):
        if not product.children_u3:
            return False
        if re.search(r"prolonged contact|contatto prolungat", t) and product.k.rinse_off:
            return False
        excluded = bool(re.search(r"other than|diversi da", t)) and product.k.code in ("shampoo", "shower_gel")
        return not excluded
    m = re.search(r"(?:only if|solo se) (?:the |la )?concentra\w* (?:exceeds|supera) (?:lo |il |l')?(\d+(?:[.,]\d+)?)", t)
    if m:
        thr = Decimal(m[1].replace(",", "."))
        return True if g.lo > thr else (False if g.hi <= thr else None)
    m = re.search(
        r"not required if (?:the )?concentration is (\d+(?:[.,]\d+)?) ?% or less"
        r"|non si applica se la concentrazione e pari o inferiore (?:allo |al |a )?(\d+(?:[.,]\d+)?)",
        t,
    )
    if m:
        thr = Decimal((m[1] or m[2]).replace(",", "."))
        if g.hi > thr:
            return True
        return False if any("protezione" in f or "protection" in f for f in g.functions) else None
    return True


def warning_findings(
    matched: dict[str, Any],
    e: EntryView,
    product: pt.Product,
    g: IngredientResult,
    sub: str | None,
    label_it: str,
    base: dict[str, Any],
) -> list[Finding]:
    """The label against the mandatory warning, in the official Italian or the official English wording: either one,
    complete, is enough. Lines a footnote limits to other products are not required; lines whose footnote depends on
    something the formula does not say make an unknown, not an alarm."""
    it_ok = bool(e.data.get("it_aligned"))
    langs = []
    if it_ok and matched.get("warning_it"):
        langs.append(("it", warning_items(str(matched["warning_it"]), matched.get("notes_it") or [], product, g, sub, label_it)))
    if matched.get("warning"):
        langs.append(("en", warning_items(str(matched["warning"]), matched.get("notes") or [], product, g, sub, label_it)))
    langs = [(lang, items) for lang, items in langs if items]
    if not langs:
        return []
    results = []
    for lang, items in langs:
        required = [s for s, scope in items if scope is True and not label_has(label_it, s)]
        unsure = [s for s, scope in items if scope is None and not label_has(label_it, s)]
        if not required and not unsure:
            return []  # complete in one language
        results.append((lang, required, unsure))
    if all(required for _, required, _ in results):
        lang, first, _ = results[0]
        note = " (testo italiano non disponibile: confrontato con l'inglese)" if lang == "en" else ""
        shown = "; ".join(f"«{w}»" for w in first[:3]) + (f" e altre {len(first) - 3}" if len(first) > 3 else "")
        return [Finding("missing_warning", message=f"Avvertenza obbligatoria assente in etichetta: {shown}{note}.", **base)]
    _, _, unsure = next(r for r in results if not r[1])
    shown = "; ".join(f"«{w}»" for w in unsure[:2])
    return [
        Finding(
            "unknown",
            message=f"Avvertenza forse obbligatoria, assente in etichetta: {shown}; dipende da una nota della voce "
            "che la formula non permette di decidere.",
            **base,
        )
    ]


def warning_items(
    text: str,
    notes: list[dict[str, str]],
    product: pt.Product | None,
    g: IngredientResult | None,
    sub: str | None,
    label: str = "",
) -> list[tuple[str, bool | None]]:
    """Sentences of a warning cell with whether each is required here (True), not required (False, dropped) or
    undecidable (None). A line's footnotes decide its scope; a sub-item line of the other sub-item is dropped. A
    lead-in ('For any toothpaste … in a concentration of 0,1 to 0,15 % calculated as F unless … the following labelling
    is obligatory:') decides the scope of the wording it introduces, on its line and on the lines after it."""
    out: list[tuple[str, bool | None]] = []
    lead: bool | None = True
    for raw, originals in joined_lines(text):
        m = _SUB.match(raw)
        if m and sub is not None and m[1] != sub:
            continue
        scope: bool | None = True
        if product is not None and g is not None:
            for n in notes:
                if n.get("col") == "warning" and n.get("line") in originals:
                    s = note_scope(n.get("text", ""), product, g)
                    if s is False:
                        scope = False
                    elif s is None and scope is True:
                        scope = None
            got = _LEAD_IN.search(fold(raw))
            if got:
                lead = lead_in_scope(got.group(1), product, g, label)
        body = raw[m.end() :] if m else raw
        head = _HEAD_IN.match(fold(body))
        if head and not _LEAD_IN.search(fold(body)):
            # a product heading, not wording to print: it decides the lines it heads
            body = body.split(":", 1)[1]
            if product is not None and g is not None:
                lead = lead_in_scope(head.group(1), product, g, label)
        above = _ABOVE.match(body)
        if above:
            # 'Above 2 %: Contains ammonia' / 'Superiore al 2 % contiene ammoniaca': the line binds only above the
            # concentration it states; the words after it are the wording to print
            body = body[above.end() :]
            if product is not None and g is not None:
                at = threshold_scope(above, g)
                if not body.strip():
                    lead = at  # the threshold heads the lines that follow
                elif at is False or (at is None and scope is True):
                    scope = at
        scope = False if False in (scope, lead) else (None if None in (scope, lead) else True)
        if scope is False:
            continue
        out += [(w, scope) for w in sentences(body)]
    return out


# a concentration that heads a warning line: 'Above 2 %:', 'Superiore al 2 %', 'If the concentration exceeds 0,5 %:'
_ABOVE = re.compile(
    r"^\W*(?:above|over|more than|greater than|exceeding|(?:only )?(?:if|when|where) (?:the )?concentration "
    r"(?:exceeds|is (?:above|higher than|greater than|more than))|superiore (?:al|allo|a)|oltre (?:il|l'|lo)?|"
    r"sopra (?:il|l'|lo)?|(?:se|quando) (?:la )?concentrazione (?:supera|(?:e|è) superiore (?:al|allo|a)))\s*"
    r"(\d+(?:[.,]\d+)?)\s*%\s*(?:\(?(?:as|come|calculated as|calcolat\w* come)\s+(\w+)\)?)?\s*:?\s*",
    re.I,
)


def threshold_scope(above: re.Match[str], g: IngredientResult) -> bool | None:
    """Is the ingredient above the concentration a warning line starts with? With the species named after it ('as F')
    converted only by a factor from primary data; without a factor a concentration that is under the threshold as
    weighed is under it as the species too, anything else is undecidable."""
    thr = Decimal(above.group(1).replace(",", "."))
    species = above.group(2) or ""
    factor = (
        Decimal(1)
        if not species or same_species(species, g.name, g.texts, set())
        else CONVERSIONS.get((inci_key(g.name), inci_key(species)))
    )
    if factor is None:
        return False if g.hi <= thr else None
    return True if g.lo * factor > thr else (False if g.hi * factor <= thr else None)


def joined_lines(text: str) -> list[tuple[str, list[str]]]:
    """Lines of a cell with a sentence broken over two lines joined again ('… containing Retinol, Retinyl Acetate or' /
    'Retinyl Palmitate the following labelling …', III/376), each with the original lines it is made of."""
    out: list[tuple[str, list[str]]] = []
    for raw in text.split("\n"):
        prev = out[-1][0].rstrip() if out else ""
        if prev and raw.strip() and (re.search(r"(?:\b(?:or|and|o|e)|,)$", prev) or raw.strip()[0].islower()):
            out[-1] = (f"{prev} {raw.strip()}", [*out[-1][1], raw])
        else:
            out.append((raw, [raw]))
    return out


# a lead-in that makes the wording after it conditional: 'For any toothpaste … the following labelling is obligatory',
# 'Per i dentifrici … è d'obbligo la seguente etichettatura'
_LEAD_IN = re.compile(
    r"^\W*(?:for(?: any| all)?|per(?: (?:i|gli|le|il|lo|la|qualsiasi|ogni|tutti i))?)\s+(.+?)"
    r"(?:,?\s*the following,? labelling is (?:obligatory|mandatory)"
    r"|,?\s*e d.obbligo (?:la seguente etichettatura|l.indicazione|l.avvertenza))"
)
# a heading that names products and ends with a colon ('For leave-on products designed for children under three years
# of age:', 'Per i prodotti per il viso contenenti …: da non usare …'): what follows it is the wording
_HEAD_IN = re.compile(
    r"^\W*(?:for(?: any| all)?|per(?: (?:i|gli|le|il|lo|la|qualsiasi|ogni|tutti i))?)\s+"
    r"([^:«»“”‘’\"]{0,200}?\b(?:products?|prodott\w*|toothpastes?|dentifric\w*|mouthwash\w*|collutori\w*|shampoos?)\b"
    r"[^:«»“”‘’\"]{0,200}?)\s*:"
)
_CHILDREN_LEAD = re.compile(
    r"\b(?:designed|intended|meant) for children under (\w+) years?(?: of age)?"
    r"|\bdestinat\w* (?:a|ai|per) bambini di eta inferiore (?:a|ai) (\w+) anni"
)
_NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "uno": 1, "due": 2, "tre": 3, "sei": 6}
_LEAD_PRODUCT_IT = [(re.compile(r"^dentifrici"), "toothpaste"), (re.compile(r"^collutori"), "mouthwash")]
# the Italian names of the product categories, as the preamble to Annexes II-VI defines them in both languages
# ('«prodotto da sciacquare» significa …' / '‘Rinse-off product’ means …'), read as the English the vocabulary knows
_LEAD_CATEGORY_IT = [
    (re.compile(r"^prodott\w* da non sciacquare"), "leave-on products"),
    (re.compile(r"^prodott\w* da sciacquare"), "rinse-off products"),
    (re.compile(r"^prodott\w* per (?:il )?viso"), "face products"),
    (re.compile(r"^prodott\w* per (?:le )?labbra"), "lip products"),
    (re.compile(r"^prodott\w* per (?:gli )?occhi"), "eye products"),
    (re.compile(r"^prodott\w* per (?:la )?pelle"), "skin products"),
    (re.compile(r"^prodott\w* per (?:i )?capelli"), "hair products"),
    (re.compile(r"^prodott\w* per (?:il )?cavo orale"), "oral products"),
    (re.compile(r"^prodott\w* per (?:le )?unghie"), "nail products"),
]
_LEAD_RANGE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(?:to|e|-|–)\s*(\d+(?:[.,]\d+)?)\s*%(?:,?\s*calcolat\w* come|\s*calculated as)?\s*(\w+)?"
)
_ADULT_ONLY = re.compile(
    r"adult use only|for adults? only|only for adults|solo (?:per )?adulti|soltanto da persone adulte|uso adulto"
    r"|contra-?indicated for children|controindicat\w* (?:per i|ai) bambini|not (?:to be used|for use) (?:by|for) children"
    r"|non (?:adatto|destinato|usare|utilizzare) (?:ai|per i) bambini"
)


def lead_in_scope(lead: str, product: pt.Product, g: IngredientResult, label: str) -> bool | None:
    """Does a warning's lead-in apply to this product? Its product type ('any toothpaste', 'any cosmetic product'), its
    concentration range ('0,1 to 0,15 % calculated as F': the ingredient converted with the factor of formulas.json),
    and 'unless already labelled as contra-indicated for children (e.g. "for adult use only")', read on the label."""
    t = fold(lead)
    what = re.split(r"\b(?:with|containing|in a concentration|unless|contenent\w*|con una|qualora)\b", t, maxsplit=1)[0].strip()
    child: bool | None = True
    kid = _CHILDREN_LEAD.search(what)
    if kid:
        # 'leave-on products designed for children under three years of age': the product's flag says whether it
        # might be used for children under 3; for an older age it settles only a 'yes'
        word = kid.group(1) or kid.group(2) or ""
        years = int(word) if word.isdigit() else _NUMBER_WORDS.get(word, 0)
        child = True if product.children_u3 else (False if 0 < years <= 3 else None)
        what = (what[: kid.start()] + what[kid.end() :]).strip()
    what = re.sub(r"^(?:i|gli|le|il|lo|la)\s+", "", what)
    if re.fullmatch(r"(?:cosmetic )?products?|prodott[oi] cosmetic[oi]|cosmetic products? .*|qualsiasi prodotto cosmetico", what):
        scope: bool | None = True
    else:
        it = next((term for rx, term in _LEAD_PRODUCT_IT if rx.search(what)), None)
        category = next((term for rx, term in _LEAD_CATEGORY_IT if rx.search(what)), what)
        scope = product.has(it) if it else pt.covers(category, product)
    if scope is False or child is False:
        return False
    if scope is True and child is None:
        scope = None
    if scope is True and re.search(r"\bcoated with\b|\brivestit\w* con\b", t):
        scope = None  # 'containing Titanium Dioxide (nano) coated with Alumina and …': the coating is not in the formula
    r = _LEAD_RANGE.search(t)
    if r:
        low = Decimal(r.group(1).replace(",", "."))
        species = r.group(3) or ""
        factor = (
            Decimal(1)
            if not species or same_species(species, g.name, g.texts, set())
            else CONVERSIONS.get((inci_key(g.name), inci_key(species)))
        )
        if factor is None:
            # no factor: the share of the species in the ingredient is below 1, so under the range as weighed is under it
            in_range: bool | None = False if g.hi < low else None
        else:
            in_range = True if g.lo * factor >= low else (False if g.hi * factor < low else None)
        if in_range is False:
            return False
        scope = None if None in (scope, in_range) else True
    if re.search(r"unless|qualora non", t) and _ADULT_ONLY.search(fold(label or "")):
        return False
    return scope


_HEADER = re.compile(
    r"^(?:to be printed on (?:the )?label|da (?:stampare|riportare|indicare) (?:sull.etichetta|in etichetta)|"
    r"testo (?:da|delle) [^:]{0,40})\s*:\s*",
    re.I,
)
# editorial text of the annex cells that is not part of the warning to print: headings, dates of application,
# lead-ins to the quoted wording, letter lists left inside a sentence
_EDITORIAL = re.compile(
    r"(?:(?:avvertenze\s+)?da\s+(?:stampare|riportare|indicare)\s+(?:sull['’]\s?etichetta|in\s+etichetta)"
    r"|(?:warnings?\s+)?to\s+be\s+printed\s+on\s+(?:the\s+)?label(?:ling)?"
    r"|modalit[àa]\s+d['’]\s?(?:impiego|uso)|conditions\s+of\s+use"
    r"|(?:a\s+decorrere\s+dal|as\s+from)\s+\d{1,2}\s+\w+\s+\d{4}\s*,?"
    r"|[èe]\s+d['’]obbligo\s+la\s+seguente\s+etichettatura|the\s+following,?\s+labelling\s+is\s+(?:obligatory|mandatory))"
    r"\s*:?",
    re.I,
)
_LETTER_LIST = re.compile(r"(?:^|(?<=\s))(?:\(?[a-z]\)(?:i{1,3}|iv|\((?:i{1,3}|iv)\))?\s*,?\s*)+(?=\s|$)")
_QUOTED = re.compile(r"[«“‘\"]([^«»“”‘’\"]{12,})[»”’\"]")
_RATIO = re.compile(r"^(?:the )?mixing ratio|^(?:il )?rapporto di miscelazione", re.I)
_STOP = {"the", "and", "for", "with", "this", "that", "are", "una", "uno", "per", "con", "del", "della", "dei", "degli",
         "delle", "dal", "dalla", "nel", "nella", "sul", "sulla", "che", "non", "gli", "le", "il", "lo", "la"}  # fmt: skip
WARNING_COVERAGE = 0.85  # share of a warning's words that must be on the label (wording differs across versions)


def clean_line(line: str) -> str:
    """A warning line without editorial text: 'Da stampare sull'etichetta:', 'A decorrere dal 3 marzo 2018',
    'Modalità d'impiego:', letter lists. A lead-in that introduces a quoted wording ('… è d'obbligo la seguente
    etichettatura: «Bambini fino a 6 anni …»') keeps only the quoted wording; a lead-in alone (ending in ':') is
    nothing to print."""
    t = " ".join(line.replace("►", " ").split())
    cut = last_colon_outside_quotes(t)
    if cut >= 0:
        # a lead-in up to the last colon outside quotes ('… (per esempio: «…»), è d'obbligo la seguente etichettatura:'):
        # what follows it is the wording; a quote inside the lead-in is only an example
        head, tail = t[: cut + 1], t[cut + 1 :].strip()
        if _EDITORIAL.search(head) or not tail or _QUOTED.search(head):
            t = tail
    quoted = _QUOTED.findall(t)
    outside = _QUOTED.sub(" ", t)
    if quoted and _EDITORIAL.search(outside):
        return " ".join(quoted)
    t = _EDITORIAL.sub(" ", t)
    t = _LETTER_LIST.sub(" ", t)
    t = " ".join(t.split())
    if t.endswith(":"):
        return ""
    return t


def last_colon_outside_quotes(t: str) -> int:
    depth, last = 0, -1
    for i, ch in enumerate(t):
        if ch in "«“":
            depth += 1
        elif ch in "»”" and depth:
            depth -= 1
        elif ch == ":" and depth == 0:
            last = i
    return last


def sentences(text: str) -> list[str]:
    t = clean_line(text)
    t = re.sub(r"^(?:\(?[a-z]\)\s*)+", "", t)
    t = _HEADER.sub("", t).strip(" ‘’'“”«»\"")
    parts = [p.strip(" .;‘’'“”«»\"") for p in re.split(r"(?<=[.;])\s+(?=[A-Z‘“«—])", t)]
    return [p for p in parts if len(p) >= 8 and not p.lower().startswith(("for (", "per a)", "per b)"))]


def _word_on_label(word: str, have: set[str]) -> bool:
    """A word of the warning is on the label, or a word one edit away from it (the official Italian text has typos,
    'occhie' for 'occhi'; labels have them too) when it is long enough not to be another word."""
    if word in have:
        return True
    if len(word) < 5 or word.isdigit():
        return False
    return any(h[:1] == word[:1] and abs(len(h) - len(word)) <= 1 and damerau(word, h, 2) <= 1 for h in have if len(h) >= 4)


def label_has(label: str, warning: str) -> bool:
    """Is the warning on the label? Exact words are not required: an official wording of another version or a
    translation differs in articles, quotes and punctuation, so 85 % of the warning's content words must be there.
    'The mixing ratio' is an instruction (print the ratio), satisfied by a ratio such as '1:1' or the words."""
    w = norm_quote(warning)
    if not w:
        return False
    if _RATIO.match(w):
        return bool(re.search(r"\d+\s*[:+]\s*\d+|mixing ratio|rapporto di miscelazione", norm_quote(label) + " " + label))
    words = {x for x in w.split() if (len(x) >= 3 or x.isdigit()) and x not in _STOP}
    if not words:
        return w in norm_quote(label)
    have = set(norm_quote(label).split())
    return sum(1 for x in words if _word_on_label(x, have)) / len(words) >= WARNING_COVERAGE


def split_warnings(text: str) -> list[str]:
    """A warning cell may hold several sentences that must all appear. Letter prefixes, markers, quotes, editorial
    headings ('To be printed on the label:', 'Da stampare sull'etichetta:') and lead-ins are removed."""
    return [w for w, _ in warning_items(text, [], None, None, None)]


def missing_warnings(warning: str, label: str) -> list[str]:
    return [w for w in split_warnings(warning) if not label_has(label, w)]


def parse_lines(text: str) -> list[Line]:
    """The editor's text: one line per ingredient or material, 'name ; percent ; function' (function optional).

    A name like 'RM-123' is a raw material of the catalogue. Blank lines and lines starting with '#' are skipped.
    """
    out: list[Line] = []
    for raw in text.splitlines()[:300]:
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        parts = [p.strip() for p in s.split(";")]
        name = parts[0][:200]
        pct = parse_percent(parts[1]) if len(parts) > 1 else None
        fn = parts[2][:40] if len(parts) > 2 else ""
        material = name.upper() if re.fullmatch(r"(?i)RM-\d{3}", name) else ""
        out.append(Line(name, pct, fn, "", material))
    return out


def iter_blocking(findings: Iterable[Finding]) -> list[Finding]:
    return [f for f in findings if f.cls in BLOCKING]
