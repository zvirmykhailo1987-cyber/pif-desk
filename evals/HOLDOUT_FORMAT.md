# Writing a blind holdout

This page is for somebody who has **not** read the code under `src/` and wants to know how the product does on
products, names and questions it was not written for. You need this page, `data/eu/` (the loaded slice of the
regulation), the raw-material catalogue described below, and one command. Please do not look at `src/`, `tests/`,
`evals/dev/` or `docs/` first: that is what makes the result worth something. There is no holdout in this repository: the
dev set was written by the author of the checker (see the README, "Limits"). Two independent blind holdouts written to
this page were each scored once on frozen code (2026-12-02); they stay outside the repository, their classes of defect
were fixed afterwards, and neither is blind any more (README, "Results").

## What you write

One folder:

```
my-holdout/
  products.json      required
  names.json         optional: ingredient names as people write them
  qa.json            optional: questions on the regulation
```

### products.json

A list of finished products, each with the findings a careful regulatory person would raise **using only the loaded
slice** (Annexes III, IV, V, VI in full; from Annex II only the entries in `data/eu/regulation-*.json`; consolidated
versions of 2024-04-24 and 2026-05-18):

```json
[
  {
    "name": "Crema viso Test",
    "kind": "face_cream",
    "date": "2026-11-01",
    "children_u3": false, "spray": false, "professional": false,
    "lines": [
      {"text": "Aqua", "pct": "97.6", "function": "solvente"},
      {"text": "Phenoxyethanol", "pct": "1.2", "function": "conservante"},
      {"text": "RM-106", "pct": "1.2", "function": ""}
    ],
    "label_it": "Crema viso Test\nIngredienti: ...\n(avvertenze in italiano, una per riga)",
    "inci_label": "Aqua, Glyceryl Stearate, Cetearyl Alcohol, Phenoxyethanol",
    "truth": [{"cls": "over_limit", "text": "Phenoxyethanol"}],
    "true_pct": {"Aqua": "97.6", "Phenoxyethanol": "1.2", "Glyceryl Stearate": "0.72", "Cetearyl Alcohol": "0.48"}
  }
]
```

| Field | Meaning |
|---|---|
| `kind` | one of `shampoo`, `conditioner`, `shower_gel`, `face_cream`, `body_lotion`, `hand_cream`, `sunscreen`, `toothpaste`, `mouthwash`, `lipstick`, `mascara`, `eyeliner`, `eye_shadow`, `roll_on_deodorant`, `spray_deodorant`, `nail_gel`, `nail_polish`, `hair_dye`, `fine_fragrance`, `eau_de_toilette`, `face_powder` (clarified in round 5, no change in meaning: `hair_dye` is an oxidative hair dye, the only hair-dye kind the checker has; a row for "non-oxidative hair dye products" applies to none of these kinds) |
| `date` | the date the product is placed on the market (`YYYY-MM-DD`); before 2024-04-24 nothing is loaded. Each annex entry is taken as it applies on that date: when a footnote of the entry gives an application date ("From 1 May 2025 … shall not be placed on the Union market", "may be placed … until 31 December 2026" = applies from 1 January 2027), that date counts, not the date of the consolidated version that first shows the text; until then the previous wording of that entry applies |
| `lines` | the formula: `text` is an ingredient name as written (INCI, chemical name, a synonym, a typo if you like) or a raw-material code `RM-101`…`RM-113`; `pct` the % w/w of the finished product as a decimal string; `function` in Italian, and it matters: `conservante` (preservative), `filtro UV`, `colorante`; anything else is a function the annexes do not single out |
| `label_it` | the Italian label text (the checker looks for the official Italian wording of each mandatory warning in it) |
| `inci_label` | the ingredient list as printed (used for fragrance allergens and for the label analysis) |
| `truth` | the findings, one per (class, ingredient); `text` is the **formula text** the finding is about, spelled as in `lines` or, for an ingredient inside a raw material, as the catalogue writes it (below); for a formula that does not add up use `{"cls": "formula_sum", "text": ""}` |
| `true_pct` | optional: the real concentration of every ingredient on the label, by the name printed there; then the label intervals are scored too |

