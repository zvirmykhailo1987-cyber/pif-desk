# Design notes

Why `pif-desk` is built the way it is. Numbers live in the README and in the result files it links; this file explains
the choices behind them.

## The job

Before a cosmetic product is placed on the EU market, the responsible person keeps a Product Information File (Regulation
(EC) No 1223/2009, Art. 11) whose core is the cosmetic product safety report (Art. 10, Annex I). Part A gathers facts
(composition, stability, microbiology, exposure, toxicology...); Part B is the qualified safety assessor's reasoning,
conclusion and signature. A lot of Part A is mechanical but unforgiving: is any ingredient in Annex II, is each restricted
one under the limit **for this product type**, are the mandatory warnings on the label, which version of the annexes
applied on the date that matters.

So the product does three things and refuses a fourth:

1. **decides in code** what code can decide (annex checks, arithmetic, the version in force);
2. **drafts** the rest of Part A as sentences that each carry a source and a verbatim quote, and drops any sentence whose
   quote or numbers it cannot find in the cited text;
3. **hands every decision to a person**: doubtful ingredient names, every section of the draft, the export;
4. it never says "compliant" and never signs anything.

## Data: open EU sources, a small slice, versions kept

* **The regulation** comes from the Publications Office's Cellar: one SPARQL query lists the 42 consolidated versions of
  1223/2009; two of them (2024-04-24 and 2026-05-18) are fetched as XHTML through the Cellar REST interface, plus the Italian
  expression of the newer one. The EUR-Lex web site answered programs with a bot challenge; it is not used and the
  challenge is not worked around. Sizes, hashes and licence: `data/SOURCES.md`, `data/eu/fetched.json`.
* **The parser** reads the converter's structure (`modref` rows carrying the ▼M markers, row/column spans, lettered
  conditions "(a)/(b)" in English and inline "a) b)" in Italian, footnote calls) rather than the page's look. Two real
  defects found while building it are now tests: a rowspan that the converter counts across the full-width marker rows
  (it leaked a warning from another entry into Benzyl Alcohol), and Italian lettering inside one paragraph.
* **Italian wording** is attached to an English entry only when the Italian entry has the same CAS numbers and the same
  number of conditions, aligned by position with the letters checked (a single condition is the same lettered or not);
  in the 2026 text every entry of Annexes III–VI but III/287. A column whose conditions are grouped differently in the
  two languages is not used in Italian (see "After the second blind holdout"); otherwise the check compares against
  the English text and says so.
* **Which Annex II entries are loaded** is explained in the data (`annex_II_selection`): in 2026, 12 named in
  `slice-config.json`, 3 more by a CAS number named there, and 40 because they differ between the two versions (55).
* **The slice** kept in the repository: Annexes III–VI in full, the Annex II entries the synthetic world uses plus every
  Annex II entry that differs between the two versions, the articles and Annex I sections a PIF needs, the amending acts
  with their full titles (one more SPARQL query) and one SCCS opinion as numbered paragraphs (the second opinion was
  rate-limited on every attempt and is listed as not fetched).
* **CosIng** has no documented public download or API (checked 02.12.2026), so it is not used; identifiers come from the
  annex tables themselves, plus a short hand-written list of synonyms attached through CAS numbers, marked as such.

### Versions are never overwritten

`entry` is the stable identity (annex, reference number); `entry_version` holds each text with `valid_from` / `valid_to`.
Loading a consolidated version compares the **legal content in English** (the attached Italian translation is not part of
the hash, otherwise every entry would "change" the first time a translation appears): unchanged → only `last_seen`; changed
→ the open version is closed and a new one opened; gone → closed. Versions must be loaded oldest first; reloading one is a
no-op; each load is a row in `load_log`. Loading the two versions gives 621 inserted, then 39 new, 14 changed, 4 closed,
603 unchanged — the real differences, among them TPO moving from Annex III/311 to Annex II/1731 (a CMR act of 2025) and
4-MBC leaving Annex VI.

`valid_from` is the date of the first loaded consolidated version that contains a text, not the date an amending act
started to apply: the console says this next to every date. A date before the first loaded version has **no** answer.

**CMR flag**: an entry is flagged when the act that last changed it has "carcinogenic, mutagenic or toxic for reproduction"
in its official title (the Article 15 omnibus acts). It is a grounded signal, not a CLP classification lookup.

## The graph, in tables

