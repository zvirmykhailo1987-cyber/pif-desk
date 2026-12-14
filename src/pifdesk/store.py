# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""The SQLite store: reference data (versions of the law, annex entries, acts, paragraphs, opinions, ingredients) and the
per-workspace data (products, runs, decisions, the audit log).

Loading is incremental and never overwrites: loading a consolidated version compares every annex entry with the version
of it that is open; an unchanged entry is only marked as seen, a changed one closes the open version (``valid_to``) and
opens a new one, an entry the new text no longer has is closed. Each load writes a row to ``load_log``. Versions must be
loaded oldest first; loading one again changes nothing.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pifdesk.paths import EU
from pifdesk.textnorm import fold, inci_key

SCHEMA = """
CREATE TABLE IF NOT EXISTS load_log(load_id INTEGER PRIMARY KEY, source TEXT, version TEXT, loaded_at TEXT,
    inserted INT, changed INT, closed INT, unchanged INT);
CREATE TABLE IF NOT EXISTS law_version(celex TEXT PRIMARY KEY, version_date TEXT, title TEXT, load_id INT);
CREATE TABLE IF NOT EXISTS annex_count(law TEXT, annex TEXT, loaded INT, full INT, PRIMARY KEY(law, annex));
CREATE TABLE IF NOT EXISTS law_audit(law TEXT PRIMARY KEY, audit TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS act(celex TEXT PRIMARY KEY, marker TEXT, title TEXT, full_title TEXT, oj_date TEXT, cmr INT);
CREATE TABLE IF NOT EXISTS entry(id INTEGER PRIMARY KEY, annex TEXT, ref TEXT, UNIQUE(annex, ref));
CREATE TABLE IF NOT EXISTS entry_version(id INTEGER PRIMARY KEY, entry_id INT REFERENCES entry(id), valid_from TEXT,
    valid_to TEXT, first_seen TEXT, last_seen TEXT, marker TEXT, act_celex TEXT, note TEXT, hash TEXT, data TEXT);
CREATE INDEX IF NOT EXISTS ev_entry ON entry_version(entry_id);
CREATE TABLE IF NOT EXISTS paragraph(pid TEXT, lang TEXT, law TEXT, place TEXT, text TEXT, PRIMARY KEY(pid, lang, law));
CREATE TABLE IF NOT EXISTS opinion(ref TEXT PRIMARY KEY, substance TEXT, title TEXT, url TEXT, cas TEXT);
CREATE TABLE IF NOT EXISTS sccs(pid TEXT PRIMARY KEY, opinion TEXT, n INT, page INT, text TEXT);
CREATE TABLE IF NOT EXISTS ingredient(id INTEGER PRIMARY KEY, name TEXT, key TEXT UNIQUE, origin TEXT);
CREATE TABLE IF NOT EXISTS ident(ingredient_id INT, entry_id INT, kind TEXT, value TEXT, key TEXT);
CREATE INDEX IF NOT EXISTS ident_key ON ident(key);
CREATE TABLE IF NOT EXISTS ingredient_entry(ingredient_id INT, entry_id INT, PRIMARY KEY(ingredient_id, entry_id));
CREATE TABLE IF NOT EXISTS ingredient_opinion(ingredient_id INT, opinion TEXT, PRIMARY KEY(ingredient_id, opinion));

CREATE TABLE IF NOT EXISTS workspace(id TEXT PRIMARY KEY, kind TEXT, created TEXT, last_seen TEXT);
CREATE TABLE IF NOT EXISTS product(id INTEGER PRIMARY KEY, ws TEXT, code TEXT, name TEXT, kind TEXT, flags TEXT,
    label_it TEXT, inci_label TEXT, formula TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS run(id INTEGER PRIMARY KEY, ws TEXT, product_id INT, at_date TEXT, step TEXT, status TEXT,
    state TEXT, updated TEXT);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, ws TEXT, at TEXT, actor TEXT, action TEXT, payload TEXT,
    prev TEXT, hash TEXT);
CREATE INDEX IF NOT EXISTS audit_ws ON audit(ws, id);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit BEGIN
    SELECT RAISE(ABORT, 'the audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit
    WHEN (SELECT 1 FROM workspace WHERE id = OLD.ws) IS NOT NULL BEGIN
    SELECT RAISE(ABORT, 'the audit log is append-only'); END;
"""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# Group entries of Annex III name a class of substances, not one substance, and give no CAS or INCI name
# (III/62 'Trialkylamines, trialkanolamines and their salts', III/381 'Aluminium-containing ingredients with the
# exception of …'). A formula name is put in the group only by the class the regulation's own words define: a
# systematic name that IS a member ('Triethanolamine' is a trialkanolamine, 'Aluminum Chlorohydrate' contains
# aluminium) is certain; a name that only mentions the class (a TEA salt, an aluminium lake or complex, which may be
# one of the excepted entries) goes to a person.
GROUPS: list[tuple[str, str, str, str]] = [
    (
        "III", "61",
        r"^(?:mono)?(?:ethanol|isopropanol|propanol)amine$|^mea$|^mipa$",
        r"^mea[- ]|\bmonoalkanolamine|\bethanolamine\b",
    ),
    (
        "III", "62",
        r"^tri(?:ethanol|isopropanol|propanol|butanol)amine$|^tri(?:methyl|ethyl|propyl|butyl)amine$|^tea$|^tipa$",
        r"^tea[- ]|\btrialkanolamine|\btriethanolamine\b",
    ),
    (
        "III", "381",
        r"^alumin(?:i)?um (?:chloride|chlorohydrate|sesquichlorohydrate|sulfate|sulphate|lactate|citrate|acetate|formate)$",
        r"\balumin(?:i)?um\b",
    ),
]  # fmt: skip


