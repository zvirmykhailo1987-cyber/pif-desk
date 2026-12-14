// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Mykhailo Zvir
// node --test tests/js   (Node 24, node:test; no dependencies)
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { labelBoxes, layout, parseFormula, shortLabel, statusClass, sumPercent, TREE } from "../../src/pifdesk/static/pif.js";

const CASES = JSON.parse(readFileSync(new URL("./graphs.json", import.meta.url), "utf8"));

function clean(lay) {
  const boxes = labelBoxes(lay);
  boxes.forEach((a, i) => {
    assert.ok(a[0] >= 0 && a[2] <= lay.w && a[1] >= 0 && a[3] <= lay.h, `outside: ${a}`);
    for (const b of boxes.slice(i + 1)) assert.ok(!(a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3]), `overlap ${a} ${b}`);
  });
}

test("parseFormula reads name; percent; function, skips blanks and comments", () => {
  const lines = parseFormula("# formula\nAqua; 70,5; solvente\n\nGlycerin;3\nParfum; abc\nRM-101; 0.8 %");
  assert.deepEqual(lines, [
    { name: "Aqua", pct: "70.5", fn: "solvente" },
    { name: "Glycerin", pct: "3", fn: "" },
    { name: "Parfum", pct: null, fn: "" },
    { name: "RM-101", pct: "0.8", fn: "" },
  ]);
});

test("parseFormula refuses thousands separators and negative numbers", () => {
  assert.equal(parseFormula("A; 1.000,5")[0].pct, null);
  assert.equal(parseFormula("A; -3")[0].pct, null);
});

test("sumPercent is exact where floats drift", () => {
  assert.equal(0.1 + 0.2 === 0.3, false);
  assert.equal(sumPercent([{ pct: "0.1" }, { pct: "0.2" }, { pct: "99.7" }]), "100");
  assert.equal(sumPercent([{ pct: "99" }, { pct: "0.5" }]), "99.5");
  assert.equal(sumPercent([{ pct: "0.05" }]), "0.05");
  assert.equal(sumPercent([{ pct: "1" }, { pct: null }]), null);
  assert.equal(sumPercent([]), "0");
});

test("sumPercent agrees with integer arithmetic on random formulas", () => {
  let seed = 7;
  const rnd = () => ((seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648);
  for (let t = 0; t < 500; t++) {
    const n = 1 + Math.floor(rnd() * 12);
    const ints = Array.from({ length: n }, () => Math.floor(rnd() * 1e6));
    const lines = ints.map((v) => ({ pct: (v / 1e4).toFixed(4) }));
    const want = ints.reduce((a, b) => a + b, 0);
    const got = sumPercent(lines);
    assert.equal(Math.round(Number(got) * 1e4), want);
  }
});

test("layout of every demo graph equals the server's and no two labels intersect", () => {
  assert.ok(CASES.length > 50);
  for (const c of CASES) {
    const lay = layout(c.graph.nodes, c.graph.edges, c.center);
    assert.deepEqual(lay, c.layout, c.center);
    clean(lay);
  }
});

test("long labels are cut to the drawing, acts are shown by number", () => {
  const nodes = [{ id: "c", kind: "ingredient", label: "x".repeat(500) }, { id: "a", kind: "act", label: "COMMISSION REGULATION (EU) 2019/1966 of 27 November 2019" }];
  const lay = layout(nodes, [{ from: "c", to: "a", rel: "r" }], "c");
  clean(lay);
  assert.ok(lay.nodes[0].text.endsWith("…") && lay.nodes[0].full.length === 500);
  assert.equal(lay.nodes[1].text, "Reg. (UE) 2019/1966");
  assert.equal(shortLabel({ kind: "act", label: "Corrigendum" }), "Corrigendum");
  assert.equal(TREE.font, 13);
});

test("statusClass maps every status and defaults to a warning", () => {
  assert.equal(statusClass("non_conforme"), "stop");
  assert.equal(statusClass("nessun_problema_rilevato"), "ok");
  assert.equal(statusClass("da_verificare"), "warn");
  assert.equal(statusClass("anything"), "warn");
});
