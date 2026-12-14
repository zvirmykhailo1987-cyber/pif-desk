// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Mykhailo Zvir
// The only script of the console: an ES module, served from this server with a nonce and an integrity hash.
// 1. the formula editor checks the formula live (POST /api/check) while typing; without it the form still works;
// 2. the graph view lets a person walk the graph (GET /api/graph) instead of reloading a page per node.
// No framework, no third-party code. Text from the server is always set with textContent, never as HTML.

/** "Aqua; 70,5; solvente" lines -> [{name, pct, fn}]; pct is a string with a dot, or null when unreadable. */
export function parseFormula(text) {
  const out = [];
  for (const raw of String(text).split(/\r?\n/).slice(0, 300)) {
    const line = raw.trim();
    if (!line || line.startsWith("#")) continue;
    const parts = line.split(";").map((p) => p.trim());
    const m = /^(\d{1,7})(?:[.,](\d{1,8}))?\s*%?$/.exec(parts[1] || "");
    out.push({ name: parts[0].slice(0, 200), pct: m ? (m[2] ? `${m[1]}.${m[2]}` : m[1]) : null, fn: (parts[2] || "").slice(0, 40) });
  }
  return out;
}

/** Exact sum of decimal strings (no float drift): returns a string such as "100" or "99.5", or null if any is null. */
export function sumPercent(lines) {
  let scale = 0;
  for (const l of lines) {
    if (l.pct === null) return null;
    const d = (l.pct.split(".")[1] || "").length;
    if (d > scale) scale = d;
  }
  let total = 0n;
  for (const l of lines) {
    const [i, f = ""] = l.pct.split(".");
    total += BigInt(i + f.padEnd(scale, "0"));
  }
  if (scale === 0) return total.toString();
  const s = total.toString().padStart(scale + 1, "0");
  const res = `${s.slice(0, -scale)}.${s.slice(-scale)}`.replace(/\.?0+$/, "");
  return res;
}

/** Radial layout: the centre in the middle, the others on two rings, ordered by kind then id. Pure and deterministic. */
// The graph as an indented tree, the same algorithm as charts.tree on the server: one row per node, so no two labels
// share a line, and each label is cut to the width left on its row (the full text goes into <title>).
export const TREE = { w: 400, row: 26, top: 20, x0: 14, indent: 22, font: 13 };
const CHAR_W = 0.6 * TREE.font;
const ORDER = { ingredient: 0, entry: 1, act: 2, opinion: 3, cas: 4, ec: 4, product: 5 };

/** An amending act by its number ("Reg. (UE) 2021/850"); anything else by its own label. */
export function shortLabel(node) {
  const label = String(node.label ?? "");
  if (node.kind === "act") {
    const m = /\b(\d{4}\/\d{1,4})\b/.exec(label) || /\bNo (\d{1,4}\/\d{4})\b/.exec(label);
    if (m) return `Reg. (UE) ${m[1]}`;
  }
  return label;
}

/** nodes, edges, centre -> {w, h, nodes: [{...node, x, y, lx, text, full, center}], lines: [{d, rel}]}. Pure. */
export function layout(nodes, edges, center, width = TREE.w) {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const adj = new Map(nodes.map((n) => [n.id, new Set()]));
  for (const e of edges) {
    if (adj.has(e.from) && adj.has(e.to)) {
      adj.get(e.from).add(e.to);
      adj.get(e.to).add(e.from);
    }
  }
  const key = (id) => [ORDER[byId.get(id).kind] ?? 9, shortLabel(byId.get(id)).toLowerCase(), id];
  const cmp = (a, b) => {
    const ka = key(a);
    const kb = key(b);
    for (let i = 0; i < 3; i++) if (ka[i] !== kb[i]) return ka[i] < kb[i] ? -1 : 1;
    return 0;
  };
  const rows = [];
  const seen = new Set();
  const visit = (id, depth) => {
    const kids = depth < 3 ? [...adj.get(id)].filter((k) => !seen.has(k)).sort(cmp) : [];
    for (const k of kids) seen.add(k);
    for (const k of kids) {
      rows.push([k, depth + 1, id]);
      visit(k, depth + 1);
    }
  };
  if (byId.has(center)) {
    seen.add(center);
    rows.push([center, 0, null]);
    visit(center, 0);
  }
  for (const id of [...byId.keys()].filter((k) => !seen.has(k)).sort(cmp)) rows.push([id, 1, null]);
  const pos = new Map();
  const outNodes = rows.map(([id, depth], i) => {
    const x = TREE.x0 + depth * TREE.indent;
    const y = TREE.top + i * TREE.row;
    pos.set(id, { x, y });
    const lx = x + 12;
    const room = Math.max(4, Math.floor((width - 4 - lx) / CHAR_W));
    const full = shortLabel(byId.get(id));
    const text = full.length <= room ? full : `${full.slice(0, room - 1).trimEnd()}…`;
    return { ...byId.get(id), x, y, lx, text, full: String(byId.get(id).label ?? ""), center: id === center };
  });
  const lines = rows
    .filter(([, , parent]) => parent !== null)
    .map(([id, , parent]) => {
      const p = pos.get(parent);
      const c = pos.get(id);
      const e = edges.find((x) => (x.from === id && x.to === parent) || (x.from === parent && x.to === id));
      return { d: `M${p.x},${p.y} V${c.y} H${c.x}`, rel: e ? e.rel : "" };
    });
  return { w: width, h: TREE.top + rows.length * TREE.row, nodes: outNodes, lines, font: TREE.font };
}

