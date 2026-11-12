// Scroll restore on Back/Forward. Positions live in memory only, keyed per
// history entry (a key stamped into history.state). Cheap by design: one
// passive capture listener only notes which elements scrolled (Set.add);
// positions are read once when leaving a page, written back after the
// next page renders (rAF retries while async content loads, max ~3 s,
// stops at the first user input).

const MAX = 60; // entries kept
const WAIT = 3000; // ms to wait for async content
const saved = new Map(); // entry key -> [{ path, sig, top, left }]
const moved = new Set(); // elements scrolled since the page was entered
let seq = 0;
let cur = null; // key of the shown entry
let stop = null; // cancels a running restore

// Child-index path from root to el (null if el is not inside root)
export function pathOf(root, el) {
  const p = [];
  for (let n = el; n !== root; n = n.parentElement) {
    if (!n || !n.parentElement) return null;
    p.unshift(Array.prototype.indexOf.call(n.parentElement.children, n));
  }
  return p;
}

export function at(root, path) {
  let n = root;
  for (const i of path) if (!(n = n?.children[i])) return null;
  return n;
}

// Tag + first class: enough to tell a wrong element at the same path
export const sigOf = (el) => `${el.tagName}.${(el.getAttribute?.('class') || '').split(' ')[0]}`;

function stamp() {
  const s = history.state;
  if (s && s.zk) return s.zk;
  const k = `${Date.now().toString(36)}.${++seq}`;
  try {
    history.replaceState({ ...(s && typeof s === 'object' ? s : {}), zk: k }, '');
  } catch {}
  return k;
}

const onScroll = (e) => moved.add(e.target === document ? document.scrollingElement : e.target);

// Call once with the page root (<main>); returns a cleanup
export function init() {
  cur = stamp();
  addEventListener('scroll', onScroll, { capture: true, passive: true });
  return () => removeEventListener('scroll', onScroll, { capture: true });
}

// Call on hashchange BEFORE the new route renders. skip: don't keep
// positions for the page being left (eg the Live guide follows "now").
export function leave(root, skip) {
  stop?.();
  const list = [];
  if (!skip)
    for (const el of moved) {
      const top = el.scrollTop,
        left = el.scrollLeft;
      if (!top && !left) continue;
      const path = el === document.scrollingElement ? 'doc' : el.isConnected && pathOf(root, el);
      if (path) list.push({ path, sig: path === 'doc' ? '' : sigOf(el), top, left });
    }
  moved.clear();
  if (cur) {
    saved.delete(cur);
    if (list.length) saved.set(cur, list);
    if (saved.size > MAX) saved.delete(saved.keys().next().value);
  }
  const fresh = !(history.state && history.state.zk);
  cur = stamp();
  return fresh;
}

// Call after the route state changed (new page about to render)
export function enter(root, fresh) {
  const list = !fresh && saved.get(cur);
  if (!list) return;
  const todo = list.slice();
  const end = performance.now() + WAIT;
  let raf = 0;
  const off = () => {
    cancelAnimationFrame(raf);
    for (const t of ['wheel', 'touchstart', 'pointerdown', 'keydown']) removeEventListener(t, off, true);
    if (stop === off) stop = null;
  };
  stop = off;
  for (const t of ['wheel', 'touchstart', 'pointerdown', 'keydown']) addEventListener(t, off, { capture: true, passive: true });
  const tick = () => {
    const last = performance.now() >= end;
    for (let i = todo.length - 1; i >= 0; i--) {
      const s = todo[i];
      const el = s.path === 'doc' ? document.scrollingElement : at(root, s.path);
      if (!el || (s.sig && sigOf(el) !== s.sig)) continue;
      const fits = el.scrollHeight - el.clientHeight >= s.top - 1 && el.scrollWidth - el.clientWidth >= s.left - 1;
      if (!fits && !last) continue;
      el.scrollTop = s.top;
      el.scrollLeft = s.left;
      todo.splice(i, 1);
    }
    if (todo.length && !last) raf = requestAnimationFrame(tick);
    else off();
  };
  raf = requestAnimationFrame(tick);
}
