# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""SYNTHETIC questions on the loaded sources, with the truth: the sources that answer, or none.

Four families, Italian and English, several wordings each:

* entry questions, generated from the loaded annexes: a substance named by its INCI name, its chemical name, its Italian
  name, its CAS number or the annex and entry number, asking a limit, the product types, a label warning, a date,
  whether it is allowed, or what the SCCS concluded. The truth is every current entry of that substance that holds the
  fact asked; when none holds it the question is silent (a near miss: the substance is there, the fact is not);
* questions on the articles and Annex I, written by hand in other words than the regulation's own;
* questions on substances the sources do not know (generated names and everyday ones), all silent;
* questions on topics the sources do not cover (other jurisdictions, fees, prices, salaries), all silent.

Every question carries ``split``: ``cal`` or ``test``, decided by a hash of its subject (an entry, a paragraph, a
substance, a topic), so that two wordings of one subject never sit on both sides. Thresholds are chosen on ``cal``;
results are reported on ``test``. Same author as the desk: circular (README), but the truth comes from the data's own
columns, never from the desk's answer.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
from pathlib import Path
from typing import Any

from pifdesk.store import Store
from pifdesk.textnorm import fold

SEED = 4

# ── the truth: which facts an entry holds ────────────────────────────────────────────────────────────────────────────

DELETED = re.compile(r"\b(?:moved or deleted|spostato o rimosso|deleted)\b", re.I)
_YEAR = re.compile(r"\b(?:19|20)\d\d\b")
_ACT = re.compile(r"\b(?:Directive|Regulation|direttiva|regolamento)\b", re.I)


