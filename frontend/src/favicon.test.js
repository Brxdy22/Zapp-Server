import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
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
  globalThis.document = { querySelector: (s) => (s === 'link[rel~=icon]' ? link : null) };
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
  assert.ok(html.includes('href="/favicon.svg?v=55"'));
  assert.ok(html.includes('href="/icons/apple-touch-icon.png?v=55"'));
});