LEGAL_KEYS = ("annex", "ref", "chemical_name", "inci", "cas", "ec", "marker", "note", "colour", "applies")
LEGAL_CONDITION_KEYS = ("label", "product_type", "max_text", "other", "warning", "substances", "substance_cas")


def content_hash(data: dict[str, Any]) -> str:
    """Hash of the legal content in the language of reference (English); translations attached to it are not part of it."""
    legal = {k: data.get(k) for k in LEGAL_KEYS}
    legal["conditions"] = [{k: c.get(k) for k in LEGAL_CONDITION_KEYS} for c in data.get("conditions") or []]
    return hashlib.sha256(json.dumps(legal, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:20]


@dataclass
class EntryView:
    """One annex entry as it stands in one version."""

    entry_id: int
    annex: str
    ref: str
    valid_from: str
    valid_to: str | None
    marker: str
    act_celex: str
    note: str
    data: dict[str, Any]
    act_title: str = ""
    cmr: bool = False
    applies_from: str = ""  # products placed on the market from this date follow this version (a footnote's date)
    by_name: bool = True  # the ingredient reached this entry by one of its names, not only by a CAS number they share

    @property
    def key(self) -> str:
        return f"{self.annex}/{self.ref}"

    @property
    def name(self) -> str:
        inci = str(self.data.get("inci") or "").split(";")[0].strip()
        if self.annex == "IV" and inci and inci[0].isdigit():
            return f"CI {inci}"
        return inci or str(self.data.get("chemical_name") or "")[:120]

    @property
    def conditions(self) -> list[dict[str, Any]]:
        return list(self.data.get("conditions") or [])


@dataclass
class Store:
    path: str = ":memory:"
    db: sqlite3.Connection = field(init=False)
    lock: threading.RLock = field(default_factory=threading.RLock)

    def __post_init__(self) -> None:
        self.db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        if self.path != ":memory:":
            self.db.execute("PRAGMA journal_mode = WAL")
        self.db.executescript(SCHEMA)

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield self.db
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
            self.db.execute("COMMIT")

    def q(self, sql: str, args: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with self.lock:
            return list(self.db.execute(sql, args))

    def one(self, sql: str, args: tuple[Any, ...] = ()) -> sqlite3.Row | None:
        rows = self.q(sql, args)
        return rows[0] if rows else None

    # ── loading ───────────────────────────────────────────────────────────────────────────────────────────────────

    def loaded_versions(self) -> list[sqlite3.Row]:
        return self.q("SELECT * FROM law_version ORDER BY version_date")

    def load_regulation(self, doc: dict[str, Any]) -> dict[str, int]:
        """Load one consolidated version (a ``data/eu/regulation-*.json`` document). Idempotent, oldest first."""
        celex, vdate = doc["celex"], doc["version_date"]
        if self.one("SELECT 1 FROM law_version WHERE celex = ?", (celex,)):
            return {"inserted": 0, "changed": 0, "closed": 0, "unchanged": 0, "skipped": 1}
        latest = self.one("SELECT max(version_date) AS d FROM law_version")
        if latest and latest["d"] and latest["d"] > vdate:
            raise ValueError(f"{celex} is older than a version already loaded ({latest['d']}); load versions oldest first")
        counts = {"inserted": 0, "changed": 0, "closed": 0, "unchanged": 0}
        with self.tx() as db:
            cur = db.execute(
                "INSERT INTO load_log(source, version, loaded_at, inserted, changed, closed, unchanged) VALUES (?,?,?,0,0,0,0)",
                (doc.get("source", ""), celex, now()),
            )
            load_id = cur.lastrowid
            for a in doc["amendments"]:
                db.execute(
                    "INSERT OR REPLACE INTO act VALUES (?,?,?,?,?,?)",
                    (a["celex"], a["marker"], a["title"], a.get("full_title", ""), a.get("oj_date", ""), int(bool(a.get("cmr")))),
                )
            markers = {a["marker"]: a["celex"] for a in doc["amendments"]}
            markers.setdefault("B", "32009R1223")
            seen: set[int] = set()
            for e in doc["entries"]:
                row = db.execute("SELECT id FROM entry WHERE annex = ? AND ref = ?", (e["annex"], e["ref"])).fetchone()
                eid = (
                    row["id"]
                    if row
                    else db.execute("INSERT INTO entry(annex, ref) VALUES (?,?)", (e["annex"], e["ref"])).lastrowid
                )
                assert eid is not None
                seen.add(eid)
                h = content_hash(e)
                open_v = db.execute(
                    "SELECT id, hash FROM entry_version WHERE entry_id = ? AND valid_to IS NULL", (eid,)
                ).fetchone()
                if open_v and open_v["hash"] == h:
                    # same legal text: only the attached translation may be newer
                    db.execute(
                        "UPDATE entry_version SET last_seen = ?, data = ? WHERE id = ?",
                        (celex, json.dumps(e, ensure_ascii=False), open_v["id"]),
                    )
                    counts["unchanged"] += 1
                    continue
                if open_v:
                    db.execute("UPDATE entry_version SET valid_to = ? WHERE id = ?", (vdate, open_v["id"]))
                    counts["changed"] += 1
                else:
                    counts["inserted"] += 1
                db.execute(
                    "INSERT INTO entry_version(entry_id, valid_from, valid_to, first_seen, last_seen, marker, act_celex, note,"
                    " hash, data) VALUES (?,?,NULL,?,?,?,?,?,?,?)",
                    (eid, vdate, celex, celex, e["marker"], markers.get(e["marker"], ""), e.get("note", ""), h,
                     json.dumps(e, ensure_ascii=False)),
                )  # fmt: skip
            for r in db.execute("SELECT id, entry_id FROM entry_version WHERE valid_to IS NULL").fetchall():
                if r["entry_id"] not in seen:
                    db.execute("UPDATE entry_version SET valid_to = ? WHERE id = ?", (vdate, r["id"]))
                    counts["closed"] += 1
            for lang, key in (("en", "paragraphs"), ("it", "paragraphs_it")):
                for p in doc.get(key, []):
                    db.execute(
                        "INSERT OR REPLACE INTO paragraph VALUES (?,?,?,?,?)", (p["pid"], lang, celex, p["where"], p["text"])
                    )
            db.execute("INSERT INTO law_version VALUES (?,?,?,?)", (celex, vdate, doc.get("title", ""), load_id))
            db.execute("INSERT OR REPLACE INTO law_audit VALUES (?,?)", (celex, json.dumps(doc.get("audit") or {})))
            full = (doc.get("audit") or {}).get("entries_by_annex", {})
            loaded: dict[str, int] = {}
            for e in doc["entries"]:
                loaded[e["annex"]] = loaded.get(e["annex"], 0) + 1
            for annex in sorted(set(full) | set(loaded)):
                db.execute(
                    "INSERT OR REPLACE INTO annex_count VALUES (?,?,?,?)", (celex, annex, loaded.get(annex, 0), full.get(annex))
                )
            db.execute(
                "UPDATE load_log SET inserted=?, changed=?, closed=?, unchanged=? WHERE load_id=?",
                (counts["inserted"], counts["changed"], counts["closed"], counts["unchanged"], load_id),
            )
        self.rebuild_identity()
        return counts

    def load_sccs(self, opinions: list[dict[str, Any]]) -> int:
        n = 0
        with self.tx() as db:
            for o in opinions:
                db.execute(
                    "INSERT OR REPLACE INTO opinion VALUES (?,?,?,?,?)",
                    (o["ref"], o["substance"], o["title"], o["url"], json.dumps(o.get("cas", []))),
                )
                for p in o["paragraphs"]:
                    db.execute(
                        "INSERT OR REPLACE INTO sccs VALUES (?,?,?,?,?)", (p["pid"], o["ref"], p["n"], p["page"], p["text"])
                    )
                    n += 1
        self.rebuild_identity()
        return n

    def add_synthetic_ingredients(self, items: list[dict[str, Any]]) -> None:
        """Ingredients the annexes do not list (water, glycerin...), from the synthetic world: marked as such."""
        with self.tx() as db:
            for it in items:
                k = inci_key(it["inci"])
                row = db.execute("SELECT id FROM ingredient WHERE key = ?", (k,)).fetchone()
                if row is None and it.get("cas"):  # a name of an annex ingredient: attach it there, through the CAS number
                    row = db.execute(
                        "SELECT i.id FROM ident d JOIN ingredient i ON i.id = d.ingredient_id WHERE d.kind = 'cas' AND d.key = ?"
                        " AND i.origin = 'annex' ORDER BY i.id LIMIT 1",
                        (it["cas"][0],),
                    ).fetchone()
                if row is None and it.get("attach_only"):
                    continue  # a name for an annex ingredient that is not in the loaded slice: nothing to attach to
                iid = (
                    row["id"]
                    if row
                    else db.execute(
                        "INSERT INTO ingredient(name, key, origin) VALUES (?,?,?)", (it["inci"], k, "synthetic")
                    ).lastrowid
                )
                db.execute("DELETE FROM ident WHERE ingredient_id = ? AND entry_id IS NULL", (iid,))
                for kind, values in (("inci", [it["inci"]]), ("cas", it.get("cas", [])), ("synonym", it.get("synonyms", []))):
                    for v in values:
                        db.execute("INSERT INTO ident VALUES (?,?,?,?,?)", (iid, None, kind, v, ident_key(kind, v)))

    def add_synonyms(self, doc: dict[str, Any]) -> int:
        """Names PubChem gives a CAS number, as identifiers of kind 'pubchem' of the ingredients that CAS number is
        attached to (never an automatic match: the resolver offers them to a person). A name that is already an
        identifier of the ingredient is not repeated."""
        n = 0
        with self.tx() as db:
            db.execute("DELETE FROM ident WHERE kind = 'pubchem'")
            for cas, got in (doc.get("by_cas") or {}).items():
                if not got:
                    continue
                ids = {
                    r["ingredient_id"]
                    for r in db.execute(
                        "SELECT DISTINCT ingredient_id FROM ident WHERE kind = 'cas' AND key = ? AND ingredient_id IS NOT NULL",
                        (cas,),
                    )
                }
                for iid in ids:
                    have = {r["key"] for r in db.execute("SELECT key FROM ident WHERE ingredient_id = ?", (iid,))}
                    for name in got.get("synonyms") or []:
                        k = inci_key(name)
                        if len(k) >= 4 and k not in have:
                            have.add(k)
                            db.execute("INSERT INTO ident VALUES (?,?,?,?,?)", (iid, None, "pubchem", name, k))
                            n += 1
        return n

    def rebuild_identity(self) -> None:
        """Ingredients and identifiers from the annex entries (every version), and links to opinions by CAS."""
        with self.tx() as db:
            db.execute("DELETE FROM ident WHERE entry_id IS NOT NULL")
            db.execute("DELETE FROM ingredient_entry")
            db.execute("DELETE FROM ingredient_opinion")
            rows = db.execute(
                "SELECT e.id AS eid, e.annex, ev.data FROM entry e JOIN entry_version ev ON ev.entry_id = e.id ORDER BY ev.id"
            ).fetchall()
            pending: list[tuple[int, int | None, set[str], dict[str, Any]]] = []
            groups = {(an, ref) for an, ref, _c, _d in GROUPS}
            for r in rows:
                d = json.loads(r["data"])
                names = entry_names(r["annex"], d)
                if not names and (r["annex"], d.get("ref")) in groups:
                    # a group entry with a name too long to be one: it stands as 'the group of entry III/381'
                    names = [f"Gruppo della voce {r['annex']}/{d.get('ref')}"]
                cas = list(d.get("cas") or [])
                ids: list[int] = []
                for n in names:
                    k = inci_key(n)
                    if len(k) < 3:
                        continue
                    got = db.execute("SELECT id FROM ingredient WHERE key = ?", (k,)).fetchone()
                    iid = (
                        got["id"]
                        if got
                        else db.execute("INSERT INTO ingredient(name, key, origin) VALUES (?,?,?)", (n, k, "annex")).lastrowid
                    )
                    assert iid is not None
                    ids.append(iid)
                    db.execute("INSERT OR IGNORE INTO ingredient_entry VALUES (?,?)", (iid, r["eid"]))
                    db.execute("INSERT INTO ident VALUES (?,?,?,?,?)", (iid, r["eid"], "inci", n, k))
                pending.append((r["eid"], ids[0] if ids else None, {inci_key(n) for n in names}, d))
                pairs: list[tuple[int | None, str]] = []
                members = d.get("members") or [d]
                by_key = dict(zip((inci_key(n) for n in names), ids, strict=False))
                for m in members:
                    # each substance row of the entry pairs its own names with its own CAS numbers (III/376: retinyl
                    # acetate 127-47-9 on its row), so a CAS number never lands on the wrong name of the entry
                    m_ids = [by_key[k] for k in (inci_key(n) for n in entry_names(r["annex"], {**d, **m})) if k in by_key]
                    m_cas = list(m.get("cas") or [])
                    if len(m_ids) == 1:
                        pairs += [(m_ids[0], c) for c in m_cas]
                    elif m_ids and len(m_ids) == len(m_cas):
                        pairs += list(zip(m_ids, m_cas, strict=True))
                    else:
                        pairs += [(None, c) for c in m_cas]
                pairs += [(None, c) for c in cas if c not in {x for _, x in pairs}]
                for iid_or_none, c in pairs:
                    db.execute("INSERT INTO ident VALUES (?,?,?,?,?)", (iid_or_none, r["eid"], "cas", c, ident_key("cas", c)))
                for ec in d.get("ec") or []:
                    db.execute(
                        "INSERT INTO ident VALUES (?,?,?,?,?)", (ids[0] if len(ids) == 1 else None, r["eid"], "ec", ec, ec)
                    )
            # second pass, once every INCI name exists: the names the chemical-name cells give. A variant that IS another
            # entry's INCI name links this entry to that ingredient (Annex II names hydroquinone by its chemical name).
            # English cells first; a translated cell never takes a name the English text already gave another entry
            # (the official Italian VI/9 cell ends in '/Avobenzone', which the English text gives to VI/8).
            claimed: dict[str, int] = {}
            names_by_id = {r["id"]: r["name"] for r in db.execute("SELECT id, name FROM ingredient").fetchall()}
            for kind in ("chem", "it"):
                for eid, owner, known, d in pending:
                    cell = d.get("chemical_name" if kind == "chem" else "chemical_name_it")
                    for variant in name_variants(str(cell or ""))[:12]:
                        k = inci_key(variant)
                        if len(k) < 4 or k in known or (kind == "it" and claimed.get(k, eid) != eid):
                            continue
                        claimed.setdefault(k, eid)
                        known.add(k)
                        same = db.execute("SELECT id FROM ingredient WHERE key = ?", (k,)).fetchone()
                        target = same["id"] if same else owner
                        if same:
                            db.execute("INSERT OR IGNORE INTO ingredient_entry VALUES (?,?)", (same["id"], eid))
                        owner_name = names_by_id.get(owner, "") if owner is not None else ""
                        loose = not same and bool(owner_name) and less_specific(variant, owner_name)
                        db.execute("INSERT INTO ident VALUES (?,?,?,?,?)", (target, eid, "loose" if loose else kind, variant, k))
            for o in db.execute("SELECT ref, cas FROM opinion").fetchall():
                for c in json.loads(o["cas"]):
                    for i in db.execute(
                        "SELECT DISTINCT ingredient_id FROM ident WHERE key = ? AND ingredient_id IS NOT NULL", (c,)
                    ):
                        db.execute("INSERT OR IGNORE INTO ingredient_opinion VALUES (?,?)", (i["ingredient_id"], o["ref"]))

    # ── reading ───────────────────────────────────────────────────────────────────────────────────────────────────

    def group_rules(self) -> list[tuple[str, int, re.Pattern[str], re.Pattern[str]]]:
        """(entry key, ingredient standing for the group, certain pattern, doubtful pattern) of the group entries
        loaded (any version)."""
        out = []
        for annex, ref, certain, doubtful in GROUPS:
            r = self.one(
                "SELECT ie.ingredient_id FROM entry e JOIN ingredient_entry ie ON ie.entry_id = e.id"
                " WHERE e.annex = ? AND e.ref = ? ORDER BY ie.ingredient_id LIMIT 1",
                (annex, ref),
            )
            if r:
                out.append((f"{annex}/{ref}", r["ingredient_id"], re.compile(certain), re.compile(doubtful)))
        return out

    def law_at(self, date: str) -> sqlite3.Row | None:
        """The latest loaded consolidated version dated on or before ``date``; None before the first one."""
        return self.one("SELECT * FROM law_version WHERE version_date <= ? ORDER BY version_date DESC LIMIT 1", (date,))

    def entries_of(self, ingredient_id: int, date: str) -> list[EntryView]:
        """Annex entries of an ingredient as they stood on ``date`` (nothing before the first loaded version): the entries
        that name it, and the entries that list one of its CAS numbers under another name (Annex II often names a
        substance by its chemical name: '1,4-Dihydroxybenzene (Hydroquinone)' is CAS 123-31-9, like Annex III's
        'Hydroquinone')."""
        if self.law_at(date) is None:
            return []
        rows = self.q(
            "SELECT e.id AS eid, e.annex, e.ref, ev.*, a.title AS act_title, a.cmr FROM entry e"
            " JOIN entry_version ev ON ev.entry_id = e.id LEFT JOIN act a ON a.celex = ev.act_celex"
            " WHERE e.id IN (SELECT entry_id FROM ingredient_entry WHERE ingredient_id = ?"
            "   UNION SELECT x.entry_id FROM ident x WHERE x.kind = 'cas' AND x.entry_id IS NOT NULL AND x.key IN"
            "     (SELECT key FROM ident WHERE ingredient_id = ? AND kind = 'cas'))"
            " ORDER BY e.annex, e.ref, ev.valid_from",
            (ingredient_id, ingredient_id),
        )
        by_entry: dict[int, list[EntryView]] = {}
        for r in rows:
            by_entry.setdefault(r["eid"], []).append(view(r))
        named = {r["entry_id"] for r in self.q("SELECT entry_id FROM ingredient_entry WHERE ingredient_id = ?", (ingredient_id,))}
        out = [v for versions in by_entry.values() if (v := applicable(versions, date)) is not None]
        for v in out:
            v.by_name = v.entry_id in named
        return sorted(out, key=lambda v: (v.annex, v.ref))

    def entry(self, annex: str, ref: str, date: str | None = None) -> EntryView | None:
        head = (
            "SELECT e.id AS eid, e.annex, e.ref, ev.*, a.title AS act_title, a.cmr FROM entry e"
            " JOIN entry_version ev ON ev.entry_id = e.id LEFT JOIN act a ON a.celex = ev.act_celex WHERE e.annex = ? AND e.ref = ?"
        )
        if date:
            r = self.one(
                head + " AND ev.valid_from <= ? AND (ev.valid_to IS NULL OR ev.valid_to > ?) ORDER BY ev.valid_from DESC LIMIT 1",
                (annex, ref, date, date),
            )
        else:
            r = self.one(head + " AND ev.valid_to IS NULL ORDER BY ev.valid_from DESC LIMIT 1", (annex, ref))
        return view(r) if r else None

    def entry_history(self, annex: str, ref: str) -> list[EntryView]:
        rows = self.q(
            "SELECT e.id AS eid, e.annex, e.ref, ev.*, a.title AS act_title, a.cmr FROM entry e"
            " JOIN entry_version ev ON ev.entry_id = e.id LEFT JOIN act a ON a.celex = ev.act_celex"
            " WHERE e.annex = ? AND e.ref = ? ORDER BY ev.valid_from",
            (annex, ref),
        )
        return [view(r) for r in rows]

    def ingredient(self, iid: int) -> sqlite3.Row | None:
        return self.one("SELECT * FROM ingredient WHERE id = ?", (iid,))

    def idents(self, iid: int) -> list[sqlite3.Row]:
        return self.q("SELECT DISTINCT kind, value FROM ident WHERE ingredient_id = ? ORDER BY kind, value", (iid,))

    def opinions_of(self, iid: int) -> list[sqlite3.Row]:
        return self.q(
            "SELECT o.* FROM ingredient_opinion io JOIN opinion o ON o.ref = io.opinion WHERE io.ingredient_id = ?", (iid,)
        )

    def coverage(self, law: str) -> dict[str, tuple[int, int | None]]:
        """Per annex: (entries loaded, entries in the whole consolidated text) for one law version."""
        return {
            r["annex"]: (int(r["loaded"]), r["full"])
            for r in self.q("SELECT * FROM annex_count WHERE law = ? ORDER BY annex", (law,))
        }

    def audit_of(self, law: str) -> dict[str, Any]:
        """The parser's structural check over EVERY entry of the full text (not only the slice): duplicate references,
        lettered conditions out of order, limits it could not read, entries marked deleted or moved."""
        r = self.one("SELECT audit FROM law_audit WHERE law = ?", (law,))
        out: dict[str, Any] = json.loads(r["audit"]) if r else {}
        return out

    def counts(self) -> dict[str, int]:
        out = {}
        for name, sql in {
            "versions": "SELECT count(*) FROM law_version",
            "entries": "SELECT count(*) FROM entry",
            "entry_versions": "SELECT count(*) FROM entry_version",
            "acts": "SELECT count(*) FROM act",
            "ingredients": "SELECT count(*) FROM ingredient",
            "paragraphs": "SELECT count(*) FROM paragraph",
            "sccs_paragraphs": "SELECT count(*) FROM sccs",
            "opinions": "SELECT count(*) FROM opinion",
        }.items():
            row = self.one(sql)
            out[name] = int(row[0]) if row else 0
        return out


def applies_from(version: EntryView, previous: EntryView | None) -> str:
    """From when products placed on the market follow this version of an entry. A footnote of the version gives the
    date ('From 1 February 2025 … shall not be placed on the Union market'); it counts only when it is later than the
    previous loaded version (an old date repeated in every version changes nothing). Without one, the date of the
    consolidated version that first shows it: the only date the loaded data gives."""
    placed = str((version.data.get("applies") or {}).get("placed_from") or "")
    if placed and (previous is None or placed > previous.valid_from):
        return placed
    return version.valid_from


def applicable(versions: list[EntryView], date: str) -> EntryView | None:
    """The version of one entry that a product placed on the market on ``date`` must follow: the latest whose
    application date is on or before ``date``. A version whose footnote date is still ahead leaves the previous version
    in force, even after the consolidated text that replaced it (a rule not yet applicable is not checked); a footnote
    date between two consolidated versions makes the newer one apply from that date (a substance prohibited from
    1 February 2025 is prohibited for a product of March 2025, though the next consolidated text is of 2026). An entry
    deleted from the text applies until the version that no longer has it."""
    chosen: EntryView | None = None
    for i, v in enumerate(versions):
        v.applies_from = applies_from(v, versions[i - 1] if i else None)
        if v.applies_from <= date:
            chosen = v
    if chosen is None:
        return None
    later = [v for v in versions if v.valid_from > chosen.valid_from]
    if chosen.valid_to and chosen.valid_to <= date and not later:
        return None  # deleted, not replaced
    return chosen


def view(r: sqlite3.Row) -> EntryView:
    return EntryView(
        entry_id=r["eid"],
        annex=r["annex"],
        ref=r["ref"],
        valid_from=r["valid_from"],
        valid_to=r["valid_to"],
        marker=r["marker"],
        act_celex=r["act_celex"] or "",
        note=r["note"] or "",
        data=json.loads(r["data"]),
        act_title=r["act_title"] or "",
        cmr=bool(r["cmr"]),
    )


def ident_key(kind: str, value: str) -> str:
    return value.strip() if kind in ("cas", "ec") else inci_key(value)


def entry_names(annex: str, d: dict[str, Any]) -> list[str]:
    """Names an entry stands for: its glossary (INCI) names, 'INCI: X' inside the chemical name, or the colour index."""
    out: list[str] = []
    inci = str(d.get("inci") or "")
    chem = str(d.get("chemical_name") or "")
    if "moved or deleted" in f"{inci} {chem}".lower():
        return []  # a deleted entry names nothing
    if annex == "IV":
        ci = re.findall(r"\b\d{5}\b", inci)
        if ci:
            return [f"CI {c}" for c in ci]
        # a colorant without a colour index number (IV/145 'Lactoflavin', IV/150 the stearates): its glossary names
    for part in inci.split(";"):
        p = part.strip().strip(",")
        if _REGISTRY.match(p):
            continue  # 'See 219': a pointer, not a name
        pieces = [x.strip() for x in p.split(", ")]
        # a cell that lists several INCI names in one paragraph ('Undecylenic acid, potassium undecylenate, ...')
        if len(pieces) > 1 and all(len(x) >= 4 and x[0].isalpha() for x in pieces):
            out += [x for x in pieces if len(x) <= 80]
        elif 2 < len(p) <= 80:
            out.append(p)
    out += [m.strip() for m in re.findall(r"INCI:\s*([^\];)]+)", chem)]
    if not out and chem:
        # the chemical name stands for the entry: the first name of the cell, without '[1]' markers, without the
        # exception clause and without a trailing name in brackets ('bis(2-Ethylhexyl) phthalate (Diethylhexyl
        # phthalate)'); brackets inside the name stay ('2-(4-tert-butylbenzyl) propionaldehyde')
        first = top_level_parts(chem)[0].strip()
        first = re.split(r",?\s+(?:with the exception of|except)\b", first, maxsplit=1)[0]
        first = re.sub(r"\s*\[\d+\]", "", first).strip(" ,")
        trail = re.search(r"\s\([^()]*\)$", first)
        if trail and balanced(first[: trail.start()]):
            first = first[: trail.start()].strip(" ,")
        if 2 < len(first) <= 200 and not _REGISTRY.match(first) and balanced(first):
            out.append(first)
    seen: set[str] = set()
    uniq = []
    for n in out:
        k = fold(n)
        if k not in seen:
            seen.add(k)
            uniq.append(n)
    return uniq


_SUFFIX = re.compile(
    r"\s+(?:and|e)\s+(?:its|their|i suoi|suoi|loro)\s+(?:salts?|esters?|sali|esteri)(?:\s+(?:and|e)\s+(?:salts?|esters?|sali|esteri))?.*$",
    re.I,
)


_CONNECTOR = re.compile(
    r"(?i)^(?:compres[oi]|inclus[oi]|including|incl\.?|as|come|and|or|e|o|with|con|il|la|lo|i|gli|le|del|della|dei|of)\b"
)


def top_level_parts(cell: str) -> list[str]:
    """Split on ';' and on '/' before a word, only outside brackets ('(hydroxymethyl)/…' inside a formula is kept)."""
    parts, depth, cur = [], 0, ""
    for i, ch in enumerate(cell):
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        if depth <= 0 and (ch == ";" or (ch == "/" and re.match(r"[A-Za-z]{4}", cell[i + 1 : i + 5]))):
            parts.append(cur)
            cur = ""
            depth = 0
            continue
        cur += ch
    return [*parts, cur]


# words that alone name a kind of material, not a substance: never an identifier on their own, never matched alone
GENERIC = {"oil", "oils", "extract", "extracts", "salt", "salts", "acid", "acids", "ester", "esters", "compound",
           "compounds", "powder", "wax", "butter", "olio", "oli", "estratto", "estratti", "sale", "sali", "acido", "acidi",
           "estere", "esteri", "composto", "composti", "polvere", "cera", "burro"}  # fmt: skip
# words of a chemical-name cell that qualify a name, not name a substance ('racemic', 'esaidrato')
QUALIFIERS = {"racemic", "racemico", "hexahydrate", "esaidrato", "monohydrate", "monoidrato", "anhydrous", "anidro"}


def plausible_name(x: str) -> bool:
    """A name someone could write: brackets balanced, not a clause ('compreso l'isetionato …'), not a bare fragment."""
    if len(x) < 4 or not re.search(r"[A-Za-z]{3}", x) or _CONNECTOR.match(x) or (x.endswith("-") and "," not in x):
        return False
    if _REGISTRY.match(x.strip()):
        return False
    if set(re.findall(r"[a-z]+", fold(x))) <= GENERIC | QUALIFIERS:
        return False
    return balanced(x)


# words of the identification cells that name a register or point elsewhere, not a substance ('USAN', 'See 219')
_REGISTRY = re.compile(r"(?i)^(?:usan|inn|xan|inci|cas|ec|einecs|elincs|(?:see|vedi|cfr\.?)\s+\d+)\.?$")


def words_of(text: str) -> frozenset[str]:
    return frozenset(w for w in re.findall(r"[a-z0-9]+", fold(text)) if len(w) > 1)


def less_specific(variant: str, name: str) -> bool:
    """A variant whose words are a strict part of the ingredient's own name ('Hydroxyapatite' for 'Hydroxyapatite
    (nano)', 'Citrus limon oil' for 'Citrus Limon Peel Oil', 'Narcissus poeticus' for 'Narcissus Poeticus Extract'):
    it may be another form of the substance, so it never identifies the ingredient on its own."""
    a, b = words_of(variant), words_of(name)
    return bool(a) and a < b


def balanced(x: str) -> bool:
    depth = 0
    for ch in x:
        depth += 1 if ch in "([" else -1 if ch in ")]" else 0
        if depth < 0:
            return False
    return depth == 0


def name_variants(cell: str) -> list[str]:
    """Names a chemical-name cell gives: each ';' or '/' part, without '[1]' markers and 'and its salts' tails, the name in
    brackets ('(Hydroquinone)', 'INCI: X'), and an inverted CAS-index name turned round ('1,3-Benzenediol, 4-chloro-' ->
    '4-chloro-1,3-Benzenediol'). Only well-formed names are kept (plausible_name)."""
    out: list[str] = []
    for part in top_level_parts(cell):
        p = re.sub(r"\[\d+\]", "", part).strip(" ,.;")
        if not p or "deleted" in p.lower():
            continue
        p = re.split(r",?\s+(?:with the exception of|except|ad eccezione d)", p, maxsplit=1)[0]
        p = _SUFFIX.sub("", p).strip(" ,")
        out.append(p)
        # a name in brackets at the end, after a space: '1,4-Dihydroxybenzene (Hydroquinone)' (not '-(4-methoxyphenyl)-')
        trail = re.search(r"\s\(([^()]{4,60})\)\s*$", p)
        if trail:
            inner = re.sub(r"^(?:INCI|INN|DCI)\s*:\s*", "", trail.group(1).strip(), flags=re.I)
            if re.search(r"[A-Za-z]{4}", inner) and not re.fullmatch(r"(?i)(?:INN|INCI|9CI|CAS.*)", inner):
                out.append(inner)
            out.append(p[: trail.start()].strip(" ,"))
        m = re.fullmatch(r"(.+?),\s*([^,]+-)", p)  # 'Benzoic acid, 2-hydroxy-' -> '2-hydroxy-Benzoic acid'
        if m and balanced(m.group(1)) and balanced(m.group(2)):
            out.append(m.group(2) + m.group(1))
    kept: dict[str, str] = {}
    for x in out:
        if plausible_name(x):
            kept.setdefault(x.lower(), x)
    return list(kept.values())


def load_reference(store: Store, eu: Path = EU) -> dict[str, Any]:
    """Load every consolidated version in date order, the opinions and the synthetic non-annex ingredients."""
    from pifdesk.synth import world

    report: dict[str, Any] = {}
    docs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(eu.glob("regulation-*.json"))]
    for doc in sorted(docs, key=lambda d: d["version_date"]):
        report[doc["celex"]] = store.load_regulation(doc)
    sccs_path = eu / "sccs.json"
    if sccs_path.exists():
        report["sccs_paragraphs"] = store.load_sccs(json.loads(sccs_path.read_text(encoding="utf-8")))
    store.add_synthetic_ingredients(world.PLAIN_INGREDIENTS + world.INN_NAMES)
    syn_path = eu / "synonyms.json"
    if syn_path.exists():
        report["synonyms"] = store.add_synonyms(json.loads(syn_path.read_text(encoding="utf-8")))
    return report