Ingredient ↔ CAS/EC ↔ annex entry (each version) ↔ amending act ↔ SCCS opinion ↔ product are rows and join tables in
SQLite (`ident`, `ingredient_entry`, `entry_version.act_celex`, `ingredient_opinion`, the products' resolved formulas).
The annex entries of an ingredient are the ones that name it **and** the ones that list one of its CAS numbers under another name: Annex II names hydroquinone "1,4-Dihydroxybenzene", and without the CAS join its exception for Annex III/14 could never apply (the mutation check found this). `graph.neighbors` walks one step from any typed node id; the console, the JSON API and the MCP tool all use it. A graph
database would add an operational dependency for a few thousand nodes and one-step walks.

## Checks in code

* **Product types** are read with a small explicit vocabulary ("rinse-off", "leave-on", "hair", "body lotion", "oral",
  "propellent spray"...). A phrase is a conjunction of its terms, commas and "or" are alternatives, "except" subtracts;
  any word outside the vocabulary makes the answer **unknown** rather than a guess. "Other products" means "none of the
  conditions before it".
* **Which annex governs**: Annex II always (unless its own text excepts an Annex III entry, as for hydroquinone); Annex V
  only when the ingredient is declared a preservative, VI a UV filter, IV a colorant; Annex III steps aside for a
  preservative when its own text says "for purposes other than inhibiting the development of micro-organisms" — so
  salicylic acid at 0.6 % is over the Annex V limit as a preservative and fine as an exfoliant. A V/VI/IV entry with no
  function declared is **unknown**.
* **Arithmetic** is `Decimal` throughout: raw material % × supplier composition %, supplier ranges as intervals, sums of
  several contributions. A limit "expressed as" another species (as F, as acid, as Al, in Retinol Equivalent) is
  converted only with a factor from primary data: a mass fraction computed from molecular weights stored with their
  PubChem source in `data/eu/formulas.json` (sodium fluoride as F, sodium benzoate and potassium sorbate as acid), or a
  factor the regulation's own footnote states. Anything else (aluminium chlorohydrate as Al, the salicylate salts as
  acid, retinyl esters in RE) is **unknown**, never a guessed factor. Exactly at the limit is within it.
* **Warnings**: the official Italian or English wording must be on the label: per sentence, 85 % of its content words
  (quotes, articles, case and punctuation ignored; the "To be printed on the label:" heading removed; "the mixing ratio"
  satisfied by a ratio). One finding per entry. Fragrance allergens above their leave-on / rinse-off threshold must
  appear in the ingredient list.
