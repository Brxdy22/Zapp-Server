// dev144: TV Live fixes. (1) OK on the Live dock / mini card = full screen, never the control bar (the dock on the
// Live page is not `mini`, so dev143's `if (mini)` guard missed it on a real TV). (2) Guide D-pad: time column kept,
// held Up / Down = page, held Up on top / Today pill = first channel + Now. (3) Guide header focus ring visible on
// filled pills; Down from the dock lands on the selected day pill.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { boxOk } from './livefull.js';
import { progAt, colTime, vStep, vKey, pageDue, PAGE, PAGE_MS } from './guidenav.js';
import { rowPick, holdKind, okKeys } from './tvnav-core.js';

const src = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');

test('boxOk: out of full screen a short OK = full screen; in full / on the bar = pass', () => {
  assert.equal(boxOk({ full: false }), 'full');
  assert.equal(boxOk({}), 'full');
  assert.equal(boxOk({ full: true }), 'pass');
  assert.equal(boxOk({ full: false, onBar: true }), 'pass');
});

test('real TV path: short OK on the focused dock stage -> tvok on the keyup -> tileOk -> toFull(true)', () => {
  // the stage is a hold target, so tvnav swallows the keydown and fires 'tvok' on the keyup (short press)
  const stage = { tagName: 'DIV', getAttribute: (n) => (n === 'data-hold' ? 'ok' : null) };
  assert.equal(holdKind(stage), 'ok');
  let held = 0;
  const timers = [];
  const ok = okKeys({ set: (f) => timers.push(f), clear: () => {}, onHold: () => held++ });
  assert.equal(ok.down(stage, 0), 'own');
  assert.deepEqual(ok.up(), { act: 'click', el: stage });
  assert.equal(held, 0);
  const pl = src('./Player.svelte');
  // the stage carries data-hold="ok" + ontvok={tileOk} while not full screen
  assert.match(pl, /data-hold=\{TV && act && t\.ch && !P\.full \? 'ok' : undefined\}\s*ontvok=\{tileOk\}\s*ontvhold=\{tileActs\}/);
  const tile = pl.slice(pl.indexOf('function tileOk()'), pl.indexOf('function tileActs('));
  assert.match(tile, /boxOk\(\{ full: P\.full \}\) === 'full'\) toFull\(true\)/);
  assert.ok(!/showBar/.test(tile), 'tileOk never brings the bar');
  // showBar itself: no bar on TV out of full screen (dock or mini), whatever calls it
  const sb = pl.slice(pl.indexOf('function showBar()'), pl.indexOf('function toFull('));
  assert.match(sb, /if \(TV && !P\.full\) return toFull\(true\);/);
  assert.ok(sb.indexOf('toFull(true)') < sb.indexOf('barFor()'));
  // a plain Enter reaching tvKey on the stage (no hold attribute) also goes full
  assert.match(pl, /if \(k === 'Enter' && boxOk\(\{ full: P\.full, onBar \}\) === 'full'\) return \(toFull\(true\), true\);/);
  // a bar left up goes once the box is not full screen; pointer click on the dock or the card = full
  assert.match(pl, /if \(TV && !P\.full && bar\) untrack\(hideBar\)/);
  assert.match(pl, /const miniFull = \(\) => TV && \(mini \|\| docked\) && P\.ch && !P\.off && boxOk/);
  // full screen from the dock: natSync re-runs on P.full and only moves the native picture (no restart)
  assert.match(pl, /void \(P\.full, mvOn, docked, mini\), untrack\(natSync\)/);
  assert.match(src('./player.svelte.js'), /if \(!step\) return r\.nv && NL\.place\(i\);/);
  // long press keeps the action menu (onHold -> tvhold)
  const t2 = [];
  const ok2 = okKeys({ set: (f) => t2.push(f), clear: () => {}, onHold: () => held++ });
  ok2.down(stage, 0);
  t2[0]();
  assert.equal(held, 1);
  assert.equal(ok2.up().act, 'swallow');
});

const rows = [
  { progs: [{ s: 0, e: 100 }, { s: 100, e: 400 }] },
  { progs: [{ s: 0, e: 50 }, { s: 50, e: 150 }, { s: 150, e: 300 }] },
  { progs: [{ s: 0, e: 1000 }] },
  { progs: [] },
  ...Array.from({ length: 20 }, () => ({ progs: [{ s: 0, e: 200 }, { s: 200, e: 400 }] })),
];

test('progAt: covering, else last started, else 0; -1 when empty', () => {
  assert.equal(progAt(rows[1].progs, 60), 1);
  assert.equal(progAt(rows[1].progs, 999), 2);
  assert.equal(progAt([{ s: 10, e: 20 }], 5), 0);
  assert.equal(progAt([], 5), -1);
});

test('colTime: start, clamped to the view and to now while airing, inside the programme', () => {
  assert.equal(colTime({ s: 100, e: 400 }, 0, 50), 100); // future
  assert.equal(colTime({ s: 0, e: 1000 }, 300, 50), 300); // started off the left edge
  assert.equal(colTime({ s: 0, e: 1000 }, 100, 500), 500); // airing: now
  assert.equal(colTime({ s: 0, e: 100 }, 400, 50), 99); // never past its end
  assert.equal(colTime(null, 0, 0), null);
});

