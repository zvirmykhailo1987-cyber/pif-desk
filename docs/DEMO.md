# Five-minute tour

Start it locally (no key, no network needed once installed):

```bash
pip install -c requirements.lock -e .
PIF_COOKIE_SECURE=0 python -m uvicorn pifdesk.web:create_app --factory --port 8165
# open http://127.0.0.1:8165  (the session gets ten synthetic products of its own)
```

**1. Panoramica (30 s).** Ten synthetic products and the code's verdict for today: «Non conforme», «Da verificare» or
«Nessun problema rilevato» — never «conforme». The bars count findings by class.

**2. The law at a date (60 s).** Open *Prodotti*, then *Gel unghie UV …*. Today it is **Non conforme**: TPO
(trimethylbenzoyl diphenylphosphine oxide) is in Annex II, entry 1731, flagged CMR because the act that put it there is an
Article 15 act. Set the date to **2025-01-15** and recompute: TPO is now governed by Annex III/311 (artificial nail systems,
5 %, professional use) and what is missing are its warnings — compared in English, and the page says so, because only the
newer consolidated text was loaded in Italian. *Versioni* shows the 14 entries that changed and the 4 that closed between
the two loaded versions.

**3. A formula of your own (60 s).** *Nuova formula*: type `Salicylic Acid; 2,5; esfoliante` into the face-cream example and
watch the live check (the one script of the console) report **Oltre il limite** — Annex III/98 (b), 2,0 % for "other
products"; change the function to `conservante` and the limit becomes Annex V/3 (0,5 %). Write `Clorphenesin; 0,2;
conservante` (a typo): **Non determinabile** — the code proposes Chlorphenesin but does not decide.

**4. The draft dossier (90 s).** Save, then *Prepara la bozza*. The run stops at *Identificazione ingredienti*: confirm
Chlorphenesin. The draft appears: the PIF checklist of Art. 11(2) (description present; safety report in draft; GMP,
claims and animal-testing data missing) and the ten Part A sections, each sentence with its source and verbatim quote.
Sections whose sources are silent say «Dato non disponibile nel fascicolo». Accept, edit or reject each section; export
HTML or DOCX — both stamped «BOZZA — non è una valutazione della sicurezza».

**5. A competitor's label (30 s).** *Etichetta* with the sample INCI list: the possible concentration range of every
ingredient, the witness formula that reaches each maximum, and which restricted substances *could* exceed their limit
(Salicylic Acid, Phenoxyethanol), drawn against the annex limit. Add `Phenoxyethanol <= 1` as an assumption and see what
it buys.

**6. Where it came from (30 s).** *Registro* shows every decision of this session in a hash chain («Catena integra»);
*Grafo* walks ingredient → CAS → annex entry → amending act → SCCS opinion; *Normativa* answers «Per quanto tempo va
conservato il fascicolo informativo?» with Art. 11(1), and refuses «Qual è il prezzo medio di uno shampoo?»; *Qualità*
shows how all this was measured and why the numbers are a regression net, not a proof.

The same functions are in the command line (`pif-desk check | label | ingredient | ask | law | draft`) and in the MCP
server (`python -m pifdesk.mcp_server`: `lookup_ingredient`, `check_formula`, `explain_limit`, `search_regulation`,
`graph_neighbors`, `law_version_at`, all read-only).