* **What is not in the data is not an alarm.** A name that matches nothing loaded (an ordinary unregulated ingredient, or
  one of the ~1 700 Annex II entries not loaded) is not a finding: the report says once, per product, how much of each
  annex is loaded and which names were not found and therefore not checked (`Report.coverage_note`, shown on the product
  page, in the live editor, in the dossier's controls section and in the JSON). So is a doubtful spelling whose every
  candidate has no loaded entry. Unknown stays for what is really undecidable: a doubtful name near a regulated
  ingredient, a line that is not a name, a range across a limit, an unconverted "expressed as", an unread product type,
  a limit after oxidative mixing when the product is above it, a missing function.
* **Several entries for one substance** (III/8a oxidative hair dyes and III/8b eyelash products for p-phenylenediamine):
  the entry whose product type covers the product applies; the others are not violated.
* **Limits in the 'Other' column** ("after mixing under oxidative conditions the maximum concentration applied to hair
  must not exceed 2 % calculated as free base"): read when the maximum column is empty. On the hair, after mixing: at or
  under the limit in the product is enough (mixing only dilutes); above it, the mixing ratio decides: a ratio printed on
  the label ("Rapporto di miscelazione 1:1", product first, as the annex wording uses it) gives the concentration on the
  hair, which is then compared; no ratio → unknown.
* **'Not to be used in …'** sentences are read generally: the items named (oral, lip, eye, sunscreen, spray/aerosol/
  inhalation, body lotion, toothpaste, leave-on on the nappy area…), "products for children under N years" as an item
  of its own, "toothpaste intended for children under 6" as a qualifier, and exceptions ("except shampoos", "other than
  mouthwashes", "with the exception of toothpaste") that lift the restriction.
* **Status** is `non_conforme`, `da_verificare` or `nessun_problema_rilevato`. There is no "conforme".

## Reading the consolidated text, and checking the reading

Fixed after a blind holdout showed entries dropped, mangled and merged. The causes were layouts, so each is handled as a
class: an amendment marker (►M4) inside the reference cell (the entry was skipped); a row that fills every column still
inheriting cells from a rowspan above (III/322 merged into III/321); roman sub-items (i)/(ii) read as conditions;
"(a) and (b)" runs; conditions lettered only in the 'Other' and warnings columns (III/8a); "For (a) and (b): …" text
shared by several conditions, or written in another row than the condition it belongs to; the Italian text numbering
inserted entries "8 a" or "23 bis"; limits in the 'Other' column; ppm and mg/kg. A **structural audit** runs over every
entry the parser reads from the whole text, not only the slice, and is stored with each version (shown on */stato*):
each reference once, conditions in letter order, every limit read or flagged, entries marked deleted, Italian entries
whose structure differs (then the English wording is used, and the message says so). Tests compare named entries with
the primary text (`tests/test_ingestion.py`) and run the classes of layout on a hand-made table.

Names: the chemical-name cells give more names (INN after "/", a name in brackets at the end, CAS index names turned
round); only well-formed ones are kept (balanced brackets, not a clause, not a fragment of a systematic name), and a
name the English text gives one entry is never taken by a translation for another (the Italian VI/9 cell ends in
"/Avobenzone"). Italian names are translated by fixed rules ("acido borico" → "boric acid") and accepted only on an exact
match. Typing errors go to a person: one edit, a spelling as it sounds (ph/f, y/i), or two edits word by word.

## After the second blind holdout: dates, scope, merged rows, factors, names, refusals

A second independent holdout (rules only) was scored once before these changes. Each item below is a class, with a
test in `tests/test_scope_dates.py`, a mutation in `scripts/mutation_check.py` and a hand-written dev case that fails on
the code before it (`EXTRAS` in `pifdesk/synth/generate.py`).

* **Application dates are in footnotes.** The consolidated text shows a new rule from its version date, but a footnote
  of the entry often says when it applies ("From 1 May 2025 … shall not be placed on the Union market"; "may be placed
  … until 31 December 2026" → from 1 January 2027). Footnotes are parsed per entry (`eurlex.footnotes`,
  `eurlex.transition`) and stored as `applies`. For each entry separately the version a product follows is the latest
  whose application date is on or before the product's date (`store.applicable`): a 2026 text that applies from 2027
  leaves the previous row in force for a product of 2026, and a prohibition dated between two consolidated versions
  applies from that date. A footnote date earlier than the previous loaded version changes nothing. Choosing the version
  by the consolidated date alone was wrong in both directions.
* **Footnotes limit warnings.** A footnote called from a warning line ("Solely for products which might be used for
  children under 3 years of age [and which remain in prolonged contact with the skin]", "only if the concentration
  exceeds 0,05 %", "not required if … 0,5 % or less and used only for product protection") is kept on that line and
  decides whether it is required for this product: yes, no, or **unknown** when the formula cannot say (the purpose of a
  UV filter). The product's "for children under 3" flag stands for "might be used for children under 3".
* **Editorial text is not a warning**: "Da stampare sull'etichetta:", "A decorrere dal …", "Modalità d'impiego:",
  letter lists, and a lead-in that introduces a quoted wording are removed. A word of five letters or more matches a
  label word one edit away with the same first letter, so a typo in the official Italian ("occhie") does not break it.
* **Rows the parser merged.** A range of letters ("(a) to (e):", "da a) a e):") applies to every letter; a run of labels
  inside a paragraph ("… immediatamente. a), c), d) Portare guanti") starts conditions only after ':' or '.' or when it
  lists several labels, so a quoted "(a)" stays text; sub-items "(a)(i) … (ii)" become line prefixes that tell general
  from professional use; rows with their own INCI and CAS become members of the entry (III/376 retinol, retinyl acetate,
  retinyl palmitate, each with its CAS); an entry listing substances with conditions of their own (V/3: the acid, then
  the salts) keeps per-row scope. A **structural check** compares, column by column, which conditions share the same
  text in English and in Italian: a qualifier on one row in one language and on every row in the other means one of the
  two was read wrongly, and that column's Italian wording is not used (`slice.scope_mismatch`; audited over the whole
  text as `italian_scope_mismatch`, empty for 2026). For III/297 the primary text itself puts the eye/oral exclusion on
  "(a) to (e)" in both languages; the Italian "Prodotti da non sciacquar" (V/1) and "Altri prodotti:" (V/35) are verbatim
  in the official Italian text, not a parser cut.
* **Group entries without INCI or CAS** (III/61 and III/62 amines, III/381 aluminium compounds): a member is matched by
  the group's own definition in the regulation's words (certain, e.g. "triethanolamine" for trialkanolamines) or sent to
  a person when it only may belong. Annex IV has CAS numbers for 11 of 154 entries in EUR-Lex; colorants are matched on
  the CI number the label gives. CosIng would fill the rest, but only as a file download; it was not fetched.
* **Names less specific than the annex name** ("Hydroxyapatite" for "Hydroxyapatite (nano)", "Citrus limon oil" for
  "Citrus Limon Peel Oil") may be another form of the substance: they are stored as `loose` and never match
  automatically, a person decides. Registry words in name cells (USAN, "See 219") are not names.
* **Refusing questions.** A limit or a label warning exists only for an annex entry, so a question that asks for one is
  answered only when it names a substance the loaded data knows; "maximum concentration of caffeine" names none and any
  passage with a number would be about another substance, so the desk refuses. A sentence must also carry the aspect
  asked (a number for a limit, a year for a date, a duration for "how long", an address or amount for contacts and
  prices). This rule is stated from what an answer is, not tuned on the dev questions.

## After the third blind holdout: exceptions to a prohibition, synonyms, strict names, the subject of a question

Holdout-3 was scored once on the round-2 code (rules only) and is diagnostic from now on: it is no longer blind. Each
class below was worked out from the regulation text; the dev cases are new `EXTRAS` in `pifdesk/synth/generate.py` and
new questions in `evals/dev/qa.json`, written from the text, not from holdout items.

* **An Annex II prohibition and its Annex III exception (Art. 14).** Art. 14(1)(a) prohibits the substances of Annex
  II; Art. 14(1)(b) allows a substance of Annex III only "within the restrictions laid down" there. An Annex II row
  whose chemical name says "except/with the exception of those listed in Annex III/V …" (II/1339 hydroquinone →
  III/14, "Artificial nail systems" only) therefore prohibits the substance **outside the scope of the excepted rows**.
  The rule in code (`checks.outside_exception`, `checks.exception_refs`): the Annex II entry is reported as
  `prohibited` when the product is certainly outside every excepted entry, i.e. none of the excepted row's product
  types covers the product, or the declared functions exclude the annex of the exception (Annex V means "as a
  preservative"). When the product may be inside, the excepted entry's own conditions decide; when it is outside, the
  excepted entry gives no limit of its own (it would be a limit on a use that is not allowed).
* **Product-type reading.** Bracketed exceptions inside one alternative ("Leave-on skin products (except face makeup,
  …) and leave on hair products (except spray/aerosol products)") are read per alternative (`producttype.covers_alternatives`).
  An "Other products" row is not used when an earlier row could not be read for this product (the earlier row may be
  the one that applies). New product words read from the rows themselves: fragrance, hand wash, shower gel/bath
  products, toothpaste, mouth rinse, talcum powder/powdery, adults, rinse-off/leave-on, mouth/hands, make-up remover.
* **Merged rows bind all their members.** III/286 (cetrimonium and steartrimonium salts) and III/70 (citral, geranial,
  neral) give conditions that name several members; such conditions are no longer scoped to the first substance
  (`eurlex.build_conditions`).
* **Warning scope written as a lead-in.** "For any toothpaste … the following labelling is obligatory" and "Per i
  dentifrici … è d'obbligo" bind the following lines only for the products, the concentration range ("between 0,1 and
  0,15 %", with the substance's own conversion factor when primary data gives one) and the age wording ("unless … for
  adults") they state (`checks.lead_in_scope`). Lines split by the parser ("… or" / lowercase continuation) are joined
  before matching.
* **Dates.** A new row or a new entry that applies after the product's date creates nothing, not even `unknown`
  (methyl salicylate III/324, kojic acid III/375, retinol III/376 before their application dates).
* **Synonyms by CAS, never automatic.** `data/eu/synonyms.json` holds the names PubChem lists for each CAS of the slice
  (PUG REST, see `data/SOURCES.md`); they are stored as `pubchem` identifiers. PubChem does not say which name is the
  INCI name, and depositors also list products and mangled spellings, so a match on a synonym goes to a person
  (doubtful), as does a translated Italian name. Annex II often gives only a chemical name: the first top-level name of
  the cell, without its exception clause and registry numbers, is now the ingredient's name (II/1666, II/677).
* **Strict automatic names.** A name is automatic only when, normalised, it equals an official name (INCI, chemical
  name, CI number, Italian cell) or a recorded synonym of exactly one entry. Generic words alone (oil, extract, salts,
  acid, olio, estratto) and partial matches go to a person; an ordinary ingredient that no annex entry regulates (Aqua,
  Glycerin) comes back `none`, silently. "BHA" is no longer a synonym of salicylic acid in the synthetic world (it is
  the INCI name of butylated hydroxyanisole).
* **The subject of a question must be in the corpus.** A question is refused when a named document or acronym (FDA,
  COSMOS, "2017/745", "SCCS … triclosan") or a content word of its subject does not occur in the loaded corpus (the
  regulation in both languages, the loaded SCCS opinions, entry names), or when it names another jurisdiction. When a
  passage is used, every named thing must appear in that passage. This is a check on what the data contains, not a
  list of refused topics; answerable questions whose words are in the regulation keep being answered.

## After the fourth blind holdout

Holdout-4 was scored once on the round-3 code (rules only): annex checks P 0.82, R 0.90; names 58 / 58 automatic right
and 1 wrong automatic match (a PubChem synonym); questions: 14 of 29 answerable refused, 4 of 5 silent refused, the
right source for 12 of 29. It is diagnostic from now on. Nothing below names a holdout item; each class was worked out
from the regulation and the spec, with dev cases generated from the loaded data.

**Causes.**

* *The answerer did not know what a question was about.* It ranked every passage of the corpus against the question's
  words and refused on a raw score. A question on one substance ("Qual è il limite dell'omosalato?") could be answered
  by an article sharing two words, or refused because a content word ("omosalato") is not in the regulation's prose.
  The refusals therefore swung with wording: two phrasings of one question fell on opposite sides of the threshold.
* *Refusal on unseen words was all-or-nothing.* One content word missing from the corpus refused the question, though
  an ingredient name, a translated name or an elided article ("dell'omosalato") is not prose.
* *Footnotes were not in the index.* "From 1 May 2025 …" lives in an entry's footnote; a date question could not find it.
  The Italian block of an entry also carried the English footnotes as if they were Italian.
* *A PubChem synonym of a merged row* could resolve automatically when the regulation printed the same string as a name
  of another entry of the same CAS.
* *Two-edit typos of long names* were not suggested ("Chhlorhexiine"), because the edit budget was one letter for every
  length.
* *Warnings that bind above a concentration* ("Above 2 %: Contains ammonia") were asked at any concentration, and a
  limit "as NH3" was `unknown` for ammonia itself, which is NH3.
* *Product-type vocabulary.* Annex IV's field of application ("Rinse-off products", "Not to be used in eye products",
  "Not to be used in products applied on mucous membranes") and product-type-dependent Annex III rows (ethoxydiglycol:
  rinse-off 10 %, other non-spray 2,6 %, not in eye or oral products) gave `unknown` where the text decides, and
  "Moved or deleted" rows still regulated.

**Fixes.**

* **The subject chooses the source** (`desk.entry_subject`, `desk.entry_answer`). An annex entry named by number
  ("voce 98 dell'allegato III", "V/29") is the subject; otherwise the ingredients the question names (the resolver, the
  longest naming span, CAS numbers, the elided article split off) give their current entries. The kind of fact asked
  (`desk.fact_of`: limit, product type, warning, date, status, SCCS opinion) keeps only the entries that state it;
  words for an annex ("come conservante" → V, "filtro UV" → VI, "colorante" → IV) narrow further; the product-type
  words of the question pick the condition. The answer quotes those lines, in the question's language.
* **Refuse on the missing fact, not on a score.** When the named substance's entries do not state the fact asked (a
  warning for V/29, a date for a row without one) the question is refused with the reason ("la voce non riporta quanto chiesto").
  An SCCS question is answered only from an opinion on that substance (`desk.opinion_answer`).
* **Articles.** A question that names an article or a part of Annex I is answered from it (`desk.article_refs`).
  Otherwise only article passages are candidates; the question is refused when more than 34 % of its content words are
  not in the corpus, or when the best passage covers less than 20 % of the question's words or shares fewer than two.
  These three thresholds were chosen on the calibration half of the generated set (below); a grid search there preferred
  no coverage threshold at all (156 vs 152 of 174 answered from the right source, the same 50 / 53 silent refused), and
  the more conservative setting was kept.
* **Footnotes and list names in the index** (`retrieval.entry_text`): each entry says which list it belongs to
  ("Elenco: sostanze vietate" / "List: prohibited substances") and carries its English footnotes as "Note: …" in the
  English block only.
* **Names** (`resolve.near`): one wrong letter from 6 characters, two from 8, always to a person with suggestions. A
  PubChem synonym is never automatic (property test over all 9 348 synonym-only keys, as written, upper and lower case).
* **Thresholds and species** (`checks.threshold_scope`, `checks.same_species`): a warning line that starts with a
  concentration binds only above it, with the species named after it; a limit "as X" needs no factor when the
  ingredient is X by name, by class or by its own molecular formula stored from PubChem by CAS (ammonia, NH3).
* **Field of application** (`producttype`): rinse-off, eye products and mucous membranes are read; a product applied on
  mucous membranes is the mouth and the lips, not the skin, hair or nails, and an eye product is `None` (only the rim
  of the eye is a mucous membrane), which is the one case the checker leaves `unknown`. "Moved or deleted" regulates
  nothing.

**The generated question set** (`pifdesk.synth.questions`, written to `evals/dev/qa-generated.json` with
`python -m pifdesk.synth.questions --out …`): 416 questions in Italian and English, the truth taken from the data's own
columns (an entry holds a fact when its column for it is filled), never from the desk's answer. Families: entry
questions by INCI, chemical, Italian name, CAS or entry number (limit, product types, warning, date, status, opinion);
near misses (the substance is there, the fact asked is not); substances the sources do not know; topics they do not
cover; 84 hand-written paraphrases of articles and Annex I. A hash of the subject splits it into calibration (227) and
test (189); two wordings of one subject never sit on both sides.

| test half (141 answerable, 48 silent) | round-3 code | round-4 code |
|---|---|---|
| answerable refused | 39 | 9 |
| silent refused | 40 | 47 |
| right source | 77 (0.55) | 122 (0.87) |

**Limits.** The circularity stays: the generated questions, their templates and their truth come from the same author as
the answerer, and the 84 article paraphrases were written while the article path was being changed. The calibration /
test split guards against tuning on the test half, not against the author's blind spots. A substance the resolver does
not find makes an entry question fall back to the article path, where it is usually refused. The answerer quotes; it
does not combine facts from two entries or answer "why".

## After the fifth blind holdout

Holdout-5 was scored once on the round-4 code (rules only): annex checks P 0.93, R 0.99; names 41 / 41 automatic right,
0 wrong; questions: 1 of 28 answerable refused, 7 of 8 silent refused, the right source for 23 of 28. It is diagnostic
from now on. Nothing below names a holdout item; each class was worked out from the regulation and the spec, and each
has a whole-slice test in `tests/test_round5.py` and a mutation.

**Causes.**

* *Another form of the same substance by CAS.* 2026 split silver into II/1727 (nano; massive), III/379 and IV/142
  (powder, 100 nm < d < 1 mm). All share CAS 7440-22-4. `Store.entries_of` joins entries by name and by CAS, so the
  colorant named "CI 77820" picked up the Annex II prohibition of the other forms and an Annex III condition, though the
  current Annex IV row governs a colorant named by its CI number or INCI name.
* *A row that depends on the function, with no function given.* A substance in both Annex III ("for purposes other than
  inhibiting the development of micro-organisms") and Annex V (climbazole: III/310 and V/32) was judged against the
  Annex III row and also reported `unknown` for the Annex V row: a condition the formula does not establish.
* *Lead-ins read in one language only.* "For toothpaste containing Triclosan the following labelling is obligatory: …"
  (V/25) and "For leave-on products designed for children under three years of age: …" (V/12a) were read as scope in
  Italian but not in English, or the reverse; the language that missed the lead-in asked for the warning in every
  product the row covers. 35 rows disagreed between the two readings.
* *Lines that are not a name.* "vedi specifica fornitore allegata", "q.b.", "Miscela di …", "A e/o B" were either
  `unlisted` or matched loosely; the spec says a line that is not an ingredient name is `unknown`.
* *Italian chemical names.* "acido cogico" is how Italian spells kojic acid; the translation table turned "acido X" into
  "X acid" but the English key ("cogic acid") does not exist, so the question fell to the article path.
* *Article paragraphs.* The article path chose the paragraph the hybrid ranking put first; sibling paragraphs share the
  heading and most of the words, and nothing asked whether the quoted sentence carried what was asked (a number of days,
  a purpose, an actor).

**Fixes.**

* **The entry that names the ingredient governs** (`checks.named_by_inci`, `checks.other_form_entry`, `EntryView.by_name`).
  An entry reached by CAS only, whose names state a physical form (nano, massive, colloidal, powder, fibres; Italian
  too) that neither the ingredient nor the entries naming it state, gives an `info` line ("Stesso numero CAS della voce
  … altra forma: verificare la forma e la dimensione delle particelle"), never a finding. The version is the one in
  force on the product's date (IV/142 from its 2026 date; the old row before).
* **Function-dependent rows** (`checks.function_entries`). An Annex III row "for purposes other than inhibiting …" whose
  substance has an Annex V row, or an Annex III row for the same substance and form as an Annex IV/V/VI row, applies
  only when the declared function is not the annex function; with no function given only the `unknown` of the
  function-bound annex remains.
* **Lead-ins in both languages** (`checks._LEAD_IN`, `checks._HEAD_IN`, `checks.lead_in_scope`): "For/Per (any, all,
  i, gli, qualsiasi) …", a product heading ending in a colon, "designed for children under N years", and the Italian
  preamble categories mapped to the product-type vocabulary ("da non sciacquare" → leave-on). Over the slice the Italian
  and English readings now agree for every row and product kind.
* **Not one ingredient** (`checks.not_one_ingredient`), read only for a line the resolver does not read with certainty:
  a reference to a document or an attachment, a quantity instead of a name (q.b., q.s., ad 100), a mixture (miscela,
  blend, mix), a placeholder (TBD, n.d., da definire, ???), alternatives (e/o, and/or, oppure) → `unknown` with the
  reason. Every name of the loaded annexes and of the synthetic world passes untouched.
* **Italian spelling** (`resolve.it_spelling`): the translated English key is also looked up by the spelling rules of
  Italian (ph→f, th→t, k→c, j→g, y→i, x→s, double letters single); the match is a suggestion, never automatic. A name
  written without the bracketed definition of its form ("Silver (nano)") is a less specific name: to a person, not
  `unlisted`.
* **Lettered rows bind the whole entry** (`checks.for_substance`): when lettered conditions carry different substance
  lists (III/24 of 2026, six zinc salts beside four product types), the letters are product types of the whole entry.
* **Paragraph choice** (`desk.answer`). New evidence aspects, each stated in words, not tuned: a count ("how many",
  "entro quanti giorni") needs a number that is not a year, a date or the number of an article, paragraph or annex
  ("without delay" is not a number of days); a "why" / "a che scopo" question needs a sentence of purpose ("in order to",
  "al fine di", "with the aim of"), which favours the numbered preamble points; a "who" / "chi" question needs an actor
  of the regulation; a fine or penalty needs an amount. A sentence that opens a list ("the following descriptors are
  used: — … CAS …") is read with its list. For a definition question, the passage that defines the very term asked
  (‘Oral product’ means …) gets a bonus (0.5; chosen on calibration, where 0 to 1 tied). Ordinary words of either
  language (adverbs, everyday verb forms: "dentro", "basta", "entrano", "meant") never count as an absent subject, and
  "fascicolo" is expanded to the regulation's "documentazione informativa". A grid over the document weight (0.5–2) and
  the rank penalty (0, 0.1) on calibration changed nothing, so the round-4 values stay.

**The generated question set** grew to 473: 45 paragraph-level questions (one paragraph among its siblings, purpose
questions, the definitions of the preamble) and 12 near-miss silent questions about articles (a number of days, years
of experience, a fine, a font size: facts the articles do not give). The first 416 are unchanged; the split is by
subject as before.

| test half (162 answerable, 53 silent) | round-4 code | round-5 code |
|---|---|---|
| answerable refused | 15 | 7 |
| silent refused | 48 | 50 |
| right source | 134 (0.83) | 140 (0.86) |

On the round-4 questions alone the test half went from 122 to 124 of 141 right source (answerable refused 9 → 7, silent
47 / 48 unchanged); calibration 155 → 157 of 174. Annex checks (72 / 72, 0 false alarms) and names (54 right alone, 0
wrong) are unchanged; the hand-written questions too (22 / 30 right source, 18 / 18 silent refused, 1 answerable refused).

**Whole-slice tests** (`tests/test_round5.py`): every Annex IV row and every row a later act replaced, with a compliant
product after its date, raises nothing (229 rows; the exceptions the spec states: a limit "as X" without a factor is
`unknown`; rows for non-oxidative hair dyes fit no product kind of the format, since `hair_dye` is an oxidative dye —
clarified in `evals/HOLDOUT_FORMAT.md`, no change in meaning; 3 rows have no name the resolver reads with certainty);
every form-specific entry against every other ingredient of its CAS; every substance in two of Annexes III–VI in every
product kind with no function; every warning lead-in in both languages and every product outside a lead-in's scope;
every name of the slice against the non-ingredient detector; every Italian name of the slice and 90+ adjective-first
forms ("acido X", "X di sodio") as question subjects.

**Limits.** The circularity stays: the new paragraph and silent questions were written by the author of the answerer,
while the article path was being changed; the split guards the test half from tuning, not from the author's blind
spots. Paraphrase is still word overlap: a question whose verbs differ from the text's ("chi deve tenere" / "la persona
responsabile tiene") can pick a sibling paragraph. Italian names shorter than five letters ("Rame") or longer than eight
words are not read as a question's subject. The "who" and "why" aspects can refuse a question whose answer names its
actor or purpose in words outside their lists.

## Reverse-engineering a label

Article 19(1)(g) gives order, not numbers: descending above 1 %, any order at or below 1 %, colorants at the end, and the
1 % line is not marked. For each possible position of the line the label is a set of linear constraints (a non-increasing
chain ≥ 1, the rest ≤ 1, colorants ≥ 0, sum 100, plus any bound a person states). Within one position, the extreme of an
ingredient is a one-dimensional problem: fix it at *t*, push every other value to its least (or greatest) order-compatible
value; the total is non-decreasing and piecewise linear in *t*, so the bound is found exactly at the breakpoints with
fractions. The interval is the union over positions; each bound comes with a **witness formula** that satisfies the label
and reaches it. The tests compare every bound with HiGHS (scipy's LP) on random labels and check every witness.

The honest result is that a label alone says little (the 5th ingredient can be anywhere from 0 to 20 %): the value is in
saying exactly how little, and in flagging which restricted substances *could* exceed their limit.

## Drafting and verification

The **rules drafter** writes fixed Italian sentences filled from the dossier: what Annex I asks for in each section, the
composition with each restricted ingredient's annex entry, the product type and the label's warnings, concentrations,
SCCS passages found through the graph (salicylic acid → SCCS/1601/18), the checks; and "dato non disponibile nel
fascicolo" where the sources are silent (stability, microbiology, impurities, exposure, undesirable effects).

The **verifier** keeps a sentence only if (1) it has a citation, (2) every cited source was retrieved for this dossier,
(3) every quote is in its cited text after normalising spaces and punctuation, (4) every number in the sentence appears
in a cited text or the cited place's label. It does **not** check that the quote supports the sentence: the evals show it
keeping every injected "claim without numbers citing an unrelated real passage", and the hostile test shows a planted
label sentence surviving because the claim quotes the label itself. That is the main limit of the draft layer, and the
reason each section waits for the assessor.

The **model drafter** uses the same JSON schema through a gateway: cassette first, model calls off unless
`PIF_MODEL_CALLS=1`, a spend cap per process, three providers over plain HTTP (Anthropic Messages with a JSON-schema output
format, OpenAI Chat Completions with a strict `json_schema` response format, Ollama `/api/chat` with `format`). None was
called live; they are tested against fake transports that check the request and return recorded response shapes. A
section the model cannot answer falls back to the rules drafter's.

## Retrieval

BM25 over folded tokens, plus hashed character 3-5-grams (a deterministic stand-in for embeddings, catching
"fenossietanolo"/"phenoxyethanol"-style variants, not meaning), fused by adding max-normalised scores (BM25 weight 1,
n-grams 0.35: reciprocal-rank fusion let long, similar-looking annex rows bury a strong lexical hit), then one step of graph
expansion. Entry documents are rendered as labelled lines so a quote is a clean line ("Concentrazione massima: 1,0 %").
On the 24 answerable dev questions BM25 and the hybrid find the expected source in the top 5 for 23, n-grams for 22.

The rules answerer (no model) adds to the search the ingredient names the question gives in Italian or another form
("omosalato" → Homosalate) and the regulation's own words for everyday ones ("da risciacquare" → "da sciacquare",
"si intende per" → "significa"); it quotes the sentence with the best share of the question's words plus the source's
hybrid score (weight 2, minus 0.1 per rank); it refuses when that sentence holds under 25 % or fewer than two of the
question's words, and, when the question names a substance, it quotes only a passage that names it. These constants
were tuned on `evals/dev/qa.json` only (18 / 24 right source, 5 / 6 refusals, against 14 / 24 and 5 / 6 before), so the
dev number is optimistic.

## The run: an explicit state machine

`intake → resolve (wait) → check → retrieve → draft → verify → review (wait) → done`, checkpointed in one SQLite row after
each step. Seven steps in a line and two human waits are plainer as code than as a graph framework (quote-desk shows the
framework where its routing and sub-graphs earn their keep). The crash test stops a run before the draft step, closes the
database, opens a new desk on the same file and resumes: only the unfinished step runs again.

## People, the log, the demo

* Every decision (ingredient confirmed or declared unidentifiable, section accepted/edited/rejected, export) is a row in
  an append-only audit table: SQLite triggers refuse UPDATE and DELETE while the workspace exists, and each row hashes
  the previous one. Tampering with a copy (trigger dropped) is detected by `audit.verify`.
* Demo mode gives each visitor an isolated workspace (an unguessable id in an HttpOnly, SameSite=Strict cookie), seeded
  with synthetic products and deleted after two idle hours; new workspaces are rate-limited per address and capped in
  total. Without demo mode there is one shared workspace and **no accounts**: put it behind your own authentication.
* Every form carries a CSRF token bound to the workspace (HMAC); the JSON check API wants it in a header.

## The console

Server-rendered Jinja, IBM Plex, Lucide icons, its own token palette: white ground, graphite text, one accent (sage green,
hue 155, chosen to differ from the indigo/petrol/magenta of the author's other tools), red/amber/graphite only for the
three statuses — "nessun problema rilevato" is graphite, never green, so that nothing looks like a seal of approval.
Charts are SVG drawn on the server. The graph is drawn as an indented tree (one row per node, labels cut to the width
left on their row, amending acts shown by number, full titles in a tooltip and in the side panel): a radial layout put
labels on top of each other at 1280 px and shrank them to 6 px at 375 px. The same layout function exists in Python and in
the JS module; tests check on all 79 graphs around the demo products that both produce the same drawing and that no two
labels intersect, and the e2e check measures the served SVG. The CSP is `script-src 'none'` on every page except two that load the one
self-hosted ES module with a per-request nonce and a sha384 integrity hash: the formula editor (live check while typing)
and the graph walk. Both pages work without it.

## Deploy path (not deployed)

`deploy/aws/` is Terraform for ECS Fargate behind an ALB (HTTPS when a certificate is given), the container read-only as
uid 10001 with a task-local volume for `/tmp`, an immutable-tag ECR repository, a private versioned encrypted S3 bucket
for the EU documents with a TLS-only policy, and a task role that can only read that bucket. The container does not read
the bucket yet (the slice is baked into the image). `terraform validate` was not run here (no binary); the files are parsed
and their key settings asserted by `tests/test_sources_deploy.py`, and CI has a `terraform validate` job that has never run.

## Live evaluation (prepared, not run)

`pifdesk/live.py` runs the same inputs through a real model and through the rules. It is built so that a person with a key
can spend a bounded amount once and the numbers can then be replayed forever: worst-case estimate and refusal before
anything is sent; a reservation per call in a ledger shared by all processes (settled at the real cost; a timeout is
charged at its worst case because it may have been processed); extended thinking explicitly disabled, because a model
that thinks inside `max_tokens` can return nothing — an empty or truncated answer is a counted failure, never an answer;
retries with backoff for 429 and 5xx; every response, failures included, in a cassette so `--verify` recomputes the results
offline. The router asks the bigger model only where the small one failed or its output did not survive the verifier.
Real-model drafts have no truth: the results say what the verifier kept, not what is right.