test('vStep: Up / Down keep the time column (no left drift), channel column stays, clamped', () => {
  // long show row 2 airing at now=120: Down twice stays at ~120, not walked back to the show start (0)
  const t = colTime(rows[2].progs[0], 0, 120);
  assert.deepEqual(vStep(rows, { r: 2, p: 0 }, -1, t), { r: 1, p: 1 }); // 50-150 holds 120
  assert.deepEqual(vStep(rows, { r: 2, p: 0 }, -2, t), { r: 0, p: 1 });
  assert.deepEqual(vStep(rows, { r: 0, p: -1 }, 1, null), { r: 1, p: -1 });
  assert.deepEqual(vStep(rows, { r: 0, p: 0 }, -1, 10), { r: 0, p: 0 }); // top: clamped, no wrap
  assert.deepEqual(vStep(rows, { r: rows.length - 1, p: 0 }, PAGE, 10), { r: rows.length - 1, p: 0 }); // end
  assert.deepEqual(vStep(rows, { r: 2, p: 0 }, 1, 50), { r: 3, p: 0 }); // no programmes: p 0 (as before)
  assert.deepEqual(vStep(rows, { r: 4, p: 1 }, PAGE, 250), { r: 12, p: 1 });
});

test('vKey: short Up on row 0 leaves (day pills), held = page, held Up on top / PageUp on top = top', () => {
  assert.equal(vKey('ArrowUp', 0, false), 'leave');
  assert.equal(vKey('ArrowUp', 0, true), 'top');
  assert.equal(vKey('PageUp', 0, false), 'top');
  assert.deepEqual(vKey('ArrowUp', 5, false), { d: -1 });
  assert.deepEqual(vKey('ArrowDown', 5, false), { d: 1 });
  assert.deepEqual(vKey('ArrowDown', 5, true), { d: PAGE });
  assert.deepEqual(vKey('ArrowUp', 5, true), { d: -PAGE });
  assert.deepEqual(vKey('PageDown', 0, false), { d: PAGE });
  assert.equal(vKey('ArrowLeft', 5, true), null);
  assert.equal(vKey('ChannelUp', 5, false), null); // CH+/- untouched (Player zaps)
  assert.equal(vKey('5', 5, false), null); // number keys untouched (tvnum)
  assert.equal(pageDue(-1e9, 0), true);
  assert.equal(pageDue(0, PAGE_MS - 1), false);
  assert.equal(pageDue(0, PAGE_MS), true);
});

test('Guide wiring: held detection, page throttle, time column, Today pill = top, hint', () => {
  const g = src('./Guide.svelte');
  const on = g.slice(g.indexOf('function onKey'), g.indexOf('const hide = (e)'));
  assert.match(on, /const held = TV && \(e\.repeat \|\| downK === e\.key\)/);
  assert.match(on, /vk === 'leave'\)\) return;/);
  assert.match(on, /if \(held && !pageDue\(pageT/);
  assert.match(on, /if \(vk === 'top'\) return toTop\(\);/);
  assert.match(on, /vStep\(rows, sel, vd, t\)/);
  assert.ok(!/getBoundingClientRect|fetch\(/.test(on));
  assert.match(g, /onkeyup=\{keyUp\}\s*onblur=\{keyUp\}/);
  assert.match(g, /i === 0 \? \(TV \? toTop\(true\) : jumpNow\(\)\)/);
  const top = g.slice(g.indexOf('function toTop('), g.indexOf('function jumpNow'));
  assert.match(top, /nowIndex\(rows\[0\]\.progs, now\)/);
  assert.match(top, /gridEl\.scrollTop = 0/);
  assert.match(g, /tt\('guide\.hintNav'\)/);
  assert.ok(JSON.parse(src('./locales/en.json')).guide.hintNav);
});

test('rowPick: from a player box the selected chip wins, else last / selected / first', () => {
  const [a, b, c] = ['last', 'on', 'first'];
  assert.equal(rowPick({ last: a, on: b, first: c, fromPlayer: true }), b);
  assert.equal(rowPick({ last: a, on: b, first: c }), a);
  assert.equal(rowPick({ last: null, on: b, first: c }), b);
  assert.equal(rowPick({ last: a, on: null, first: c, fromPlayer: true }), a);
  assert.equal(rowPick({ first: c }), c);
  assert.match(src('./tvnav.js'), /fromPlayer: !!t\?\.closest\?\.\('\.player'\)/);
});

test('tv.css: guide header focus = white ring + scale (visible on the filled pill), room in the day row, no :has', () => {
  const css = src('./tv.css');
  const blk = css.slice(css.indexOf('dev144: Live guide header'), css.indexOf('One ring, drawn at once'));
  assert.match(blk, /\.guide \.filters :is\(button, input\):focus-visible,[^{]*html\.tv \.guide \.hits \.hit:focus-visible \{\s*outline: 3px solid #fff !important;/);
  assert.match(blk, /transform: scale\(1\.06\)/);
  assert.match(blk, /\.tvin:focus-visible[^{]*\{\s*outline-offset: -3px !important;/);
  assert.match(blk, /\.guide \.days \{\s*padding: 8px 16px;\s*margin: -8px -16px;/);
  assert.ok(!/:has\(|inset:|aspect-ratio|transition/.test(blk));
});
