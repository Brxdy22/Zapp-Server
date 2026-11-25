import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { inflateSync } from 'node:zlib';
import { ZAPP_PATH, ACCENT_HEX, accentHex, favSvg, favUri, setFavicon } from './favicon.js';
import { ACCENTS, SWATCH } from './c3-core.js';

const read = (p) => readFileSync(new URL(p, import.meta.url), 'utf8');

test('one colour pair per accent preset, same as accent.css / App.svelte', () => {
  assert.deepEqual(Object.keys(ACCENT_HEX).sort(), [...ACCENTS].sort());
  const css = read('./accent.css');
  const app = read('./App.svelte');
  for (const a of ACCENTS) {
    const [dark, light] = ACCENT_HEX[a];
    assert.equal(dark, SWATCH[a], a);
    if (a) {
      assert.match(css, new RegExp(`:root\\[data-accent='${a}'\\] \\{\\s*--accent: ${dark};`), a);
      assert.match(css, new RegExp(`html\\.light\\[data-accent='${a}'\\] \\{\\s*--accent: ${light};`), a);
    } else {
      assert.ok(app.includes(`--accent: ${dark};`));
      assert.ok(app.includes(`--accent: ${light};`));
    }
  }
});

test('valid SVG data URI in the accent colour for every preset and theme', () => {
  for (const a of ACCENTS) {
    for (const light of [false, true]) {
      const hex = accentHex(a, light);
      assert.match(hex, /^#[0-9a-f]{6}$/);
      const uri = favUri(hex);
      assert.ok(uri.startsWith('data:image/svg+xml,'));
      assert.ok(!uri.includes('#') && !uri.includes('"'));
      const svg = decodeURIComponent(uri.slice('data:image/svg+xml,'.length));
      assert.match(svg, /^<svg xmlns='http:\/\/www\.w3\.org\/2000\/svg' viewBox='0 0 16 16' shape-rendering='crispEdges'><path fill='#[0-9a-f]{6}' d='M[^']+z'\/><\/svg>$/);
      assert.ok(svg.includes(`fill='${hex}'`));
      assert.ok(svg.includes(ZAPP_PATH));
      assert.ok(!/rect|filter|Gradient|text|stroke/.test(svg)); // no background, glow or font
    }
  }
  assert.equal(accentHex('nope', false), '#4cc3ff');
  assert.equal(accentHex(undefined, true), '#00699e');
});

test('static favicon.svg = same art in the default accent', () => {
  assert.equal(read('../public/favicon.svg').trim(), favSvg('#4cc3ff'));
  // whole pixels only, inside the 16 box
  assert.match(ZAPP_PATH, /^[MhvHVz0-9 -]+$/);
  for (const n of ZAPP_PATH.match(/-?\d+(\.\d+)?/g).map(Number)) assert.ok(Number.isInteger(n) && Math.abs(n) <= 16, String(n));
});

test('setFavicon sets the link href, skips repeats', () => {
  const link = { href: null, n: 0, setAttribute(k, v) { this[k] = v; this.n++; } };
  globalThis.document = { querySelector: (s) => (s === 'link[rel~=icon][type="image/svg+xml"]' ? link : null) };
  try {
    setFavicon('teal', false);
    assert.equal(link.href, favUri('#2dd4bf'));
    setFavicon('teal', false);
    assert.equal(link.n, 1);
    setFavicon('teal', true);
    assert.equal(link.href, favUri('#0e7068'));
    setFavicon('', false);
    assert.equal(link.href, favUri('#4cc3ff'));
    assert.equal(link.n, 3);
  } finally {
    delete globalThis.document;
  }
});

test('c3 applies the favicon at start and on accent / theme change', () => {
  const src = read('./c3.svelte.js');
  assert.ok(src.includes("import { setFavicon } from './favicon.js';"));
  assert.ok(/\nsetFavicon\(S\.accent, S\.theme === 'light'\);/.test(src));
  assert.ok(src.includes("$effect(() => setFavicon(S.accent, S.theme === 'light'));"));
});

test('old lightning bolt gone from public/ and index.html', () => {
  const bolt = 'M37 7 15 36h13';
  assert.ok(!read('../index.html').includes(bolt));
  const walk = (dir) =>
    readdirSync(new URL(dir, import.meta.url), { withFileTypes: true }).flatMap((e) =>
      e.isDirectory() ? walk(`${dir}${e.name}/`) : [`${dir}${e.name}`]);
  for (const f of walk('../public/')) {
    assert.ok(!readFileSync(new URL(f, import.meta.url)).includes(bolt), f);
  }
  const html = read('../index.html');
  assert.ok(html.includes('href="/favicon.svg?v=60"'));
  assert.ok(html.includes('href="/icons/apple-touch-icon.png?v=60"'));
});

test('index.html: PNG fallback (32, default accent) first, SVG icon last; files present', () => {
  const html = read('../index.html');
  const png = html.indexOf('<link rel="icon" type="image/png" sizes="32x32" href="/favicon-32.png?v=60" />');
  const svg = html.indexOf('<link rel="icon" type="image/svg+xml" href="/favicon.svg?v=60" />');
  assert.ok(png > 0 && svg > png);
  assert.equal((html.match(/rel="icon"/g) || []).length, 2);
  const buf = readFileSync(new URL('../public/favicon-32.png', import.meta.url));
  assert.equal(buf.toString('latin1', 1, 4), 'PNG');
  assert.equal(buf.readUInt32BE(16), 32);
  assert.equal(buf.readUInt32BE(20), 32);
  assert.equal(buf[25], 6); // RGBA: transparent
});

// ---------- dev60: one "Za / pp" design everywhere ----------

// 16x16 cells from ZAPP_PATH (axis-aligned closed polygons, even-odd at cell centres)
const GRID = (() => {
  const polys = [];
  let cur, x = 0, y = 0;
  const t = ZAPP_PATH.match(/[MhvHVz]|-?\d+/g);
  for (let i = 0; i < t.length; ) {
    const c = t[i++];
    if (c === 'M') { x = +t[i++]; y = +t[i++]; cur = [[x, y]]; }
    else if (c === 'z') polys.push(cur);
    else { const n = +t[i++]; if (c === 'h') x += n; else if (c === 'v') y += n; else if (c === 'H') x = n; else y = n; cur.push([x, y]); }
  }
  const inPoly = (px, py, p) => {
    let o = false;
    for (let k = 0; k < p.length; k++) {
      const [x1, y1] = p[k], [x2, y2] = p[(k + 1) % p.length];
      if (y1 > py !== y2 > py && px < x1 + ((py - y1) * (x2 - x1)) / (y2 - y1)) o = !o;
    }
    return o;
  };
  return Array.from({ length: 16 }, (_, r) => Array.from({ length: 16 }, (_, c) => polys.some((p) => inPoly(c + 0.5, r + 0.5, p))));
})();

/** minimal decoder for our own 8-bit, non-interlaced PNGs (any filter) -> {w, h, ch, px(x, y) -> hex/alpha} */
function png(rel) {
  const b = readFileSync(new URL(rel, import.meta.url));
  assert.equal(b.toString('latin1', 1, 4), 'PNG', rel);
  const w = b.readUInt32BE(16), h = b.readUInt32BE(20);
  assert.equal(b[24], 8, rel); // 8-bit
  const ch = { 2: 3, 6: 4 }[b[25]];
  assert.ok(ch, rel);
  const idat = [];
  for (let o = 8; o < b.length; ) {
    const n = b.readUInt32BE(o), type = b.toString('latin1', o + 4, o + 8);
    if (type === 'IDAT') idat.push(b.subarray(o + 8, o + 8 + n));
    o += 12 + n;
  }
  const raw = inflateSync(Buffer.concat(idat));
  const st = w * ch, out = Buffer.alloc(st * h);
  for (let r = 0; r < h; r++) {
    const f = raw[r * (st + 1)];
    for (let i = 0; i < st; i++) {
      const v = raw[r * (st + 1) + 1 + i], a = i >= ch ? out[r * st + i - ch] : 0, u = r ? out[(r - 1) * st + i] : 0;
      const c = r && i >= ch ? out[(r - 1) * st + i - ch] : 0;
      const p = a + u - c, pa = Math.abs(p - a), pb = Math.abs(p - u), pc = Math.abs(p - c);
      out[r * st + i] = (v + [0, a, u, (a + u) >> 1, pa <= pb && pa <= pc ? a : pb <= pc ? u : c][f]) & 255;
    }
  }
  const px = (x, y) => {
    const o = y * st + x * ch;
    const hex = '#' + out.subarray(o, o + 3).toString('hex');
    return ch === 4 ? (out[o + 3] ? hex : 'clear') : hex;
  };
  return { w, h, ch, px };
}

/** every pixel = the 16 grid scaled by whole cells around a centred origin; returns the cell size */
function matchesGrid(rel, size, bg, minCell) {
  const im = png(rel);
  assert.equal(im.w, size, rel);
  assert.equal(im.h, size, rel);
  const on = [];
  for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) {
    const v = im.px(x, y);
    assert.ok(v === bg || v === '#4cc3ff', `${rel} ${x},${y} ${v}`);
    if (v !== bg) on.push([x, y]);
  }
  const xs = on.map((p) => p[0]), ys = on.map((p) => p[1]);
  const x0 = Math.min(...xs), y0 = Math.min(...ys), hgt = Math.max(...ys) + 1 - y0;
  const cell = hgt / 16; // ink is 16 cells tall (rows 0..15)
  assert.ok(Number.isInteger(cell) && cell >= minCell, `${rel} cell ${cell}`);
  const gx0 = x0 - cell; // leftmost ink is column 1
  for (let r = 0; r < 16; r++) for (let c = 0; c < 16; c++) {
    const v = im.px(gx0 + c * cell + (cell >> 1), y0 + r * cell + (cell >> 1));
    assert.equal(v !== bg, GRID[r][c], `${rel} cell ${c},${r}`);
  }
  // centred (whole-pixel rounding)
  assert.ok(Math.abs(x0 + (Math.max(...xs) + 1) - size) <= 1 && Math.abs(y0 + y0 + hgt - size) <= 1, rel);
  return { cell, x0, y0, x1: Math.max(...xs) + 1, y1: y0 + hgt, im };
}

