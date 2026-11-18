import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { ZAPP_PATH, ZAPP16_PATH, ACCENT_HEX, accentHex, favSvg, favUri, smallIcon, setFavicon } from './favicon.js';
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
      assert.match(svg, /^<svg xmlns='http:\/\/www\.w3\.org\/2000\/svg' viewBox='0 0 64 64'><path fill='#[0-9a-f]{6}' d='M[^']+Z'\/><\/svg>$/);
      assert.ok(svg.includes(`fill='${hex}'`));
      assert.ok(!/rect|filter|Gradient|text/.test(svg)); // no background, glow or font
    }
  }
  assert.equal(accentHex('nope', false), '#4cc3ff');
  assert.equal(accentHex(undefined, true), '#0071aa');
});

test('static favicon.svg = same art in the default accent', () => {
  assert.equal(read('../public/favicon.svg').trim(), favSvg('#4cc3ff'));
  // path stays inside the 64 box
  for (const n of ZAPP_PATH.match(/-?\d+(\.\d+)?/g).map(Number)) assert.ok(n >= 0 && n <= 64);
});

test('setFavicon sets the link href, skips repeats', () => {
  const link = { href: null, n: 0, setAttribute(k, v) { this[k] = v; this.n++; } };
  globalThis.document = { querySelector: (s) => (s === 'link[rel~=icon][type="image/svg+xml"]' ? link : null) };
  globalThis.devicePixelRatio = 2;
  try {
    setFavicon('teal', false);
    assert.equal(link.href, favUri('#2dd4bf'));
    setFavicon('teal', false);
    assert.equal(link.n, 1);
    setFavicon('teal', true);
    assert.equal(link.href, favUri('#0f766e'));
    setFavicon('', false);
    assert.equal(link.href, favUri('#4cc3ff'));
    assert.equal(link.n, 3);
  } finally {
    delete globalThis.document;
    delete globalThis.devicePixelRatio;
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
  assert.ok(html.includes('href="/favicon.svg?v=57"'));
  assert.ok(html.includes('href="/icons/apple-touch-icon.png?v=57"'));
});

// ---------- dev57: 16 px variant ----------

test('16 px variant: valid SVG data URI for every preset and theme, whole pixels, crisp', () => {
  for (const a of ACCENTS) {
    for (const light of [false, true]) {
      const hex = accentHex(a, light);
      const uri = favUri(hex, true);
      assert.ok(uri.startsWith('data:image/svg+xml,'));
      assert.ok(!uri.includes('#') && !uri.includes('"'));
      assert.notEqual(uri, favUri(hex, false));
      const svg = decodeURIComponent(uri.slice('data:image/svg+xml,'.length));
      assert.match(svg, /^<svg xmlns='http:\/\/www\.w3\.org\/2000\/svg' viewBox='0 0 16 16' shape-rendering='crispEdges'><path fill='#[0-9a-f]{6}' d='M[^']+z'\/><\/svg>$/);
      assert.ok(svg.includes(`fill='${hex}'`));
      assert.ok(svg.includes(ZAPP16_PATH));
      assert.ok(!/rect|filter|Gradient|text|stroke/.test(svg));
    }
  }
  // integer coordinates only, inside the 16 box
  assert.match(ZAPP16_PATH, /^[MhvHVz0-9 -]+$/);
  for (const n of ZAPP16_PATH.match(/-?\d+(\.\d+)?/g).map(Number)) {
    assert.ok(Number.isInteger(n) && Math.abs(n) <= 16, String(n));
  }
  // default stays the big art
  assert.equal(favUri('#4cc3ff'), favUri('#4cc3ff', false));
});

test('16 px art on 1x screens, stacked art from 1.5x', () => {
  for (const d of [1, 1.25, 1.49, 0.9, undefined, NaN]) assert.equal(smallIcon(d), true, String(d));
  for (const d of [1.5, 2, 3]) assert.equal(smallIcon(d), false, String(d));
});

test('setFavicon picks the variant by devicePixelRatio and re-runs on a screen change', () => {
  const link = { href: null, n: 0, setAttribute(k, v) { this[k] = v; this.n++; } };
  const mq = [];
  globalThis.document = { querySelector: () => link };
  globalThis.matchMedia = (q) => ({ addEventListener: (ev, fn) => mq.push([q, ev, fn]) });
  try {
    globalThis.devicePixelRatio = 1;
    setFavicon('green', false);
    assert.equal(link.href, favUri('#4ade80', true));
    assert.deepEqual(mq.map((m) => m.slice(0, 2)), [['(min-resolution: 1.5dppx)', 'change']]);
    globalThis.devicePixelRatio = 2; // window moved to a high-DPI screen
    mq[0][2]();
    assert.equal(link.href, favUri('#4ade80', false));
    setFavicon('green', true);
    assert.equal(link.href, favUri('#137333', false));
    globalThis.devicePixelRatio = 1;
    mq[0][2]();
    assert.equal(link.href, favUri('#137333', true));
    setFavicon('red', false);
    assert.equal(mq.length, 1); // one listener only
  } finally {
    delete globalThis.document;
    delete globalThis.matchMedia;
    delete globalThis.devicePixelRatio;
  }
});

test('index.html: PNG fallback (32, default accent) first, SVG icon last; files present', () => {
  const html = read('../index.html');
  const png = html.indexOf('<link rel="icon" type="image/png" sizes="32x32" href="/favicon-32.png?v=57" />');
  const svg = html.indexOf('<link rel="icon" type="image/svg+xml" href="/favicon.svg?v=57" />');
  assert.ok(png > 0 && svg > png);
  assert.equal((html.match(/rel="icon"/g) || []).length, 2);
  const buf = readFileSync(new URL('../public/favicon-32.png', import.meta.url));
  assert.equal(buf.toString('latin1', 1, 4), 'PNG');
  assert.equal(buf.readUInt32BE(16), 32);
  assert.equal(buf.readUInt32BE(20), 32);
  assert.equal(buf[25], 6); // RGBA: transparent
});
