/**
 * Unidirectional TypeScript architectural boundary checker (PR 4).
 *
 * Enforces:
 *   shared   -> shared only
 *   entities -> shared, entities
 *   features/<name> -> shared, entities, features/<name> only (no cross-feature or root imports)
 *   Zero circular dependencies across shared/, entities/, and features/.
 */

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SRC_ROOT = path.resolve(__dirname, "..", "src");

const IMPORT_RE = /(?:import|export)\s+(?:type\s+)?[\s\S]*?\sfrom\s+["'](\.[^"']+)["']/g;

function walk(dir, out = []) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      walk(full, out);
    } else if (
      (entry.name.endsWith(".ts") || entry.name.endsWith(".tsx")) &&
      !entry.name.includes(".test.") &&
      !entry.name.endsWith(".d.ts")
    ) {
      out.push(full);
    }
  }
  return out;
}

function resolveImport(fromFile, spec) {
  const base = path.resolve(path.dirname(fromFile), spec);
  const candidates = [
    base,
    base + ".ts",
    base + ".tsx",
    path.join(base, "index.ts"),
    path.join(base, "index.tsx"),
  ];
  for (const cand of candidates) {
    if (fs.existsSync(cand) && fs.statSync(cand).isFile()) {
      return path.relative(SRC_ROOT, cand).split(path.sep).join("/");
    }
  }
  return null;
}

function classify(relPath) {
  const parts = relPath.split("/");
  if (parts.length === 1) return { layer: "root", slice: null };
  if (parts[0] === "shared") return { layer: "shared", slice: parts[1] ?? null };
  if (parts[0] === "entities") return { layer: "entities", slice: parts[1] ?? null };
  if (parts[0] === "features") return { layer: "features", slice: parts[1] ?? null };
  if (parts[0] === "pages") return { layer: "pages", slice: parts[1] ?? null };
  if (parts[0] === "app") return { layer: "app", slice: null };
  return { layer: "other", slice: null };
}

const files = walk(SRC_ROOT);
const graph = new Map();
const violations = [];

for (const file of files) {
  const rel = path.relative(SRC_ROOT, file).split(path.sep).join("/");
  const srcInfo = classify(rel);
  const text = fs.readFileSync(file, "utf8");
  const edges = new Set();

  for (const match of text.matchAll(IMPORT_RE)) {
    const target = resolveImport(file, match[1]);
    if (!target || target === rel) continue;
    edges.add(target);
    const dstInfo = classify(target);

    if (srcInfo.layer === "shared" && dstInfo.layer !== "shared") {
      violations.push(`[shared boundary] ${rel} -> ${target}`);
    } else if (
      srcInfo.layer === "entities" &&
      dstInfo.layer !== "shared" &&
      dstInfo.layer !== "entities"
    ) {
      violations.push(`[entities boundary] ${rel} -> ${target}`);
    } else if (srcInfo.layer === "features") {
      if (dstInfo.layer === "root" || dstInfo.layer === "pages" || dstInfo.layer === "app") {
        violations.push(`[feature upward/root import] ${rel} -> ${target}`);
      } else if (dstInfo.layer === "features" && dstInfo.slice !== srcInfo.slice) {
        violations.push(`[cross-feature import] ${rel} -> ${target}`);
      }
    }
  }
  graph.set(rel, edges);
}

// Cycle detection across layered modules (shared, entities, features)
const layered = [...graph.keys()].filter((k) => {
  const l = classify(k).layer;
  return l === "shared" || l === "entities" || l === "features";
});
const state = new Map();
const cycles = [];

function dfs(node, stack) {
  state.set(node, 1);
  stack.push(node);
  for (const nxt of [...(graph.get(node) ?? [])].sort()) {
    if (!layered.includes(nxt)) continue;
    const st = state.get(nxt) ?? 0;
    if (st === 1) {
      cycles.push([...stack.slice(stack.indexOf(nxt)), nxt]);
    } else if (st === 0) {
      dfs(nxt, stack);
    }
  }
  stack.pop();
  state.set(node, 2);
}

for (const node of layered.sort()) {
  if ((state.get(node) ?? 0) === 0) dfs(node, []);
}

for (const c of cycles) {
  violations.push(`[circular dependency] ${c.join(" -> ")}`);
}

if (violations.length > 0) {
  console.error("Frontend architecture boundary violations detected:");
  for (const v of violations) console.error("  - " + v);
  process.exit(1);
}

console.log(
  `Frontend architecture boundaries OK (${layered.length} layered modules checked, 0 violations, 0 cycles).`,
);