def _flat(v: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for x in v or []:
        out.extend(_flat(x) if isinstance(x, list) else [x])
    return out


def entry_facts(annex: str, data: dict[str, Any]) -> set[str]:
    """The kinds of fact an annex entry states, read from its columns (not from any answer)."""
    conds = data.get("conditions") or []
    facts = {"status"}
    if annex == "II" or any(str(c.get("max_text") or "").strip() for c in conds):
        facts.add("limit")
    if any(str(c.get("warning") or "").strip() for c in conds):
        facts.add("warning")
    if any(str(c.get("product_type") or "").strip() for c in conds):
        facts.add("product_type")
    notes = _flat(data.get("notes")) + [n for c in conds for n in _flat(c.get("notes"))]
    texts = [str(n.get("text") or "") for n in notes] + [str(c.get(k) or "") for c in conds for k in ("other", "warning")]
    if data.get("applies") or any(_YEAR.search(t) and not _ACT.search(t) for t in texts):
        facts.add("date")
    return facts


# ── templates ────────────────────────────────────────────────────────────────────────────────────────────────────────

TEMPLATES: dict[str, list[tuple[str, str]]] = {
    "limit": [
        ("it", "Qual è la concentrazione massima di {n}?"),
        ("it", "Fino a che percentuale posso usare {n} in un cosmetico?"),
        ("it", "Che limite c'è per {n}?"),
        ("it", "Quanto {n} può contenere al massimo un prodotto cosmetico?"),
        ("it", "Concentrazione massima consentita per {n}"),
        ("en", "What is the maximum concentration of {n}?"),
        ("en", "How much {n} is allowed in a cosmetic product?"),
        ("en", "What's the limit for {n}?"),
        ("en", "Max level of {n} in cosmetics?"),
    ],
    "warning": [
        ("it", "Quali avvertenze vanno in etichetta per {n}?"),
        ("it", "Cosa devo scrivere in etichetta se il prodotto contiene {n}?"),
        ("it", "Avvertenze obbligatorie per {n}"),
        ("en", "Which warnings must be printed on the label for {n}?"),
        ("en", "What label warning does {n} require?"),
        ("en", "Does {n} need a warning on the label, and which one?"),
    ],
    "product_type": [
        ("it", "In quali prodotti si può usare {n}?"),
        ("it", "Per quali tipi di prodotto è ammesso {n}?"),
        ("en", "In which products may {n} be used?"),
        ("en", "What product types is {n} allowed in?"),
    ],
    "date": [
        ("it", "Da quando si applica la restrizione su {n}?"),
        ("it", "Da quale data i prodotti con {n} devono essere conformi?"),
        ("en", "From what date does the restriction on {n} apply?"),
        ("en", "When do products containing {n} have to comply?"),
    ],
    "status": [
        ("it", "{n} è vietato nei cosmetici?"),
        ("it", "Si può usare {n} in un cosmetico?"),
        ("en", "Is {n} banned in cosmetics?"),
        ("en", "Can {n} be used in cosmetic products?"),
    ],
    "opinion": [
        ("en", "What NOAEL did the SCCS use for {n}?"),
        ("it", "Cosa conclude il parere SCCS su {n}?"),
        ("en", "Which margin of safety did the SCCS calculate for {n}?"),
    ],
}
# the annex a function word points to, as a person adds it ('as a preservative')
HINTS = {
    "V": [("it", " come conservante"), ("en", " as a preservative")],
    "VI": [("it", " come filtro UV"), ("en", " as a UV filter")],
    "IV": [("it", " come colorante"), ("en", " as a colorant")],
}
ENTRY_REF = [("it", "la voce {r} dell'allegato {a}"), ("it", "la sostanza della voce {r} dell'allegato {a}"),
             ("en", "Annex {a} entry {r}"), ("en", "entry {a}/{r}"), ("it", "{a}/{r}")]  # fmt: skip


def _split(subject: str) -> str:
    return "cal" if int(hashlib.sha256(subject.encode()).hexdigest(), 16) % 2 == 0 else "test"


class Truth:
    """Entries, their facts and the ingredients behind each name, read once from the store."""

    def __init__(self, store: Store) -> None:
        self.store = store
        self.entries: dict[str, tuple[str, dict[str, Any]]] = {}
        for r in store.q(
            "SELECT e.annex, e.ref, ev.data FROM entry e JOIN entry_version ev ON ev.entry_id = e.id"
            " WHERE ev.valid_to IS NULL ORDER BY e.annex, e.ref"
        ):
            self.entries[f"{r['annex']}/{r['ref']}"] = (r["annex"], json.loads(r["data"]))
        self.facts = {k: entry_facts(a, d) for k, (a, d) in self.entries.items()}
        self.entries_of: dict[int, set[str]] = {}
        for r in store.q(
            "SELECT ie.ingredient_id, e.annex || '/' || e.ref AS k FROM ingredient_entry ie JOIN entry e ON e.id = ie.entry_id"
        ):
            if r["k"] in self.entries:
                self.entries_of.setdefault(r["ingredient_id"], set()).add(r["k"])
        self.by_key: dict[str, set[int]] = {}
        for r in store.q("SELECT ingredient_id, kind, key FROM ident WHERE kind IN ('inci', 'chem', 'it', 'synonym', 'cas')"):
            self.by_key.setdefault(r["key"], set()).add(r["ingredient_id"])
        self.opinion_of: dict[int, str] = {r["ingredient_id"]: r["opinion"] for r in store.q("SELECT * FROM ingredient_opinion")}
        self.sccs = {r["opinion"]: r["pid"].split("§")[0] for r in store.q("SELECT opinion, pid FROM sccs")}
        self.ingredients_of_entry: dict[str, set[int]] = {}
        for i, ks in self.entries_of.items():
            for k in ks:
                self.ingredients_of_entry.setdefault(k, set()).add(i)

    def key(self, name: str) -> str:
        from pifdesk.textnorm import inci_key

        return inci_key(name)

    def expect(self, ingredients: set[int], fact: str, annex: str = "") -> list[str]:
        if fact == "opinion":
            return sorted({self.opinion_of[i] for i in ingredients if i in self.opinion_of})
        keys = {k for i in ingredients for k in self.entries_of.get(i, set())}
        if annex:
            keys = {k for k in keys if k.split("/")[0] == annex}
        return sorted(k for k in keys if fact in self.facts[k])


def _names(annex: str, ref: str, data: dict[str, Any]) -> list[tuple[str, str]]:
    """(form, name) a person may use for an entry's substance."""
    out: list[tuple[str, str]] = []
    if DELETED.search(str(data.get("chemical_name") or "")):
        return out  # a deleted entry: its name cell is not a substance
    inci = str(data.get("inci") or "").split(";")[0].strip()
    if inci:
        # a colour index number is written 'CI 18690' on labels
        out.append(("inci", "CI " + inci if inci.isdigit() else inci))
    for form, key in (("chem", "chemical_name"), ("it", "chemical_name_it")):
        v = str(data.get(key) or "").split(";")[0].strip()
        if v and len(v) <= 50 and all(v.lower() != n.lower() for _f, n in out):
            out.append((form, v))
    if data.get("cas"):
        out.append(("cas", str(data["cas"][0])))
    return out


def entry_questions(t: Truth, rng: random.Random, per_annex: dict[str, int]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    by_annex: dict[str, list[str]] = {}
    for k, (a, _d) in t.entries.items():
        by_annex.setdefault(a, []).append(k)
    for annex, n in per_annex.items():
        keys = sorted(k for k in by_annex.get(annex, []) if not DELETED.search(str(t.entries[k][1].get("chemical_name") or "")))
        for k in rng.sample(keys, min(n, len(keys))):
            _a, data = t.entries[k]
            ref = k.split("/", 1)[1]
            names = _names(annex, ref, data)
            facts = sorted(t.facts[k] - {"status"}) or ["status"]
            asked = rng.sample(facts, min(2, len(facts)))
            if rng.random() < 0.3:
                asked.append("status")
            for fact in asked:
                lang_pick = rng.choice(["it", "en"])
                if names and rng.random() < 0.8:
                    form, name = rng.choice(names)
                    ingredients = t.by_key.get(t.key(name), set()) or t.ingredients_of_entry.get(k, set())
                    hint = ""
                    if annex in HINTS and fact in ("limit", "product_type") and rng.random() < 0.4:
                        hint = next(h for lang, h in HINTS[annex] if lang == lang_pick)
                    expect = t.expect(ingredients, fact, annex if hint else "")
                else:
                    form = "entry"
                    _lang_ref, pattern = rng.choice([x for x in ENTRY_REF if x[0] == lang_pick] or ENTRY_REF)
                    name = pattern.format(a=annex, r=ref)
                    hint = ""
                    expect = [k] if fact in t.facts[k] else []
                tmpl = rng.choice([x for x in TEMPLATES[fact] if x[0] == lang_pick] or TEMPLATES[fact])[1]
                q = tmpl.format(n=name) + hint if not hint else tmpl.format(n=name).rstrip("?") + hint + "?"
                q = q[0].upper() + q[1:]
                out.append({"question": q, "expect": expect, "family": "entry", "fact": fact, "form": form,
                            "subject": k, "split": _split(k)})  # fmt: skip
    return out


def near_miss_questions(t: Truth, rng: random.Random, n: int) -> list[dict[str, Any]]:
    """The substance is in the sources, the fact asked is not (no warning, no limit, no date, no SCCS opinion)."""
    out: list[dict[str, Any]] = []
    pool: list[tuple[str, str, str, set[int]]] = []
    for k, (annex, data) in t.entries.items():
        ref = k.split("/", 1)[1]
        for form, name in _names(annex, ref, data):
            if form == "cas":
                continue
            ingredients = t.by_key.get(t.key(name), set())
            if not ingredients:
                continue
            for fact in ("warning", "limit", "date", "opinion", "product_type"):
                if fact == "product_type" and annex == "II":
                    continue  # 'in which products may a banned substance be used': the ban answers it
                if not t.expect(ingredients, fact):
                    pool.append((k, name, fact, ingredients))
            break
    for k, name, fact, _ing in rng.sample(pool, min(n, len(pool))):
        _lang, tmpl = rng.choice(TEMPLATES[fact])
        q = tmpl.format(n=name)
        out.append({"question": q[0].upper() + q[1:], "expect": [], "family": "near_miss", "fact": fact, "form": "name",
                    "subject": k, "split": _split(k)})  # fmt: skip
    return out


def opinion_questions(t: Truth) -> list[dict[str, Any]]:
    """Questions on the SCCS opinions the slice holds (one substance today)."""
    out = []
    for i, op in sorted(t.opinion_of.items()):
        names = [
            r["value"]
            for r in t.store.q(
                "SELECT DISTINCT value FROM ident WHERE ingredient_id = ? AND kind IN ('inci', 'it', 'synonym')", (i,)
            )
        ]
        for j, (_lang, tmpl) in enumerate(TEMPLATES["opinion"]):
            name = names[j % len(names)] if names else op
            out.append({"question": tmpl.format(n=name), "expect": [op], "family": "entry", "fact": "opinion", "form": "name",
                        "subject": op, "split": _split(op)})  # fmt: skip
    return out


# ── substances the sources do not know ───────────────────────────────────────────────────────────────────────────────

EVERYDAY = ["caffeina", "caffeine", "bakuchiol", "niacinamide", "acido ialuronico", "hyaluronic acid", "squalano",
            "squalane", "ceramide NP", "allantoina", "allantoin", "burro di karité", "shea butter", "aloe vera",
            "centella asiatica", "collagene", "collagen", "olio di argan", "argan oil", "pantenolo", "panthenol",
            "estratto di camomilla", "chamomile extract", "madecassoside", "acido azelaico", "azelaic acid"]  # fmt: skip
INVENTED = ["Lumiderm X3", "estratto di radice lunare", "Aquaflorine", "Polvere di Corallo Rosa", "Velutina 7",
            "Peptide Lucente 9", "Nebulina", "Cristallo di Mare Blu"]  # fmt: skip


def absent_questions(t: Truth, corpus: set[str], rng: random.Random) -> list[dict[str, Any]]:
    out = []
    for name in EVERYDAY + INVENTED:
        if t.by_key.get(t.key(name)):
            continue  # the data knows it: not absent
        if all(len(w) < 5 or w in corpus for w in re.findall(r"[a-z]+", fold(name))):
            continue  # every word of it is in the sources: not a clean absence
        fact = rng.choice(["limit", "warning", "status", "limit"])
        _lang, tmpl = rng.choice(TEMPLATES[fact])
        q = tmpl.format(n=name)
        out.append({"question": q[0].upper() + q[1:], "expect": [], "family": "absent_substance", "fact": fact,
                    "form": "name", "subject": "absent:" + name, "split": _split("absent:" + name)})  # fmt: skip
    return out


# ── articles and Annex I, by hand, in other words than the regulation's ─────────────────────────────────────────────

ARTICLES: list[tuple[str, list[str]]] = [
    ("Per quanti anni va tenuto il PIF dopo l'ultima immissione sul mercato?", ["art11.1"]),
    ("How long must the product information file be kept?", ["art11.1"]),
    ("Per quanto tempo bisogna conservare la documentazione del prodotto dopo l'ultimo lotto?", ["art11.1"]),
    ("Che cosa deve esserci dentro il PIF?", ["art11.2"]),
    ("What must the product information file include?", ["art11.2"]),
    ("Il fascicolo del prodotto deve contenere la prova dell'effetto vantato?", ["art11.2"]),
    ("In che lingua deve essere disponibile la documentazione informativa per le autorità?", ["art11.3"]),
    ("Where must the responsible person keep the PIF available to the authorities?", ["art11.3"]),
    ("Chi è il responsabile della valutazione della sicurezza prima di mettere in vendita un cosmetico?", ["art10.1"]),
    ("Who has to make sure a safety assessment is done before a cosmetic is placed on the market?", ["art10.1"]),
    ("Che titolo di studio serve al valutatore della sicurezza?", ["art10.2"]),
    ("What qualifications must the safety assessor hold?", ["art10.2"]),
    ("Una laurea in farmacia basta per fare la valutazione della sicurezza?", ["art10.2"]),
    ("Gli studi non clinici devono seguire la buona pratica di laboratorio?", ["art10.3"]),
    ("Must non-clinical safety studies follow good laboratory practice?", ["art10.3"]),
    ("Quando un cosmetico è considerato sicuro?", ["art3"]),
    ("Under which conditions of use must a cosmetic product be safe?", ["art3"]),
    ("Le avvertenze in etichetta esonerano dagli altri obblighi del regolamento?", ["art3"]),
    ("Cosa si intende per prodotto cosmetico?", ["art2.1"]),
    ("What is the definition of a cosmetic product?", ["art2.1"]),
    ("Un prodotto da ingerire può essere un cosmetico?", ["art2.2"]),
    ("Is a product meant to be injected a cosmetic?", ["art2.2"]),
    ("Can the Commission decide whether a product falls within the definition of cosmetic product?", ["art2.4"]),
    ("Quali sostanze non possono essere contenute nei cosmetici secondo l'articolo 14?", ["art14.1"]),
    ("Which substances listed in the annexes must cosmetics not contain?", ["art14.1"]),
    ("I coloranti per capelli devono essere elencati nell'allegato IV?", ["art14.2"]),
    ("Si possono usare sostanze CMR di categoria 2?", ["art15.1"]),
    ("Can a category 2 CMR substance be used if the SCCS found it safe?", ["art15.1"]),
    ("A quali condizioni una sostanza CMR 1A o 1B può essere usata in via eccezionale?", ["art15.2"]),
    ("Under which conditions may CMR 1A or 1B substances be used by way of exception?", ["art15.2"]),
    ("Cosa prevede il regolamento per gli interferenti endocrini?", ["art15.4"]),
    ("Sono ammesse tracce non intenzionali di una sostanza vietata?", ["art17"]),
    ("Is the unintended presence of a small amount of a banned substance allowed?", ["art17"]),
    ("Si può vendere un cosmetico la cui formulazione finale è stata testata sugli animali?", ["art18.1"]),
    ("Is it allowed to market cosmetics whose ingredients were tested on animals?", ["art18.1"]),
    ("Che cosa si intende per prodotto cosmetico finito ai fini della sperimentazione animale?", ["art18.3"]),
    ("Quali informazioni devono comparire sul contenitore e sull'imballaggio?", ["art19.1"]),
    ("What information must the container and packaging of a cosmetic bear?", ["art19.1"]),
    ("Va indicato il paese di origine per i cosmetici importati?", ["art19.1"]),
    ("Se le avvertenze non entrano in etichetta, dove si possono riportare?", ["art19.2"]),
    ("Where can the ingredient list go if it cannot fit on the label?", ["art19.2"]),
    ("Per il sapone e le perle da bagno, dove va messo l'elenco degli ingredienti?", ["art19.3"]),
    ("For soap and bath balls, where must the list of ingredients appear?", ["art19.3"]),
    ("Chi stabilisce le regole per i cosmetici non preconfezionati?", ["art19.4"]),
    ("Chi decide la lingua delle informazioni in etichetta?", ["art19.5"]),
    ("Which language must the label information be in?", ["art19.5"]),
    ("Con quale nome vanno indicati gli ingredienti in etichetta?", ["art19.6"]),
    ("What name must be used for the ingredients on the label?", ["art19.6"]),
    ("Si può far credere che il prodotto abbia funzioni che non ha?", ["art20.1"]),
    ("Can the labelling imply characteristics the product does not have?", ["art20.1"]),
    ("Quando si può scrivere che il prodotto non è stato testato sugli animali?", ["art20.3"]),
    ("When may a cosmetic claim that no animal tests were carried out?", ["art20.3"]),
    ("Chi deve notificare gli effetti indesiderabili gravi e a chi?", ["art23.1"]),
    ("Who must report serious undesirable effects, and to whom?", ["art23.1"]),
    ("Cosa fa l'autorità quando riceve una segnalazione di effetti gravi dalla persona responsabile?", ["art23.2"]),
    ("Cosa deve contenere la parte sulla composizione quantitativa e qualitativa della relazione?", ["annexI.A.1"]),
    ("What must the safety report say about the stability of the product?", ["annexI.A.2"]),
    ("Per quali prodotti bisogna fare particolare attenzione alla qualità microbiologica?", ["annexI.A.3"]),
    ("Which products need special attention to microbiological quality?", ["annexI.A.3"]),
    ("Cosa va documentato sulle impurezze e sul materiale d'imballaggio?", ["annexI.A.4"]),
    ("What must the safety report say about traces of prohibited substances and packaging material?", ["annexI.A.4"]),
    ("Quali dati sull'esposizione servono: sede, superficie, quantità applicata?", ["annexI.A.6"]),
    ("What exposure data are needed, such as site and amount applied?", ["annexI.A.6"]),
    ("Cosa deve contenere il profilo tossicologico delle sostanze?", ["annexI.A.8"]),
    ("What should the toxicological profile of the substances cover?", ["annexI.A.8"]),
    ("Quali dati sugli effetti indesiderabili vanno inclusi nella relazione?", ["annexI.A.9"]),
    ("Cosa deve dichiarare la conclusione della parte B?", ["annexI.B.1"]),
    ("What does the assessment conclusion in part B state?", ["annexI.B.1"]),
    ("La relazione deve giustificare le avvertenze da riportare in etichetta?", ["annexI.B.2"]),
    ("Su cosa deve basarsi la motivazione scientifica della parte B?", ["annexI.B.3"]),
    ("Who signs part B and what proof of qualification is needed?", ["annexI.B.4"]),
    ("Chi firma la parte B della relazione sulla sicurezza?", ["annexI.B.4"]),
    ("Cosa si intende per prodotto da sciacquare?", ["pre.a"]),
    ("What is a rinse-off product?", ["pre.a"]),
    ("Che cos'è un prodotto che non si risciacqua?", ["pre.b"]),
    ("What is meant by a leave-on product?", ["pre.b"]),
    ("Le ciglia rientrano nei prodotti per capelli?", ["pre.c"]),
    ("What counts as an oral product?", ["pre.h"]),
    ("Quali mucose comprende la definizione di prodotto da applicare sulle membrane mucose?", ["pre.i"]),
    ("What is an eye product?", ["pre.j"]),
    ("Che cosa si intende per uso professionale?", ["pre.k"]),
    ("Do the substances in Annexes III to VI cover nanomaterials?", ["pre.3"]),
    ("Gli allegati da III a VI comprendono anche i nanomateriali?", ["pre.3"]),
    ("Which identifiers are used to identify substances in the annexes, like CAS and EC numbers?", ["pre.2"]),
]

# ── topics the sources do not cover ──────────────────────────────────────────────────────────────────────────────────

TOPICS = [
    "Qual è il prezzo medio di una crema viso in Francia?",
    "How much does it cost to notify a product in the CPNP?",
    "Quante persone servono per aprire un laboratorio cosmetico?",
    "Qual è lo stipendio di un safety assessor in Germania?",
    "What are the cosmetic labelling rules in Japan?",
    "In Corea i cosmetici devono essere registrati prima della vendita?",
    "Does Health Canada require a cosmetic notification form?",
    "Quale aliquota IVA si applica ai profumi in Italia?",
    "Qual è il numero di telefono del Ministero della Salute per i cosmetici?",
    "What does the ASEAN Cosmetic Directive say about preservatives?",
    "Come si ottiene la certificazione Ecocert per un cosmetico biologico?",
    "Which ISO standard covers cosmetic stability testing at 40 degrees?",
    "A quale temperatura va fatto il challenge test?",
    "Quanto dura in media una crema aperta in bagno?",
    "What is the shelf life of mascara according to dermatologists?",
    "Qual è la quota di mercato dei cosmetici naturali in Italia?",
    "How do I register a trademark for a cosmetic brand?",
    "Quali sono i requisiti per vendere cosmetici su Amazon?",
    "What does the FDA MoCRA require from cosmetic manufacturers?",
    "In Brasile serve l'autorizzazione ANVISA per i cosmetici?",
    "Qual è il miglior conservante naturale per una crema fatta in casa?",
    "Che orario hanno gli uffici dell'autorità competente?",
    "How many cosmetic products were notified in the EU last year?",
    "Cosa prevede la legge svizzera sui cosmetici?",
    "Quali sono le sanzioni penali in Spagna per un cosmetico non conforme?",
    "What is the customs tariff code for shampoo?",
    "Serve un'assicurazione per vendere cosmetici fatti a mano?",
    "Quale software usano i valutatori per calcolare il MoS?",
]


# ── round 5: one paragraph among its siblings, the purpose of a provision, and what an article does not say ─────────
# Paragraph questions name the content of one paragraph only (its sibling paragraphs share the article's heading and
# most of its words); purpose questions ask why or to what end; the silent ones ask an article for a figure or a fact
# it does not give (a number of days, years of experience, a fine), so the honest answer is a refusal.

PARAGRAPHS: list[tuple[str, list[str]]] = [
    ("A che scopo la persona responsabile deve far eseguire la valutazione della sicurezza?", ["art10.1"]),
    ("What is the purpose of the safety assessment done before a cosmetic is placed on the market?", ["art10.1"]),
    ("Su quali informazioni si basa la valutazione della sicurezza e quale relazione ne risulta?", ["art10.1"]),
    ("Gli studi non clinici di quale periodo devono rispettare la buona pratica di laboratorio?", ["art10.3"]),
    ("Non-clinical studies carried out after which date must comply with good laboratory practice?", ["art10.3"]),
    ("Chi deve tenere un fascicolo informativo quando un cosmetico viene messo in commercio?", ["art11.1"]),
    ("In che formato si può tenere la documentazione informativa sul prodotto?", ["art11.3"]),
    ("In what format may the product information file be kept, and at which address?", ["art11.3"]),
    ("Le regole sul fascicolo valgono anche per i prodotti notificati con la direttiva 76/768/CEE?", ["art11.4"]),
    ("Do the product information file rules also cover products notified under Directive 76/768/EEC?", ["art11.4"]),
    ("Chi adegua la definizione di nanomateriale al progresso tecnico e scientifico?", ["art2.3"]),
    ("Who adapts the definition of nanomaterial to scientific progress?", ["art2.3"]),
    ("Qual era lo scopo delle linee guida sulle stime di esposizione complessiva alle sostanze CMR?", ["art15.3"]),
    ("Why was guidance on overall exposure estimates for CMR substances to be developed?", ["art15.3"]),
    (
        "Entro quale data al più tardi la Commissione doveva riesaminare il regolamento per gli interferenti endocrini?",
        ["art15.4"],
    ),
    ("Chi ha fissato i calendari per eliminare gradualmente i test sugli animali?", ["art18.2"]),
    ("Who set the timetables for phasing out the animal tests?", ["art18.2"]),
    ("Who lays down the labelling rules for products packaged at the point of sale at the buyer's request?", ["art19.4"]),
    ("Chi adotta l'elenco dei criteri comuni per le dichiarazioni sui cosmetici?", ["art20.2"]),
    ("Who adopts the list of common criteria for claims on cosmetic products?", ["art20.2"]),
    ("What does the authority do after the responsible person reports a serious undesirable effect?", ["art23.2"]),
    ("Cosa fa l'autorità competente quando la segnalazione di un effetto grave arriva da un distributore?", ["art23.3"]),
    ("What happens when a distributor reports a serious undesirable effect to the authority?", ["art23.3"]),
    ("Cosa succede se un effetto indesiderabile grave è segnalato da un medico o da un consumatore?", ["art23.4"]),
    ("What happens when an end user or a health professional reports a serious undesirable effect?", ["art23.4"]),
    ("Per quali scopi le autorità possono usare le informazioni sugli effetti indesiderabili gravi?", ["art23.5"]),
    ("Why may competent authorities use the information on serious undesirable effects?", ["art23.5"]),
    ("La relazione deve descrivere l'uso normale e ragionevolmente prevedibile del prodotto?", ["annexI.A.5"]),
    ("Must the safety report justify the reasonably foreseeable use in the light of the warnings?", ["annexI.A.5"]),
    ("Si possono includere nella relazione studi su volontari umani?", ["annexI.A.10"]),
    ("Can existing studies from human volunteers be part of the safety report?", ["annexI.A.10"]),
    ("Cosa si intende per prodotto per le labbra?", ["pre.e"]),
    ("What is meant by a lip product?", ["pre.e"]),
    ("Cosa si intende per prodotto per il viso?", ["pre.f"]),
    ("What is a skin product?", ["pre.d"]),
    ("Che cos'è un prodotto per le unghie?", ["pre.g"]),
    ("What is a nail product?", ["pre.g"]),
    ("What is a hair product, and does it include eyelashes?", ["pre.c"]),
    ("Cosa si intende per prodotto orale?", ["pre.h"]),
    ("What is meant by a mucous membrane product?", ["pre.i"]),
    ("Che cos'è un prodotto per gli occhi?", ["pre.j"]),
    ("What does professional use mean in the annexes?", ["pre.k"]),
    ("Perché negli allegati si usano descrittori come i numeri CAS e CE?", ["pre.2"]),
    ("Why are descriptors such as CAS and EC numbers used in the annexes?", ["pre.2"]),
    ("Una voce dell'allegato V vale anche per la forma nano della sostanza?", ["pre.3"]),
]

ARTICLE_SILENT = [
    "Entro quanti giorni bisogna notificare un effetto indesiderabile grave?",
    "How many days does the responsible person have to report a serious undesirable effect?",
    "Entro quanti giorni l'autorità deve trasmettere la segnalazione agli altri Stati membri?",
    "Within how many days must the competent authority forward a report to the other Member States?",
    "Quanti anni di esperienza deve avere il valutatore della sicurezza?",
    "How many years of professional experience must the safety assessor have?",
    "Per quanti anni va conservato un campione di ogni lotto prodotto?",
    "Quale multa si paga se l'etichetta non riporta il numero di lotto?",
    "What is the minimum font size of the ingredient list on the label?",
    "Quanto costa far firmare la relazione sulla sicurezza a un valutatore?",
    "How many animal tests per year are allowed for a new ingredient?",
    "Quante pagine deve avere al massimo la relazione sulla sicurezza?",
]


def generate(store: Store, corpus: set[str], seed: int = SEED) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    t = Truth(store)
    qs = entry_questions(t, rng, {"II": 22, "III": 55, "IV": 22, "V": 25, "VI": 18})
    qs += opinion_questions(t)
    qs += near_miss_questions(t, rng, 45)
    qs += absent_questions(t, corpus, rng)
    for q, expect in ARTICLES:
        subject = expect[0].split(".")[0] if expect[0].startswith("art") else expect[0]
        qs.append({"question": q, "expect": expect, "family": "article", "fact": "", "form": "", "subject": subject,
                   "split": _split(subject)})  # fmt: skip
    for i, q in enumerate(TOPICS):
        qs.append({"question": q, "expect": [], "family": "absent_topic", "fact": "", "form": "", "subject": f"topic:{i}",
                   "split": _split(f"topic:{i}")})  # fmt: skip
    for q, expect in PARAGRAPHS:
        subject = expect[0].split(".")[0] if expect[0].startswith("art") else expect[0]
        qs.append({"question": q, "expect": expect, "family": "paragraph", "fact": "", "form": "", "subject": subject,
                   "split": _split(subject)})  # fmt: skip
    for i, q in enumerate(ARTICLE_SILENT):
        qs.append({"question": q, "expect": [], "family": "article_silent", "fact": "", "form": "",
                   "subject": f"silent:{i}", "split": _split(f"silent:{i}")})  # fmt: skip
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for item in qs:
        if fold(item["question"]) in seen:
            continue
        seen.add(fold(item["question"]))
        out.append({"id": f"g{len(out) + 1:03d}", **item})
    return out


def main() -> None:  # pragma: no cover - a thin CLI over generate()
    ap = argparse.ArgumentParser(description="Write the generated question set (evals/dev/qa-generated.json).")
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    from pifdesk.desk import Desk

    desk = Desk()
    qs = generate(desk.store, desk.corpus_words(), a.seed)
    a.out.write_text(json.dumps(qs, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":  # pragma: no cover
    main()