test('grid art reads "Za" over "pp": 16 rows of ink, blank row 7 between the lines', () => {
  assert.equal(GRID.flat().filter(Boolean).length, 119);
  assert.ok(GRID[7].every((v) => !v));
  assert.ok(GRID[0].some(Boolean) && GRID[15].some(Boolean));
  assert.ok(GRID.every((row) => !row[0])); // column 0 empty, ink in 1..15
});

test('PWA / Apple icons: same grid, solid dark ground, accent letters, crisp whole-cell scale', () => {
  for (const [f, size, min] of [['icons/icon-512.png', 512, 20], ['icons/icon-192.png', 192, 8], ['icons/apple-touch-icon.png', 180, 7]]) {
    const { cell, im } = matchesGrid(`../public/${f}`, size, '#0f1114', min);
    assert.equal(im.ch, 3, f); // opaque RGB
    assert.ok(cell * 16 <= size * 0.8, f); // padding round the logo
  }
});

test('maskable-512: letters inside the central 66% and the 80% safe circle', () => {
  const { x0, y0, x1, y1, im } = matchesGrid('../public/icons/maskable-512.png', 512, '#0f1114', 16);
  assert.equal(im.ch, 3);
  const lo = 512 * 0.17, hi = 512 * 0.83;
  assert.ok(x0 >= lo && y0 >= lo && x1 <= hi && y1 <= hi, `${x0},${y0}-${x1},${y1}`);
  for (const [x, y] of [[x0, y0], [x1, y0], [x0, y1], [x1, y1]]) assert.ok(Math.hypot(x - 256, y - 256) <= 512 * 0.4);
});

