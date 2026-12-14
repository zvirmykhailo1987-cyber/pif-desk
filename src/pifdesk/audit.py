# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Mykhailo Zvir
"""Append-only audit log with a hash chain, one chain per workspace.

Each row stores ``hash = sha256(prev_hash | at | actor | action | payload)``; SQLite triggers refuse UPDATE and DELETE
while the workspace exists. ``verify`` recomputes the chain: an edited or removed row breaks it at that row.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from pifdesk.store import Store, now

GENESIS = "0" * 64


def digest(prev: str, at: str, actor: str, action: str, payload: str) -> str:
    return hashlib.sha256("|".join((prev, at, actor, action, payload)).encode()).hexdigest()


def append(store: Store, ws: str, actor: str, action: str, payload: dict[str, Any]) -> str:
    body = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)[:20000]
    with store.tx() as db:
        last = db.execute("SELECT hash FROM audit WHERE ws = ? ORDER BY id DESC LIMIT 1", (ws,)).fetchone()
        prev = last["hash"] if last else GENESIS
        at = now()
        h = digest(prev, at, actor[:80], action[:80], body)
        db.execute(
            "INSERT INTO audit(ws, at, actor, action, payload, prev, hash) VALUES (?,?,?,?,?,?,?)",
            (ws, at, actor[:80], action[:80], body, prev, h),
        )
    return h


def entries(store: Store, ws: str, limit: int = 500) -> list[dict[str, Any]]:
    rows = store.q("SELECT * FROM audit WHERE ws = ? ORDER BY id DESC LIMIT ?", (ws, limit))
    return [{**dict(r), "payload": json.loads(r["payload"])} for r in rows]


def verify(store: Store, ws: str) -> dict[str, Any]:
    prev = GENESIS
    n = 0
    for r in store.q("SELECT * FROM audit WHERE ws = ? ORDER BY id", (ws,)):
        if r["prev"] != prev or digest(prev, r["at"], r["actor"], r["action"], r["payload"]) != r["hash"]:
            return {"ok": False, "rows": n, "broken_at": r["id"]}
        prev = r["hash"]
        n += 1
    return {"ok": True, "rows": n, "broken_at": None, "head": prev}