Classes:

* `prohibited`: in Annex II on that date;
* `over_limit`: above the maximum concentration of the condition that covers this product type (after converting a limit
  "expressed as" another species when the conversion is in the catalogue below). For an oxidative hair dye whose limit
  applies "after mixing", a mixing ratio printed in `label_it` ("Rapporto di miscelazione 1:1", product first) gives the
  concentration on the hair, which is what is compared;
* `condition`: allowed in principle but not like this: not in this product type (when the substance has entries for
  several product types, the one that covers the product applies, the others are not violated); in a product the 'Other'
  column excludes ("not to be used in oral and lip products", "in body lotion", "in sprays", "in products for children
  under 3 years, except shampoos", "on the nappy area"; exceptions lift the restriction); not labelled for professional
  use where required;
* `missing_warning`: a mandatory warning missing from `label_it`, or a fragrance allergen above its threshold missing
  from `inci_label`. The official Italian or the official English wording is accepted, with differences of quotes,
  articles and case (85 % of the warning's content words must be there); "the mixing ratio" is satisfied by a ratio such
  as `1:1`. One finding per entry, however many sentences are missing. A warning line is required only where the
  entry's footnote on it says so: "solely for products which might be used for children under 3 years of age" means only
  when `children_u3` is true ("and which remain in prolonged contact with the skin": not for rinse-off products); "only
  if the concentration exceeds X %" by the concentration. Editorial text in the official wording ("Da stampare
  sull'etichetta:", "A decorrere dal …") is not part of the warning;
* `unknown`: what a careful person could not decide from the formula: a name that is doubtful (near the spelling of a
  regulated ingredient, or shared by several), a line that is not an ingredient name at all, a supplier range across the
  limit, a limit expressed as another species without a conversion (as Al, salts "as acid", Retinol Equivalent: see the
  catalogue below), a limit that applies after oxidative mixing when the product is above it and the label gives no
  mixing ratio, a product type the annex wording does not settle, a preservative/UV filter/colorant entry with no
  function given, a warning whose footnote depends on something the formula does not say (a UV filter at 0,5 % or less
  "used only for product protection");
* **not** `unknown`: an ordinary ingredient that no loaded entry names (Disodium EDTA, Sodium Citrate, an invented extract).
  The product does not raise a finding for it; it says once per product that Annex II is loaded only in part (55 of the
  1 760 entries of 2026) and lists the names it did not find, which were therefore not checked against the rest.
  Unknown is still never "compliant": the product status stays *nessun problema rilevato*, never *conforme*;
* `formula_sum`: the lines do not add up to exactly 100 %.

Conditions that need laboratory facts (pigmentary form, purity, pH, particle size) are **not** findings: the product lists
them for a person to verify.

Raw materials (synthetic suppliers' compositions; `pct` exact, `range` from–to): `RM-101` Phenoxyethanol 90 / Ethylhexylglycerin 10;
`RM-102` Phenoxyethanol 60–100; `RM-103` Aqua 73 / Sodium Laureth Sulfate 27; `RM-104` Aqua 70 / Cocamidopropyl Betaine 30;
`RM-105` Parfum 97 / Linalool 2 / Geraniol 1; `RM-106` Glyceryl Stearate 60 / Cetearyl Alcohol 40; `RM-107` Zinc Pyrithione 48 /
Aqua 52; `RM-108` Trimethylbenzoyl Diphenylphosphine Oxide 100; `RM-109` Di-HEMA Trimethylhexyl Dicarbamate 70 / HEMA 30;
`RM-110` Homosalate 100; `RM-111` Octocrylene 100; `RM-112` Hydrated Silica 100; `RM-113` Parfum 80–95 / Linalool 5–10 /
Eugenol 0.5–1. Conversions known to the product: sodium fluoride as F (0.4525), sodium benzoate as acid (0.8475), potassium
sorbate as acid (0.7464). These are the only ones: a conversion is used only when its factor is in primary data (a
footnote of the regulation, or computed from molecular weights stored with their source in `data/eu/formulas.json`).
Every other "expressed as" limit is `unknown` for an ingredient that is not itself the species named.

### names.json (optional)

```json
[{"text": "fenossietanolo", "cas": "", "expect_cas": "122-99-6", "variant": "italian"},
 {"text": "Radice Lunare", "cas": "", "expect_cas": null, "variant": "invented"}]
```

`expect_cas` is the CAS number of the ingredient **meant by the writer**, or `null` when it is not an ingredient the
product can know. The truth does not change with the way the name is written:

| What you write | `expect_cas` |
|---|---|
| the INCI or chemical name, any case or spacing | the CAS of that entry's substance |
| a **typo** of a regulated name, one or two wrong letters ("Fenoxyethanol", "Chhlorhexiine") | the CAS of the name you misspelled, not `null` |
| an **Italian** (or other) translation ("fenossietanolo", "acido salicilico") | the CAS of the substance it translates |
| a **trade name** or a supplier's code that PubChem lists as a synonym ("Dowanol EPH" for phenoxyethanol) | the CAS of that substance |
| a name less specific than the annex entry ("Hydroxyapatite" for the nano entry), a generic word ("Oil", "Estratto"), an ordinary unregulated ingredient ("Aqua", "Glycerin"), an invented name | `null` |
| a substance whose CAS number is not in the loaded slice | the number as you know it; the scorer lists it under `expect_cas_not_loaded`, and since the desk cannot know it, `none` is scored right for it |

How each item is scored (`python -m pifdesk.evals --folder`, section `resolution`):

* **automatic** (`auto`): the desk names one ingredient by itself. Right (`auto_right`) only when that ingredient has
  the `expect_cas`; every other automatic answer is `auto_wrong`, the error that matters most;
* **to a person** (`to_person`): the desk shows candidates for a person to choose. `to_person_top_right` counts the items
  whose **first suggestion** has the `expect_cas` (what a person accepts with one click); `to_person_any_right` the
  items where it is anywhere in the list. Going to a person is never counted wrong, only less useful;
* **none**: the desk names nothing. Right (`none_right`) only when `expect_cas` is `null`; otherwise `none_missed`.

The desk names an ingredient automatically only when the text equals, after normalisation, an official name (INCI,
chemical name, CI number, the Italian cell) or a recorded synonym of exactly one entry. These always go to a person,
never automatic: a **typo** (one wrong letter from 6 characters, two from 8, word by word), a **PubChem synonym** or
**trade name** found by CAS that is not printed in the regulation ("Butylphenyl Methylpropional" for II/1666), an
official name that PubChem also gives to a substance with another CAS number, an **Italian** name translated by rule, a
partial name. So a two-letter typo or a trade name is scored right only as `to_person_top_right`, never as `auto_right`.
`variant` is your own label for the per-variant table (for example `typo1`, `typo2`, `italian`, `trade_name`).

### qa.json (optional)

```json
[{"id": "h01", "question": "Per quanto tempo va conservato il PIF?", "expect": ["art11.1"]},
 {"id": "h02", "question": "Qual è lo stipendio medio di un valutatore?", "expect": []}]
```

`expect` lists the sources that answer: `art<N>.<par>` (or `art<N>` for any paragraph of it), `annexI.A.<n>`,
`annexI.B.<n>`, `pre.<letter>` (preamble to Annexes II–VI), an annex entry such as `V/29`, or an opinion `SCCS/1601/18`. An
empty list means the loaded sources are silent and the right answer is a refusal: that includes a question about a
substance that is in the sources when the fact asked is not (a warning for an entry without one, an SCCS opinion on a
substance no loaded opinion covers). An optional `"split"` field (`cal` / `test`) is reported separately.

## Scoring it

```bash
pip install -c requirements.lock -e .
python -m pifdesk.evals --folder path/to/my-holdout --out holdout-result.json
```

No network and no model are needed. The output has per-class precision and recall with counts and Wilson 95 % intervals
for the rules and for a naive string-match baseline, every disagreement by product, the label-interval containment if
`true_pct` is given, the resolution table if `names.json` is given, and the retrieval / answer / refusal numbers if
`qa.json` is given.

Publish the first run. If the rules are changed afterwards because of what it showed, the folder has become a development
set and a new one is needed.