test('favicon-32 and transparent logo PNG: same grid on a clear ground', () => {
  const f = matchesGrid('../public/favicon-32.png', 32, 'clear', 2);
  assert.equal(f.cell, 2);
  assert.equal(f.im.ch, 4);
  const t = matchesGrid('../public/zapp-logo-512-transparent.png', 512, 'clear', 24);
  assert.equal(t.im.ch, 4);
});

test('zapp-logo.svg = favicon.svg (default blue, transparent, scalable)', () => {
  const svg = read('../public/zapp-logo.svg').trim();
  assert.equal(svg, favSvg('#4cc3ff'));
  assert.equal(svg, read('../public/favicon.svg').trim());
});

test('one design: no tall-stack art, no DPI switch, no 16 px variant left', () => {
  const tall = 'M25.7 1H38.3V3.3L30.3'; // dev55 stacked Z a p p outline
  const src = read('./favicon.js');
  for (const s of [tall, 'ZAPP16_PATH', 'smallIcon', 'devicePixelRatio', 'matchMedia', "viewBox='0 0 64 64'", 'viewBox="0 0 64 64"']) {
    assert.ok(!src.includes(s), s);
  }
  assert.ok(!read('../index.html').includes(tall));
  const walk = (dir) =>
    readdirSync(new URL(dir, import.meta.url), { withFileTypes: true }).flatMap((e) =>
      e.isDirectory() ? walk(`${dir}${e.name}/`) : [`${dir}${e.name}`]);
  for (const f of walk('../public/')) {
    const b = readFileSync(new URL(f, import.meta.url));
    assert.ok(!b.includes(tall) && !b.includes('0 0 64 64'), f);
  }
  // only these icon links, all at v=60
  const html = read('../index.html');
  assert.deepEqual(html.match(/\?v=\d+/g), ['?v=60', '?v=60', '?v=60']);
});

test('sw version hashes the public icon files (new art = caches reset)', () => {
  const vc = read('../vite.config.js');
  assert.ok(vc.includes("['manifest.webmanifest', 'favicon.svg', 'favicon-32.png', ...icons].forEach((f) => h.update(readFileSync(new URL(f, pub))));"));
  const man = JSON.parse(read('../public/manifest.webmanifest'));
  assert.deepEqual(man.icons.map((i) => i.src), ['/icons/icon-192.png', '/icons/icon-512.png', '/icons/maskable-512.png']);
});
