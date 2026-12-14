# Data sources

Every file the build reads from outside this repository is listed here **before** it is downloaded: address, expected
size, licence, and what is kept. Measured sizes and SHA-256 of what was actually fetched are written by
`python -m pifdesk.sources.fetch` to `data/eu/fetched.json`.

## Licence of the EU documents

All EU sources below are published by EU institutions. Reuse is authorised by **Commission Decision 2011/833/EU of
12 December 2011 on the reuse of Commission documents** (OJ L 330, 14.12.2011, p. 39) and by the EUR-Lex / Publications
Office legal notice ("© European Union, https://eur-lex.europa.eu, 1998-2026"): reuse, including commercial, is allowed
provided the source is acknowledged and the meaning is not distorted. Only electronic versions published in the Official
Journal are authentic; the consolidated texts used here are documentation tools without legal value.
**Acknowledgement: © European Union, 1998-2026.**

What is kept in the repository: the extracted, normalised slice (`data/eu/*.json`), never the full raw documents
(`data/raw/` is git-ignored and re-fetched by `python -m pifdesk.sources.fetch`).

## 1. Regulation (EC) No 1223/2009, consolidated versions (Cellar REST + SPARQL)

| What | Address | Size before download | Fetched |
|---|---|---|---|
| List of consolidated versions | SPARQL `https://publications.europa.eu/webapi/rdf/sparql`, query on `cdm:resource_legal_id_celex` starting with `02009R1223` | a JSON result of 42 rows, < 20 kB | 02.12.2026 |
| Consolidated text 2026-05-18 (CELEX `02009R1223-20260518`) | `http://publications.europa.eu/resource/cellar/9382f98e-9b27-11f1-b25c-01aa75ed71a1` with `Accept: application/xhtml+xml`, `Accept-Language: eng` (303 → `…0001.02/DOC_1`) | not advertised by the server (chunked); client cap 40 MB | see `data/eu/fetched.json` |
| Consolidated text 2024-04-24 (CELEX `02009R1223-20240424`), the older version used to show incremental versioning | `http://publications.europa.eu/resource/cellar/9113aba6-2425-11ef-a195-01aa75ed71a1`, same negotiation | not advertised; client cap 40 MB | see `data/eu/fetched.json` |
| Consolidated text 2026-05-18 in **Italian** (same work, `Accept-Language: ita`), used only for the official Italian wording of conditions and label warnings | `http://publications.europa.eu/resource/cellar/9382f98e-9b27-11f1-b25c-01aa75ed71a1` with `Accept-Language: ita` | not advertised; the English one measured 3.9 MB; client cap 40 MB | see `data/eu/fetched.json` |

| Full titles of the amending acts (to tell which acts are the CMR "omnibus" acts under Article 15) | one SPARQL query to `https://publications.europa.eu/webapi/rdf/sparql` with the CELEX numbers of the ~70 acts | a JSON result, < 50 kB | kept in `data/eu/acts.json` |

The EUR-Lex web site itself (`eur-lex.europa.eu/legal-content/...`) answered with a bot challenge (`x-amzn-waf-action:
challenge`) on 02.12.2026. It is **not** used and the challenge is not worked around; the Publications Office's Cellar
REST endpoint serves the same documents to programs.

Kept: for Annexes II–VI, a slice of entries (the ones listed in `data/eu/slice.json`, chosen because the synthetic
formulas use them, plus neighbours), each with its reference number, names, CAS/EC, product type, limit, conditions,
warnings and the amending-act marker; Articles 2, 10, 11, 15, 19 and Annex I (Part A headings) as numbered paragraphs.

## 2. CosIng

No public bulk download or documented public API of CosIng was found on 02.12.2026 (data.europa.eu has no CosIng
dataset; the CosIng web site is a single-page application over an undocumented, key-protected API). Its terms for
automated use are therefore unclear and **CosIng is not used**. Ingredient identifiers (INCI / chemical name, CAS, EC)
are taken from the Annex tables of the Regulation itself, as the brief allows. Ingredients outside the annexes in the
synthetic formulas get identifiers from a small hand-written list in `src/pifdesk/synth/world.py`, marked synthetic.

## 3. SCCS opinions (public PDFs)

| Opinion | Address | Size before download | Fetched |
|---|---|---|---|
| SCCS/1601/18, Salicylic acid (CAS 69-72-7), final opinion | `https://ec.europa.eu/health/system/files/2021-08/sccs_o_223_0.pdf` | not advertised by the server (HEAD: 0); client cap 10 MB | see `data/eu/fetched.json` |
| SCCS/1575/16, Phenoxyethanol, final opinion | `https://ec.europa.eu/health/system/files/2021-08/sccs_o_195.pdf` | not advertised (HEAD answered 429, rate limited); client cap 10 MB | see `data/eu/fetched.json` |

Kept: the text of each opinion split into numbered paragraphs (`data/eu/sccs.json`), with page numbers. If a PDF cannot
be fetched (rate limit), the build says so in `fetched.json` and continues without it.

## 3b. Molecular weights for "expressed as" limits

`data/eu/formulas.json`: molecular formula and weight of three ingredients and of the species their limits are
expressed in (sodium fluoride as F, sodium benzoate and potassium sorbate as acid), from PubChem (PUG REST, compound by
name, properties MolecularFormula and MolecularWeight; CIDs in the file), retrieved 2026-12-02. The factor is computed
in code from these weights. No other conversion is used: a limit expressed as another species without an entry there
(as Al, as Hg, retinol equivalent for an ester, as Zn …) is answered `unknown`.

## 3c. Synonyms by CAS number (PubChem)

`data/eu/synonyms.json`, built by `python -m pifdesk.sources.synonyms`: for each CAS number of the loaded slice, one
request to PubChem PUG REST `https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/<CAS>/synonyms/JSON` (a small JSON
answer per number, about 5 requests a second, 722 numbers), first compound returned, with its CID. Registry numbers,
database codes, product names (a "%" or words such as cream, soap, serum) and mangled spellings are dropped; at most 30
names per compound are kept in PubChem's order. Retrieved 2026-12-03 (date in the file). PubChem data are public
(NCBI/NLM; the deposited names come from many contributors and are not checked by PubChem). PubChem does not say which
of these names is the INCI name, so the desk never matches one automatically: a synonym match goes to a person. CosIng
was not read (see 2).

## 4. Synthetic data (not downloaded)

Supplier safety data sheets, raw-material compositions and finished-product formulas are **synthetic**, produced by the
seeded generator in `src/pifdesk/synth/` (seed in `evals/dev/seed.txt`). Companies, products and people are invented.
No personal data.
