// dev79 (1.0 plan S6): colour token contrast (WCAG AA 4.5:1 small text) in both themes for every accent
// preset, and the focus rings added where a :focus rule removed the outline with nothing in its place.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { ACCENT_HEX } from './favicon.js';

const read = (p) => readFileSync(new URL(p, import.meta.url), 'utf8');
const lum = (h) => {
  const c = [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16) / 255).map((x) => (x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4));
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
};
const ratio = (a, b) => {
  const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p);
  return (x + 0.05) / (y + 0.05);
};
const block = (src, head) => {
  const i = src.indexOf(head);
  assert.ok(i >= 0, head);
  const body = src.slice(i, src.indexOf('}', i));
  return Object.fromEntries([...body.matchAll(/--([a-z-]+):\s*(#[0-9a-f]{6})/g)].map((m) => [m[1], m[2]]));
};

test('S6: text, muted, accent and on-accent reach 4.5:1 on every surface, both themes, every accent', () => {
  const app = read('./App.svelte');
  const css = read('./accent.css');
  const themes = { dark: block(app, ':global(:root) {'), light: block(app, ':global(html.light) {') };
  const SURF = ['bg', 'surface', 'hover', 'panel', 'block', 'block-hover'];
  for (const [th, tok] of Object.entries(themes)) {
    for (const s of SURF) {
      for (const f of ['text', 'muted']) assert.ok(ratio(tok[f], tok[s]) >= 4.5, `${th} ${f} on ${s}`);
    }
    for (const a of Object.keys(ACCENT_HEX)) {
      const pre = a ? block(css, th === 'dark' ? `:root[data-accent='${a}']` : `html.light[data-accent='${a}']`) : tok;
      assert.equal(pre.accent, ACCENT_HEX[a][th === 'dark' ? 0 : 1], `${th} ${a} favicon pair`);
      assert.ok(ratio(pre['on-accent'], pre.accent) >= 4.5, `${th} ${a} on-accent`);
      for (const s of SURF) assert.ok(ratio(pre.accent, tok[s]) >= 4.5, `${th} accent ${a || 'blue'} on ${s}: ${ratio(pre.accent, tok[s]).toFixed(2)}`);
    }
  }
});

test('S6: light theme overrides for the fixed warm text colours', () => {
  for (const [f, sel] of [
    ['SyncDot.svelte', ':global(html.light) .bad .txt'],
    ['Dashboard.svelte', ':global(html.light) .setup li.bad .sv'],
    ['DashCatalog.svelte', ':global(html.light) .bad'],
    ['LayoutBar.svelte', ':global(html.light) .err'],
    ['KidSettings.svelte', ':global(html.light) .warn'],
    ['Title.svelte', ':global(html.light) .star'],
  ])
    assert.ok(read('./' + f).includes(sel), `${f} ${sel}`);
});

test('S6: focus rings where a :focus rule dropped the outline', () => {
  const mv = read('./Movies.svelte');
  assert.match(mv, /\.years select:focus:not\(:focus-visible\) \{\s*outline: none;/);
  assert.match(mv, /\.years select:focus-visible \{\s*outline: 2px solid var\(--accent\);/);
  assert.match(read('./CatSearch.svelte'), /input:focus \{\s*outline: none;\s*border-color: var\(--accent\);\s*box-shadow: inset 0 0 0 1px var\(--accent\);/);
  assert.match(read('./tv.css'), /html\.tv \.grid:focus-visible:not\(:has\(\.sel\)\) \{\s*outline: 3px solid var\(--accent\);/);
});
