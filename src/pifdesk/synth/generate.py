# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""SYNTHETIC finished products with injected faults and their truth.

The generator and the checker are written by the same author: a dev set built this way can only show that the checker
finds what its author thought of. It is a regression net, not a measure of real-world accuracy (README, "Limits").

    python -m pifdesk.synth.generate --seed 20261202 --n 60 --out evals/dev/products.json
"""

from __future__ import annotations

import argparse
import json
import random
from dataclasses import asdict, dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

from pifdesk.synth.world import KIND_OF_TEMPLATE, RAW_MATERIALS, TEMPLATES

CENT = Decimal("0.01")
CLOSER = {"nail_gel": "Isododecane", "lipstick": "Ricinus Communis Seed Oil"}
CHILD_WARNING = "Da non usare per i bambini al di sotto di 3 anni"
FLUORIDE_WARNING = (
    "Contiene fluoruro di sodio.\nBambini fino a 6 anni: utilizzare una piccola quantità di dentifricio sotto la supervisione"
    " di un adulto per ridurre al minimo l’ingerimento. In caso di assunzione di fluoruro da altre fonti consultare il dentista"
    " o il medico."
)
# equivalent official wordings: the Italian, the English, the Italian with quotes and an article dropped
CHILD_WARNINGS = [
    CHILD_WARNING,
    "Not to be used for children under 3 years of age.",
    "«Da non usare per bambini al di sotto dei 3 anni»",
]
TEMPLATE_WARNINGS = {"nail_gel": ["Solo per uso professionale.", "Può causare una reazione allergica."]}
NAMES = {
    "shampoo": "Shampoo", "shower_gel": "Doccia crema", "face_cream": "Crema viso", "body_lotion": "Lozione corpo",
    "sunscreen": "Latte solare SPF 30", "toothpaste": "Dentifricio", "lipstick": "Rossetto", "nail_gel": "Gel unghie UV",
    "body_lotion_baby": "Lozione corpo bimbi",
}  # fmt: skip
ADJECTIVES = ["Aurora", "Brezza", "Corallo", "Duna", "Estate", "Fiordo", "Giada", "Iris", "Lago", "Menta", "Neve", "Oliva",
              "Perla", "Quarzo", "Rugiada", "Salvia", "Tiglio", "Vela", "Zefiro", "Ambra"]  # fmt: skip


@dataclass
class SynthProduct:
    code: str
    name: str
    template: str
    kind: str
    children_u3: bool
    spray: bool
    professional: bool
    date: str
    lines: list[dict[str, str]]
    label_it: str
    inci_label: str
    truth: list[dict[str, str]] = field(default_factory=list)
    faults: list[str] = field(default_factory=list)
    true_pct: dict[str, str] = field(default_factory=dict)  # ingredient -> concentration used to write the label
    unlisted: list[str] = field(default_factory=list)  # names the product note must list as not checked


def q(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


def add(p: SynthProduct, name: str, pct: str, fn: str = "") -> None:
    p.lines.insert(len(p.lines), {"text": name, "pct": pct, "function": fn})


FAULTS: dict[str, tuple[tuple[str, ...], str]] = {
    # name: (templates it fits, class it should produce)
    "prohibited_zinc_pyrithione": (("shampoo",), "prohibited"),
    "prohibited_tpo": (("nail_gel",), "prohibited"),
    "prohibited_isobutylparaben": (("face_cream", "body_lotion"), "prohibited"),
    "prohibited_4mbc": (("sunscreen",), "prohibited"),
    "over_phenoxyethanol": (("shampoo", "shower_gel", "face_cream", "body_lotion", "sunscreen"), "over_limit"),
    "over_salicylic": (("face_cream",), "over_limit"),
    "over_benzyl_alcohol": (("face_cream", "body_lotion"), "over_limit"),
    "over_homosalate": (("sunscreen",), "over_limit"),
    "over_sodium_benzoate": (("face_cream", "body_lotion"), "over_limit"),
    "warning_salicylic": (("shampoo",), "missing_warning"),  # a shampoo for children under 3: the footnote scope applies
    "warning_fluoride": (("toothpaste",), "missing_warning"),
    "warning_allergen": (("face_cream", "body_lotion", "shower_gel"), "missing_warning"),
    "condition_children": (("body_lotion_baby",), "condition"),
    "condition_oral": (("toothpaste",), "condition"),
    "condition_spray": (("body_lotion",), "condition"),  # not sunscreen: VI/3 excludes homosalate from sprays too
    "unknown_range": (("shampoo", "shower_gel", "face_cream", "body_lotion"), "unknown"),
    "plain_unlisted": (("face_cream", "body_lotion", "shampoo", "lipstick", "shower_gel", "toothpaste", "sunscreen"), ""),
    "unknown_typo": (("face_cream", "body_lotion", "shower_gel"), "unknown"),
    "unknown_function": (("face_cream", "body_lotion"), "unknown"),
    "formula_sum": (("shampoo", "face_cream", "lipstick", "toothpaste", "sunscreen"), "formula_sum"),
    "clean_fluoride": (("toothpaste",), ""),
    "clean_salicylic_warning": (("shampoo",), ""),
    "clean_fragrance_listed": (("face_cream", "body_lotion", "shower_gel"), ""),
}


UNLISTED = [
    "Disodium EDTA", "Sodium Citrate", "Caprylyl Glycol", "Tocopheryl Acetate", "Cetyl Alcohol", "Lactic Acid",
    "Sodium Hyaluronate", "Estratto di Radice Lunare", "Olio di Stella Marina Blu",
]  # fmt: skip


def apply_fault(p: SynthProduct, fault: str, rng: random.Random) -> None:
    truth = p.truth
    warnings: list[str] = []
    if fault == "prohibited_zinc_pyrithione":
        add(p, "RM-107", "1", "")
        truth.append({"cls": "prohibited", "text": "Zinc Pyrithione"})
    elif fault == "prohibited_tpo":
        add(p, "RM-108", "3", "")
        truth.append({"cls": "prohibited", "text": "Trimethylbenzoyl Diphenylphosphine Oxide"})
        warnings.append("Solo per uso professionale.")
    elif fault == "prohibited_isobutylparaben":
        add(p, "Isobutylparaben", "0.1", "conservante")
        truth.append({"cls": "prohibited", "text": "Isobutylparaben"})
    elif fault == "prohibited_4mbc":
        add(p, "4-Methylbenzylidene Camphor", "3", "filtro UV")
        truth.append({"cls": "prohibited", "text": "4-Methylbenzylidene Camphor"})
    elif fault == "over_phenoxyethanol":
        add(p, "Phenoxyethanol", "0.5", "conservante")
        truth.append({"cls": "over_limit", "text": "Phenoxyethanol"})
    elif fault == "over_salicylic":
        add(p, "Salicylic Acid", str(rng.choice(["2.4", "2.5", "3"])), "esfoliante")
        truth.append({"cls": "over_limit", "text": "Salicylic Acid"})
        warnings.append(rng.choice(CHILD_WARNINGS))
    elif fault == "over_benzyl_alcohol":
        add(p, "Benzyl Alcohol", "1.4", "conservante")
        truth.append({"cls": "over_limit", "text": "Benzyl Alcohol"})
    elif fault == "over_homosalate":
        for ln in p.lines:
            if ln["text"] == "RM-110":
                ln["pct"] = "9"
        truth.append({"cls": "over_limit", "text": "Homosalate"})
    elif fault == "over_sodium_benzoate":
        add(p, "Sodium Benzoate", "0.8", "conservante")
        truth.append({"cls": "over_limit", "text": "Sodium Benzoate"})
    elif fault == "warning_salicylic":
        # the warning's footnote limits it to products that might be used for children under 3 (E0029); an adult shampoo
        # needs none (see EXTRAS), a children's shampoo needs it and may not carry III/98 at all
        p.children_u3 = True
        add(p, "Salicylic Acid", "1.5", "antiforfora")
        truth.append({"cls": "missing_warning", "text": "Salicylic Acid"})
        truth.append({"cls": "condition", "text": "Salicylic Acid"})
    elif fault == "clean_salicylic_warning":
        add(p, "Salicylic Acid", "1.5", "antiforfora")
        warnings.append(rng.choice(CHILD_WARNINGS))
    elif fault == "warning_fluoride":
        add(p, "Sodium Fluoride", "0.32", "anticarie")
        truth.append({"cls": "missing_warning", "text": "Sodium Fluoride"})
    elif fault == "clean_fluoride":
        add(p, "Sodium Fluoride", "0.32", "anticarie")
        warnings.append(FLUORIDE_WARNING)
    elif fault in ("warning_allergen", "clean_fragrance_listed"):
        add(p, "RM-105", "0.6", "")
        if fault == "warning_allergen":
            truth.append({"cls": "missing_warning", "text": "Linalool"})
            p.faults.append("label_omits:Linalool")
    elif fault == "condition_children":
        add(p, "Salicylic Acid", "0.4", "esfoliante")
        truth.append({"cls": "condition", "text": "Salicylic Acid"})
        warnings.append(rng.choice(CHILD_WARNINGS))
    elif fault == "condition_spray":
        # sold as a spray: III/98 'not to be used in applications that may lead to exposure of the end-user's lungs'
        p.spray = True
        add(p, "Salicylic Acid", "0.5", "esfoliante")
        truth.append({"cls": "condition", "text": "Salicylic Acid"})
        warnings.append(rng.choice(CHILD_WARNINGS))
    elif fault == "condition_oral":
        add(p, "Salicylic Acid", "0.2", "antisettico")
        truth.append({"cls": "condition", "text": "Salicylic Acid"})
        warnings.append(rng.choice(CHILD_WARNINGS))
    elif fault == "unknown_range":
        for ln in p.lines:
            if ln["text"] == "RM-101":
                ln["text"], ln["pct"] = "RM-102", "1.5"
        truth.append({"cls": "unknown", "text": "Phenoxyethanol"})
    elif fault == "plain_unlisted":
        # an ordinary ingredient no annex regulates (or an invented extract): absent from the loaded data, so it is NOT
        # an alarm; the product says once that it was not checked (Report.coverage_note). Old behaviour flagged these.
        name = rng.choice(UNLISTED)
        add(p, name, "0.5", "")
        p.unlisted.append(name)
    elif fault == "unknown_typo":
        add(p, rng.choice(["Chlorphenesn", "Chlorfenesin", "Clorphenesin"]), "0.2", "conservante")
        truth.append({"cls": "unknown", "text": p.lines[-1]["text"]})
    elif fault == "unknown_function":
        add(p, "Chlorphenesin", "0.2", "")
        truth.append({"cls": "unknown", "text": "Chlorphenesin"})
    elif fault == "formula_sum":
        p.faults.append("sum_off")
        truth.append({"cls": "formula_sum", "text": ""})
    p.faults.append(fault)
    if warnings:
        p.label_it += "\n" + "\n".join(warnings)


def concentrations(lines: list[dict[str, str]]) -> dict[str, Decimal]:
    """The concentration of each ingredient as made (a supplier range counts at its midpoint)."""
    out: dict[str, Decimal] = {}
    for ln in lines:
        pct = Decimal(ln["pct"])
        mat = RAW_MATERIALS.get(ln["text"])
        if mat is None:
            out[ln["text"]] = out.get(ln["text"], Decimal(0)) + pct
            continue
        for c in mat["composition"]:
            share = Decimal(c["pct"]) if "pct" in c else (Decimal(c["range"][0]) + Decimal(c["range"][1])) / 2
            out[c["inci"]] = out.get(c["inci"], Decimal(0)) + pct * share / 100
    return out


def label_order(conc: dict[str, Decimal], rng: random.Random, omit: set[str]) -> list[str]:
    """Art. 19(1)(g): descending above 1 %, any order at or below 1 % (shuffled here)."""
    above = sorted((n for n, c in conc.items() if c > 1 and n not in omit), key=lambda n: (-conc[n], n))
    below = [n for n, c in conc.items() if c <= 1 and n not in omit]
    rng.shuffle(below)
    return above + below


def generate(seed: int, n: int, date: str = "2026-11-01", extra: bool = False) -> list[SynthProduct]:
    """``n`` random products; with ``extra`` the hand-written cases (EXTRAS) follow, numbered after them (the dev set)."""
    rng = random.Random(seed)
    out: list[SynthProduct] = []
    templates = sorted(TEMPLATES)
    used: set[str] = set()
    for i in range(n):
        t = templates[i % len(templates)] if i < len(templates) else rng.choice(templates)
        kind = KIND_OF_TEMPLATE.get(t, t)
        lines = []
        for name, pct, fn in TEMPLATES[t]:
            v = Decimal(pct)
            if not name.startswith("RM-") and v >= 1:
                v = q(v * Decimal(rng.uniform(0.85, 1.15)))
            lines.append({"text": name, "pct": str(v), "function": fn})
        p = SynthProduct(
            code=f"P-{i + 1:03d}",
            name=f"{NAMES[t]} {ADJECTIVES[i % len(ADJECTIVES)]}",
            template=t,
            kind=kind,
            children_u3=t == "body_lotion_baby",
            spray=False,
            professional=t == "nail_gel",
            date=date,
            lines=lines,
            label_it="",
            inci_label="",
        )
        if t in TEMPLATE_WARNINGS:
            p.label_it += "\n" + "\n".join(TEMPLATE_WARNINGS[t])
        fits = [f for f, (ts, _c) in FAULTS.items() if t in ts]
        k = 0 if i % 5 == 0 else rng.choice([1, 1, 1, 2])
        fresh = [f for f in fits if f not in used]  # every fault class at least once before any repeats
        chosen = rng.sample(fresh, min(k, len(fresh)))
        chosen += rng.sample([f for f in fits if f not in chosen], min(k - len(chosen), len(fits) - len(chosen)))
        for f in chosen:
            used.add(f)
            apply_fault(p, f, rng)
        if i % 3 == 1 and "plain_unlisted" not in p.faults:
            name = rng.choice(UNLISTED)
            add(p, name, "0.3", "")
            p.unlisted.append(name)
        closer = CLOSER.get(t, "Aqua")
        rest = Decimal(100) - sum(Decimal(ln["pct"]) for ln in p.lines if ln["text"] != closer)
        existing = next((ln for ln in p.lines if ln["text"] == closer), None)
        if existing is not None:
            existing["pct"] = str(rest)
        else:
            p.lines.insert(0, {"text": closer, "pct": str(rest), "function": "solvente" if closer == "Aqua" else "emolliente"})
        if "sum_off" in p.faults:
            first = p.lines[0]
            first["pct"] = str(Decimal(first["pct"]) - Decimal("0.5"))
        conc = concentrations(p.lines)
        omit = {f.split(":", 1)[1] for f in p.faults if f.startswith("label_omits:")}
        p.inci_label = ", ".join(label_order(conc, rng, omit))
        p.label_it = f"{p.name}\nIngredienti: {p.inci_label}{p.label_it}"
        p.true_pct = {k2: str(v) for k2, v in conc.items()}
        out.append(p)
    return out + extras(n + 1, rng) if extra else out


# Hand-written cases, one per class of fault the second blind holdout showed. Each fails on the code before that round
# (README, "Results"); the expected findings come from the primary text, not from running the checker.
EXTRAS: list[dict[str, Any]] = [
    # application dates sit in footnotes: II/1730 applies to products placed from 2025-05-01 (E0017), not from the
    # consolidated version's date
    {"kind": "sunscreen", "date": "2025-03-01", "lines": [("4-Methylbenzylidene Camphor", "3", "filtro UV")], "truth": []},
    {"kind": "sunscreen", "date": "2025-06-01", "lines": [("4-Methylbenzylidene Camphor", "3", "filtro UV")],
     "truth": [("prohibited", "4-Methylbenzylidene Camphor")]},
    # III/75 in the 2026 text applies only from 2027-01-01: the previous row still governs a product placed in 2026
    {"kind": "face_cream", "date": "2026-11-01", "lines": [("Benzyl Salicylate", "1", "profumo")], "truth": []},
    # III/381 (aluminium) applies from 2027-01-01; its limit is "expressed as Al" and no factor is in primary data
    {"kind": "roll_on_deodorant", "date": "2027-03-01", "lines": [("Aluminum Chlorohydrate", "15", "antitraspirante")],
     "truth": [("unknown", "Aluminum Chlorohydrate")]},
    # the warning footnote (E0029) limits it to products that might be used for children under 3
    {"kind": "shampoo", "date": "2026-11-01", "lines": [("Salicylic Acid", "1.5", "antiforfora")], "truth": []},
    # V/3 salts row: the children exclusion does not cover shampoos, the limit is "(acid)" with no factor on file
    {"kind": "shampoo", "children_u3": True, "date": "2026-11-01", "lines": [("Sodium Salicylate", "0.4", "conservante")],
     "truth": [("unknown", "Sodium Salicylate")]},
    # III/297: the oral and eye exclusion applies to rows (a) to (e), a toothpaste is an oral product
    {"kind": "toothpaste", "date": "2026-11-01", "lines": [("Ethoxydiglycol", "2", "solvente")],
     "truth": [("condition", "Ethoxydiglycol")]},
    # III/376: limit in Retinol Equivalent, no conversion factor in primary data; warning required
    {"kind": "body_lotion", "date": "2026-11-01", "lines": [("Retinyl Palmitate", "0.1", "")],
     "truth": [("unknown", "Retinyl Palmitate"), ("missing_warning", "Retinyl Palmitate")]},
    # oxidative dye: the limit applies after mixing and the label states the ratio
    {"kind": "hair_dye", "date": "2026-11-01", "lines": [("p-Phenylenediamine", "3", "colorante")],
     "label": "Rapporto di miscelazione 1:1", "truth": [("missing_warning", "p-Phenylenediamine")]},
    {"kind": "hair_dye", "date": "2026-11-01", "lines": [("p-Phenylenediamine", "5", "colorante")],
     "label": "Rapporto di miscelazione 1:1",
     "truth": [("over_limit", "p-Phenylenediamine"), ("missing_warning", "p-Phenylenediamine")]},
    # III/62 has no INCI or CAS of its own: triethanolamine is named only in the group wording
    {"kind": "body_lotion", "date": "2026-11-01", "lines": [("Triethanolamine", "3", "")],
     "truth": [("over_limit", "Triethanolamine")]},
    # ── round 3, written from the regulation text ──
    # Art. 14(1)(a) + Annex II/1339: hydroquinone is prohibited; its Annex III row is an exception for artificial nail
    # systems only, so a face cream is outside the exception and the prohibition applies
    {"kind": "face_cream", "date": "2026-11-01", "lines": [("Hydroquinone", "0.5", "antiossidante")],
     "truth": [("prohibited", "Hydroquinone")]},
    # III/377 face cream 2 %, III/375 kojic acid 1 % (face and hand products), applying from their own dates
    {"kind": "face_cream", "date": "2026-11-01", "lines": [("Alpha-Arbutin", "3", "schiarente")],
     "truth": [("over_limit", "Alpha-Arbutin")]},
    {"kind": "hand_cream", "date": "2026-11-01", "lines": [("Kojic Acid", "2", "schiarente")],
     "truth": [("over_limit", "Kojic Acid")]},
    {"kind": "face_cream", "date": "2024-12-01", "lines": [("Kojic Acid", "2", "schiarente")], "truth": []},
    # III/286 is one row for cetrimonium and steartrimonium salts: its conditions name both, so they bind both
    {"kind": "face_cream", "date": "2026-11-01", "lines": [("Cetrimonium Chloride", "1", "antistatico")],
     "truth": [("over_limit", "Cetrimonium Chloride")]},
    {"kind": "lipstick", "date": "2026-11-01", "lines": [("CI 45350", "8", "colorante")],
     "truth": [("over_limit", "CI 45350")]},
    # III/324 (methyl salicylate) rows: rinse-off skin products (except hand wash) 0,06 %; the row is new in the 2026
    # text, so a product placed before it applies is judged by the earlier text, which has no such row
    {"kind": "shower_gel", "date": "2026-09-01", "lines": [("Methyl Salicylate", "0.1", "profumo")],
     "truth": [("over_limit", "Methyl Salicylate")]},
    {"kind": "face_cream", "date": "2026-03-01", "lines": [("Methyl Salicylate", "0.1", "profumo")], "truth": []},
    # III/31 sodium fluoride: the children wording binds only above 0,1 % F and is waived on a label for adults
    {"kind": "toothpaste", "date": "2026-11-01", "lines": [("Sodium Fluoride", "0.1", "anticarie")],
     "label": "Contiene fluoruro di sodio.", "truth": []},
    {"kind": "toothpaste", "date": "2026-11-01", "lines": [("Sodium Fluoride", "0.3", "anticarie")],
     "label": "Contiene fluoruro di sodio.", "truth": [("missing_warning", "Sodium Fluoride")]},
    {"kind": "toothpaste", "date": "2026-11-01", "lines": [("Sodium Fluoride", "0.3", "anticarie")],
     "label": "Contiene fluoruro di sodio. Solo per adulti.", "truth": []},
    # III/376 retinol: both warning lines present → nothing; before the row applies → nothing
    {"kind": "face_cream", "date": "2026-11-01", "lines": [("Retinol", "0.1", "antiossidante")],
     "label": "Contiene vitamina A. Tenere presente l'assunzione giornaliera complessiva prima di farne uso.",
     "truth": []},
    {"kind": "face_cream", "date": "2025-06-01", "lines": [("Retinol", "0.1", "antiossidante")], "truth": []},
    # III/59 talc (a): powdery products for children under 3 must carry the 'keep powder away' warning
    {"kind": "face_powder", "children_u3": True, "date": "2026-11-01", "lines": [("Talc", "60", "assorbente")],
     "truth": [("missing_warning", "Talc")]},
    # II/1666 names lilial by its chemical name; the INCI name is only a PubChem synonym → a person decides
    {"kind": "face_cream", "date": "2026-11-01", "lines": [("Butylphenyl Methylpropional", "0.1", "profumo")],
     "truth": [("unknown", "Butylphenyl Methylpropional")]},
    {"kind": "face_cream", "date": "2026-11-01",
     "lines": [("2-(4-tert-Butylbenzyl)propionaldehyde", "0.1", "profumo")],
     "truth": [("prohibited", "2-(4-tert-Butylbenzyl)propionaldehyde")]},
    # ── round 4, written from the regulation text ──
    # III/4 ammonia: 6 % "(as NH3)" is the ingredient itself; the warning applies only "above 2 %"
    {"kind": "hair_dye", "date": "2026-11-01", "lines": [("Ammonia", "1", "alcalinizzante")], "truth": []},
    {"kind": "hair_dye", "date": "2026-11-01", "lines": [("Ammonia", "3", "alcalinizzante")],
     "truth": [("missing_warning", "Ammonia")]},
    {"kind": "hair_dye", "date": "2026-11-01", "lines": [("Ammonia", "3", "alcalinizzante")],
     "label": "Contiene ammoniaca.", "truth": []},
    {"kind": "hair_dye", "date": "2026-11-01", "lines": [("Ammonia", "7", "alcalinizzante")],
     "label": "Contiene ammoniaca.", "truth": [("over_limit", "Ammonia")]},
    # III/297 ethoxydiglycol: a face cream is an "other non-spray product", 2,6 %; a shampoo is rinse-off, 10 %
    {"kind": "face_cream", "date": "2026-11-01", "lines": [("Ethoxydiglycol", "3", "solvente")],
     "truth": [("over_limit", "Ethoxydiglycol")]},
    {"kind": "shampoo", "date": "2026-11-01", "lines": [("Ethoxydiglycol", "3", "solvente")], "truth": []},
    # Annex IV field of application: the product type decides, so the answer is a condition or nothing
    {"kind": "lipstick", "date": "2026-11-01", "lines": [("CI 15800", "1", "colorante")],
     "truth": [("condition", "CI 15800")]},
    {"kind": "body_lotion", "date": "2026-11-01", "lines": [("CI 15800", "1", "colorante")], "truth": []},
    {"kind": "face_cream", "date": "2026-11-01", "lines": [("CI 10006", "1", "colorante")],
     "truth": [("condition", "CI 10006")]},
    {"kind": "shower_gel", "date": "2026-11-01", "lines": [("CI 10006", "1", "colorante")], "truth": []},
    {"kind": "mascara", "date": "2026-11-01", "lines": [("CI 15510", "1", "colorante")],
     "truth": [("condition", "CI 15510")]},
]  # fmt: skip


def extras(start: int, rng: random.Random) -> list[SynthProduct]:
    out: list[SynthProduct] = []
    for j, x in enumerate(EXTRAS):
        lines = [{"text": t, "pct": pct, "function": fn} for t, pct, fn in x["lines"]]
        rest = Decimal(100) - sum(Decimal(ln["pct"]) for ln in lines)
        lines.insert(0, {"text": "Aqua", "pct": str(rest), "function": "solvente"})
        p = SynthProduct(
            code=f"P-{start + j:03d}", name=f"Caso {start + j}", template=x["kind"], kind=x["kind"],
            children_u3=bool(x.get("children_u3")), spray=False, professional=False, date=x["date"], lines=lines,
            label_it="", inci_label="", truth=[{"cls": c, "text": t} for c, t in x["truth"]], faults=["extra"],
        )  # fmt: skip
        conc = concentrations(p.lines)
        p.inci_label = ", ".join(label_order(conc, rng, set()))
        p.label_it = f"{p.name}\nIngredienti: {p.inci_label}" + (f"\n{x['label']}" if x.get("label") else "")
        p.true_pct = {k: str(v) for k, v in conc.items()}
        out.append(p)
    return out


def as_json(products: list[SynthProduct]) -> list[dict[str, Any]]:
    return [asdict(p) for p in products]


def main() -> None:
    ap = argparse.ArgumentParser(description="Generate the synthetic product set.")
    ap.add_argument("--seed", type=int, default=20261202)
    ap.add_argument("--n", type=int, default=60)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(
        json.dumps(as_json(generate(a.seed, a.n, extra=True)), indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