/** (left, top, right, bottom) of every label as drawn (baseline at y + 4), to check that none intersects another. */
export function labelBoxes(lay) {
  return lay.nodes.map((n) => [n.lx, n.y + 4 - 0.8 * TREE.font, n.lx + n.text.length * CHAR_W, n.y + 4 + 0.25 * TREE.font]);
}

/** Status of a check result, as the server words it, to a CSS class. */
export function statusClass(status) {
  return { non_conforme: "stop", da_verificare: "warn", nessun_problema_rilevato: "ok" }[status] || "warn";
}

function el(tag, attrs = {}, text = "") {
  const svg = ["svg", "g", "line", "path", "circle", "text", "title", "rect"].includes(tag);
  const e = svg ? document.createElementNS("http://www.w3.org/2000/svg", tag) : document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
  if (text) e.textContent = text;
  return e;
}

function liveEditor(form) {
  const out = document.getElementById("live");
  const sum = document.getElementById("live-sum");
  if (!out) return;
  let timer = 0;
  let seq = 0;
  const run = async () => {
    const data = new FormData(form);
    const lines = parseFormula(data.get("formula") || "");
    const total = sumPercent(lines);
    if (sum) sum.textContent = total === null ? "somma: —" : `somma: ${total.replace(".", ",")} %`;
    const my = ++seq;
    out.dataset.state = "loading";
    try {
      const r = await fetch("/api/check", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": form.dataset.csrf || "" },
        body: JSON.stringify({
          formula: data.get("formula") || "",
          kind: data.get("kind") || "",
          label: data.get("label_it") || "",
          inci: data.get("inci_label") || "",
          date: data.get("date") || "",
          children_u3: data.get("children_u3") === "1",
          professional: data.get("professional") === "1",
          spray: data.get("spray") === "1",
        }),
      });
      if (my !== seq) return;
      const body = await r.json();
      out.replaceChildren();
      if (!r.ok) {
        out.dataset.state = "error";
        out.append(el("p", { class: "note warn" }, body.error || "Controllo non riuscito."));
        return;
      }
      out.dataset.state = "ready";
      out.append(el("p", { class: `status ${statusClass(body.status)}` }, body.status.replaceAll("_", " ")));
      if (!body.findings.length) out.append(el("p", { class: "muted" }, "Nessun rilievo dai controlli eseguiti."));
      const ul = el("ul", { class: "list" });
      for (const f of body.findings.slice(0, 40)) {
        const li = el("li");
        li.append(el("span", { class: `cls ${f.cls}` }, f.cls_it), el("span", {}, ` ${f.ingredient || ""} ${f.entry || ""} — ${f.message}`));
        ul.append(li);
      }
      out.append(ul);
      if (body.coverage_note) out.append(el("p", { class: "small muted", "data-coverage": "" }, `Limite dei controlli. ${body.coverage_note}.`));
    } catch {
      if (my === seq) {
        out.dataset.state = "error";
        out.replaceChildren(el("p", { class: "note warn" }, "Rete non disponibile: il controllo completo resta nel pulsante «Controlla»."));
      }
    }
  };
  form.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(run, 450);
  });
  run();
}

function graphView(box) {
  const draw = async (node) => {
    box.dataset.state = "loading";
    let body;
    try {
      const r = await fetch(`/api/graph?node=${encodeURIComponent(node)}`);
      body = await r.json();
      if (!r.ok) throw new Error(body.error);
    } catch {
      box.dataset.state = "error";
      return;
    }
    const lay = layout(body.nodes, body.edges, node);
    const svg = el("svg", { viewBox: `0 0 ${lay.w} ${lay.h}`, class: "graph", role: "img", "aria-label": `Vicini di ${node}` });
    for (const l of lay.lines) {
      const path = el("path", { d: l.d, class: "edge" });
      path.append(el("title", {}, l.rel));
      svg.append(path);
    }
    for (const n of lay.nodes) {
      const g = el("g", { class: `node ${n.kind}${n.center ? " center" : ""}`, tabindex: "0", role: "link" });
      g.append(el("circle", { cx: n.x, cy: n.y, r: n.center ? 7 : 5 }));
      g.append(el("text", { x: n.lx, y: n.y + 4 }, n.text));
      g.append(el("title", {}, `${n.kind}: ${n.full}`));
      const go = () => {
        const url = new URL(window.location.href);
        url.searchParams.set("nodo", n.id);
        window.history.replaceState(null, "", url);
        draw(n.id);
      };
      g.addEventListener("click", go);
      g.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter") go();
      });
      svg.append(g);
    }
    box.replaceChildren(svg);
    box.dataset.state = "ready";
    const cap = document.getElementById("graph-node");
    if (cap) cap.textContent = node;
  };
  draw(box.dataset.node);
}

if (typeof document !== "undefined") {
  const form = document.getElementById("editor");
  if (form) liveEditor(form);
  const box = document.getElementById("graph-live");
  if (box && box.dataset.node) graphView(box);
}
