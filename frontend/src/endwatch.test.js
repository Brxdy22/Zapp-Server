// node --test frontend/src/endwatch.test.js
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { endWatch } from './endwatch.js';

// Fake IntersectionObserver with real semantics: observe() delivers one report of the
// current state, after that only changes are reported
function fakeIO() {
  const all = [];
  class IO {
    constructor(cb, opts) {
      this.cb = cb;
      this.opts = opts;
      this.els = new Set();
      this.last = new Map();
      all.push(this);
    }
    observe(el) {
      this.els.add(el);
      this.last.set(el, el.near);
      this.cb([{ target: el, isIntersecting: el.near }]);
    }
    unobserve(el) {
      this.els.delete(el);
      this.last.delete(el);
    }
    disconnect() {
      this.els.clear();
      this.last.clear();
    }
    tick() {
      for (const el of this.els)
        if (this.last.get(el) !== el.near) {
          this.last.set(el, el.near);
          this.cb([{ target: el, isIntersecting: el.near }]);
        }
    }
  }
  return { IO, all };
}

// Movies/Series pager in miniature: 60 per page, a guard like Movies' load()
function pager(IO, el, pages, fits, loading = false) {
  const st = { page: 0, loading, more: true, calls: 0 };
  let w;
  const load = () => {
    st.loading = true;
    st.calls++;
    st.page++;
    st.more = st.page < pages;
    st.loading = false;
    el.near = fits(st.page); // the new page in the DOM: is the sentinel still in range?
    return st;
  };
  w = endWatch(el, () => st.more && !st.loading && load(), { IO });
  return { st, w, load };
}

test('first page that does not fill the view: rearm loads on (stuck at 60 before)', () => {
  const { IO, all } = fakeIO();
  const el = { near: true };
  // tall window: 3 pages needed before the sentinel leaves the range
  // first report (observe) lands while page 1 is still loading: dropped by the guard
  const p = pager(IO, el, 5, (n) => n < 3, true);
  assert.equal(p.st.calls, 0);
  p.load(); // page 1 lands, sentinel still in view: no change, so no report
  all[0].tick();
  assert.equal(p.st.page, 1, 'without rearm the grid sticks at page 1');
  p.w.rearm(); // what Movies.load() now does after each page
  assert.equal(p.st.page, 2);
  p.w.rearm();
  assert.equal(p.st.page, 3);
  p.w.rearm(); // view filled: no more loads until the user scrolls
  assert.equal(p.st.page, 3);
  el.near = true; // scroll to the end
  all[0].tick();
  assert.equal(p.st.page, 4);
});

test('page that fills the view: rearm costs no extra request', () => {
  const { IO, all } = fakeIO();
  const el = { near: false };
  const p = pager(IO, el, 5, () => false);
  p.load();
  p.w.rearm();
  assert.equal(p.st.calls, 1);
  el.near = true;
  all[0].tick();
  assert.equal(p.st.calls, 2);
});

test('last page: no more loads; stop disconnects and rearm after stop is a no-op', () => {
  const { IO, all } = fakeIO();
  const el = { near: true };
  const p = pager(IO, el, 1, () => true);
  assert.equal(p.st.page, 1); // first observe: in range, loads page 1
  p.w.rearm();
  assert.equal(p.st.page, 1, 'more is false');
  assert.equal(all[0].opts.rootMargin, '800px');
  p.w.stop();
  assert.equal(all[0].els.size, 0);
  p.w.rearm();
  assert.equal(all[0].els.size, 0);
});

test('Movies grid rearms its end sentinel after each page', () => {
  const src = readFileSync(new URL('./Movies.svelte', import.meta.url), 'utf8');
  assert.match(src, /endWatch\(sentinel,/);
  assert.match(src, /await tick\(\);\s*\n\s*if \(my === gen\) end\?\.rearm\(\);/);
});
