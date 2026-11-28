import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

// dev92: TV rail: every icon keeps its i18n label under it; the focused one stands out, paint only (no layout move)
test('rail labels come from i18n and sit under the icon', () => {
  const app = src('./App.svelte');
  assert.match(app, /<svg viewBox="0 0 24 24" aria-hidden="true"><path d=\{n\.d\} \/><\/svg>\s*<span>\{t\('app\.nav\.' \+ n\.key\)\}<\/span>/);
});

test('focused rail label: TV only, paint-only properties', () => {
  const css = src('./tv.css');
  const rules = [...css.matchAll(/(html\.tv \.app > nav a:focus-visible[^{]*)\{([^}]*)\}/g)];
  assert.ok(rules.length >= 2);
  for (const [, sel, body] of rules) {
    assert.ok(sel.trim().split(',').every((s) => s.trim().startsWith('html.tv ')), sel);
    const props = body.split(';').map((d) => d.split(':')[0].trim()).filter(Boolean);
    for (const p of props) assert.ok(['color', 'opacity', 'text-decoration', 'text-underline-offset'].includes(p), `layout-free: ${p}`);
  }
});

// dev92 item 2: every page has one h1 (visually hidden where the page shows none), shared .sr-only class
test('hidden page h1s', () => {
  const app = src('./App.svelte');
  assert.match(app, /const HIDDEN_H1 = \{ live: 'app\.nav\.live', movies: 'app\.nav\.movies', series: 'app\.nav\.series' \}/);
  assert.match(app, /<h1 class="sr-only">\{t\(HIDDEN_H1\[route\.page\] \|\| \(route\.kind === 'rec' \? 'app\.h1\.recording' : 'app\.h1\.episode'\)\)\}<\/h1>/);
  assert.match(app, /:global\(\.sr-only\) \{[^}]*position: absolute[^}]*clip-path: inset\(50%\)/);
  assert.match(src('./SetGate.svelte'), /<h1 class="sr-only">\{t\('settings\.title'\)\}<\/h1>/);
  const en = JSON.parse(src('./locales/en.json'));
  assert.ok(en.app.h1.episode && en.app.nav.live && en.settings.title);
  for (const f of ['Guide.svelte', 'Movies.svelte']) assert.doesNotMatch(src('./' + f), /<h1/, `${f} has no own h1 (App adds it)`);
});
