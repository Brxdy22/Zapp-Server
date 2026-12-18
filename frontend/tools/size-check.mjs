#!/usr/bin/env node
// Bundle budget check (npm run size, after npm run build). Reads dist/ (or the folder given as the first
// argument) and fails (exit 1) when:
//   - the entry chunk (index-*.js, the one index.html loads) is over ENTRY_GZ gzip or ENTRY_RAW raw bytes,
//   - hls.js (full or light) is in the entry's static import graph (it must stay a lazy chunk),
//   - the TV first load (entry graph + tvnav + TvHome + CatSearch chunks and their static imports) is over TV_RAW.
// KB = 1024 bytes. Logic is pure (checkDist takes a file reader) so src/sizecheck.test.js can test it.
import { readFileSync, readdirSync } from 'node:fs';
import { gzipSync } from 'node:zlib';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

export const KB = 1024;
export const BUDGET = { entryGz: 70 * KB, entryRaw: 190 * KB, tvRaw: 330 * KB };
export const TV_CHUNKS = ['tvnav', 'TvHome', 'CatSearch'];
const HLS_NAME = /^hls(\.light)?-[\w-]+\.js$/;
const HLS_MARK = 'hlsManifestLoading'; // event name string inside every hls.js build

/** Static imports of one built chunk ("./x.js" specifiers, same folder). Dynamic import("...") is skipped. */
export function staticImports(code) {
  const out = new Set();
  const re = /\b(?:import|export)\s*(?:[^'"`()]*?\bfrom\s*)?["'](\.\/[^"']+\.js)["']/g;
  for (const m of code.matchAll(re)) out.add(m[1].slice(2));
  return [...out];
}

/** All files reachable by static imports from start (names in assets/), start included. */
export function graph(start, read) {
  const seen = new Set();
  const walk = (f) => {
    if (seen.has(f)) return;
    const code = read(f);
    if (code == null) return;
    seen.add(f);
    for (const d of staticImports(code)) walk(d);
  };
  walk(start);
  return seen;
}

/** The entry chunk name from dist/index.html (<script type="module" src=".../assets/index-*.js">). */
export function entryOf(html) {
  const m = html.match(/<script[^>]*type="module"[^>]*src="[^"]*assets\/([^"/]+\.js)"/);
  return m ? m[1] : null;
}

const fmt = (n) => (n / KB).toFixed(1) + ' KB';

/**
 * html: dist/index.html text; files: names in dist/assets; read(name) -> code (string) or null.
 * Returns { ok, errors[], lines[] (report), stats }.
 */
export function checkDist(html, files, read, budget = BUDGET) {
  const errors = [];
  const lines = [];
  const entry = entryOf(html);
  if (!entry || read(entry) == null) return { ok: false, errors: ['entry chunk not found in index.html'], lines, stats: null };
  const code = read(entry);
  const raw = Buffer.byteLength(code);
  const gz = gzipSync(code, { level: 9 }).length;
  lines.push(`entry ${entry}: ${fmt(raw)} raw, ${fmt(gz)} gz (budget ${fmt(budget.entryRaw)} / ${fmt(budget.entryGz)} gz)`);
  if (gz > budget.entryGz) errors.push(`entry gz ${fmt(gz)} > ${fmt(budget.entryGz)}`);
  if (raw > budget.entryRaw) errors.push(`entry raw ${fmt(raw)} > ${fmt(budget.entryRaw)}`);

  const eg = graph(entry, read);
  const hls = [...eg].filter((f) => HLS_NAME.test(f) || read(f).includes(HLS_MARK));
  if (hls.length) errors.push(`hls.js in the entry graph: ${hls.join(', ')}`);

  const tv = new Set(eg);
  const missing = [];
  for (const n of TV_CHUNKS) {
    const f = files.find((x) => x.startsWith(n + '-') && x.endsWith('.js'));
    if (!f) missing.push(n);
    else for (const d of graph(f, read)) tv.add(d);
  }
  const tvRaw = [...tv].reduce((s, f) => s + Buffer.byteLength(read(f)), 0);
  lines.push(`TV first load (${tv.size} js files${missing.length ? ', not found: ' + missing.join(', ') : ''}): ${fmt(tvRaw)} raw (budget ${fmt(budget.tvRaw)})`);
  if (tvRaw > budget.tvRaw) errors.push(`TV first load ${fmt(tvRaw)} > ${fmt(budget.tvRaw)}`);
  return { ok: !errors.length, errors, lines, stats: { entry, raw, gz, tvRaw, tvFiles: [...tv].sort(), hls } };
}

function main() {
  const dist = resolve(process.argv[2] || fileURLToPath(new URL('../dist', import.meta.url)));
  const dir = join(dist, 'assets');
  let html, files;
  try {
    html = readFileSync(join(dist, 'index.html'), 'utf8');
    files = readdirSync(dir);
  } catch (e) {
    console.error(`size: no build in ${dist} (run npm run build first): ${e.message}`);
    process.exit(1);
  }
  const cache = new Map();
  const read = (f) => {
    if (!cache.has(f)) {
      try {
        cache.set(f, readFileSync(join(dir, f), 'utf8'));
      } catch {
        cache.set(f, null);
      }
    }
    return cache.get(f);
  };
  const r = checkDist(html, files, read);
  r.lines.forEach((l) => console.log('size: ' + l));
  if (!r.ok) {
    r.errors.forEach((e) => console.error('size: FAIL ' + e));
    process.exit(1);
  }
  console.log('size: ok');
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) main();
