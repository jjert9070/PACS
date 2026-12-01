/**
 * Unidirectional TypeScript architectural boundary checker (PR 4 + PR 5).
 *
 * Enforces the full 6-layer FSD hierarchy:
 *   shared          -> shared only
 *   entities        -> shared, entities
 *   features/<name> -> shared, entities, features/<name> only (no cross-feature)
 *   widgets/<name>  -> shared, entities, features, widgets/<name> only (no cross-widget)
 *   pages/<name>    -> shared, entities, features, widgets, pages/<name> only (no cross-page)
 *   app             -> shared, entities, features, widgets, pages, app
 *   root src/       -> only main.tsx allowed (no loose domain/UI files at root)
 *   Zero circular dependencies across all layered modules.
 */

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SRC_ROOT = path.resolve(__dirname, "..", "src");

const IMPORT_RE =
  /(?:import|export)\s+(?:type\s+)?[\s\S]*?\sfrom\s+["'](\.[^"']+)["']/g;
const DYNAMIC_IMPORT_RE = /import\(\s*["'](\.[^"']+)["']\s*\)/g;

const LAYER_RANK = {
  shared: 0,
  entities: 1,
  features: 2,
  widgets: 3,
  pages: 4,
  app: 5,
};

const ALLOWED_ROOT_FILES = new Set(["main.tsx"]);

function walk(dir, out = []) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === "test") continue;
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
  if (parts[0] in LAYER_RANK) {
    return { layer: parts[0], slice: parts[1] ?? null };
  }
  return { layer: "other", slice: null };
}

const files = walk(SRC_ROOT);
const graph = new Map();
const violations = [];

for (const file of files) {
  const rel = path.relative(SRC_ROOT, file).split(path.sep).join("/");
  const srcInfo = classify(rel);

  if (srcInfo.layer === "root" && !ALLOWED_ROOT_FILES.has(rel)) {
    violations.push(`[loose root file] ${rel} (move into shared/entities/features/widgets/pages/app)`);
  }

  const text = fs.readFileSync(file, "utf8");
  const edges = new Set();
  const specs = [
    ...[...text.matchAll(IMPORT_RE)].map((m) => m[1]),
    ...[...text.matchAll(DYNAMIC_IMPORT_RE)].map((m) => m[1]),
  ];

  for (const spec of specs) {
    const target = resolveImport(file, spec);
    if (!target || target === rel) continue;
    edges.add(target);
    const dstInfo = classify(target);

    if (!(srcInfo.layer in LAYER_RANK)) continue;

    if (!(dstInfo.layer in LAYER_RANK)) {
      violations.push(`[${srcInfo.layer} -> ${dstInfo.layer}] ${rel} -> ${target}`);
      continue;
    }

    const srcRank = LAYER_RANK[srcInfo.layer];
    const dstRank = LAYER_RANK[dstInfo.layer];

    if (dstRank > srcRank) {
      violations.push(`[upward import] ${rel} (${srcInfo.layer}) -> ${target} (${dstInfo.layer})`);
    } else if (
      dstRank === srcRank &&
      (srcInfo.layer === "features" ||
        srcInfo.layer === "widgets" ||
        srcInfo.layer === "pages") &&
      dstInfo.slice !== srcInfo.slice
    ) {
      violations.push(`[cross-${srcInfo.layer.slice(0, -1)} import] ${rel} -> ${target}`);
    }
  }
  graph.set(rel, edges);
}

// Cycle detection across all layered modules
const layered = [...graph.keys()].filter((k) => classify(k).layer in LAYER_RANK);
const layeredSet = new Set(layered);
const state = new Map();
const cycles = [];

function dfs(node, stack) {
  state.set(node, 1);
  stack.push(node);
  for (const nxt of [...(graph.get(node) ?? [])].sort()) {
    if (!layeredSet.has(nxt)) continue;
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
  `Frontend architecture boundaries OK (${layered.length} layered modules checked across shared/entities/features/widgets/pages/app, 0 violations, 0 cycles).`,
);
