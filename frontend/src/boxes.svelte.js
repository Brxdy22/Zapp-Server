import { sfx } from './profiles.svelte.js';
import { TV } from './tv.js';
import { withAuto } from './boxauto.js';
// Box layout engine shared by the Dashboard tabs (Server, Catalog): visible boxes in order, manual sizes,
// lock, working copy in localStorage (instant first paint), saved copy on the server
// (/api/dashboard/layout?tab=<tab>, shared by every browser). Nothing here runs on poll: layout changes
// only move keyed DOM nodes. Rendered by BoxGrid.svelte (boxes) and LayoutBar.svelte (header buttons).

const MIN_W = 280;
const MIN_H = 120;
const MAX_H = 1600;

const read = (k) => {
  try {
    return JSON.parse(localStorage.getItem(k) || 'null');
  } catch {
    return null;
  }
};
const store = (k, v, isDef) => {
  try {
    if (isDef) localStorage.removeItem(k);
    else localStorage.setItem(k, JSON.stringify(v));
  } catch {}
};
const uniq = (list, ok) => (Array.isArray(list) ? list.filter((x, i) => ok(x) && list.indexOf(x) === i) : null);
const sameSet = (a, b) => a.length === b.length && a.every((x) => b.includes(x));
const canon = (o, sz, lk) => JSON.stringify([o, Object.keys(sz).sort().map((k) => [k, sz[k].w, sz[k].h]), !!lk]);

export class Layout {
  // boxes: {id: {title, desc, small?, sub?, flush?}}; defaults: default visible ids in order;
  // prefix: localStorage key prefix ('zapp.dashboard' for Server, the original keys); tab: server param.
  order = $state([]);
  sizes = $state({});
  locked = $state(false);
  picker = $state(false);
  saved = $state(null);
  saving = $state(false);
  saveErr = $state('');
  armId = $state(null); // box whose title bar got the pointer: only it is draggable
  dragId = $state(null);
  dropId = $state(null);
  dropAfter = $state(false);
  dropRow = $state(false); // boxes side by side: indicator on left/right edge

  constructor({ boxes, defaults, prefix, tab, auto = [] }) {
    this.boxes = boxes;
    this.ids = Object.keys(boxes);
    this.defaults = defaults;
    this.tab = tab;
    this.prefix = prefix = prefix + sfx; // per profile: '' for Default (original keys), '.p<id>' otherwise
    this.keys = {
      order: `${prefix}.order`,
      boxes: `${prefix}.boxes`,
      sizes: `${prefix}.sizes`,
      locked: `${prefix}.locked`,
      saved: `${prefix}.saved`,
      noauto: `${prefix}.noauto`, // dev111: auto boxes the user removed (never put back by withAuto)
    };
    this.auto = auto;
    // Unknown ids (boxes that no longer exist, e.g. the old Catalog 'svc:<Service>' boxes) are dropped
    // everywhere: working copy, sizes and saved copy, so they leave no gap and no false "unsaved" state.
    this.ok = (x) => typeof x === 'string' && Object.hasOwn(boxes, x);
    this.fetched = false; // server copy fetched once per mount, when the tab is first shown (not reactive)
    this.order = this.#loadOrder();
    this.sizes = this.#cleanSizes(read(this.keys.sizes));
    this.locked = TV || read(this.keys.locked) === true; // TV: always the locked look (no edit mode on a remote)
    this.saved = this.#cleanLayout(read(this.keys.saved));
    this.#prune();
  }
  // one-time storage cleanup: stale ids rewritten out of the stored copies (old per-service 'seen' list dropped)
  #prune() {
    try {
      localStorage.removeItem(`${this.prefix}.seen`);
    } catch {}
    const bad = (v) => Array.isArray(v) && v.some((x) => !this.ok(x));
    if (bad(read(this.keys.order)) || bad(read(this.keys.boxes))) this.#saveOrder(this.order);
    const rs = read(this.keys.sizes);
    if (rs && typeof rs === 'object' && Object.keys(rs).some((x) => !this.ok(x))) this.#saveSizes(this.sizes);
    const sv = read(this.keys.saved);
    if (sv && (bad(sv.order) || 'seen' in sv || (sv.sizes && Object.keys(sv.sizes).some((x) => !this.ok(x)))))
      store(this.keys.saved, this.saved, !this.saved);
  }

  get hidden() {
    return this.ids.filter((x) => !this.order.includes(x));
  }
  get isDefault() {
    return this.order.join() === this.defaults.join() && !Object.keys(this.sizes).length;
  }
  get dirty() {
    const s = this.saved;
    return canon(this.order, this.sizes, this.locked) !== (s ? canon(s.order, s.sizes, s.locked) : canon(this.defaults, {}, false));
  }

  #loadOrder() {
    const shown = uniq(read(this.keys.boxes), this.ok) ?? this.defaults;
    const known = uniq(read(this.keys.order), (x) => shown.includes(x)) ?? [];
    return this.#auto([...known, ...shown.filter((x) => !known.includes(x))]);
  }
  #noauto() {
    const v = read(this.keys.noauto);
    return Array.isArray(v) ? v : [];
  }
  #auto(o) {
    return this.auto.length ? withAuto(o, this.auto.filter(this.ok), this.#noauto()) : o;
  }
  #saveOrder(o) {
    store(this.keys.order, o, o.join() === this.defaults.join());
    store(this.keys.boxes, o, sameSet(o, this.defaults));
  }
  // Heights saved before autoscale that equal the old fixed defaults (400, small 220) mean "never resized" -> auto.
  #oldH(id) {
    return this.boxes[id]?.small ? 220 : 400;
  }
  #cleanSizes(raw) {
    const out = {};
    if (raw && typeof raw === 'object')
      for (const id of Object.keys(raw).filter(this.ok)) {
        const v = raw[id];
        const w = Number(v?.w) >= MIN_W ? Math.round(v.w) : 0;
        const rh = Math.round(Number(v?.h) || 0);
        const h = rh >= MIN_H && rh !== this.#oldH(id) ? Math.min(rh, MAX_H) : 0;
        if (w || h) out[id] = { w, h };
      }
    return out;
  }
  #saveSizes(o) {
    try {
      if (Object.keys(o).length) localStorage.setItem(this.keys.sizes, JSON.stringify(o));
      else localStorage.removeItem(this.keys.sizes);
    } catch {}
  }
  #cleanLayout(l) {
    if (!l || !Array.isArray(l.order)) return null;
    return { order: this.#auto(uniq(l.order, this.ok)), sizes: this.#cleanSizes(l.sizes), locked: l.locked === true };
  }

  // Lock: freezes the layout (no drag, resize, add/remove, reset). Part of the layout, so it is saved too.
  setLocked(v) {
    this.locked = TV || v;
    store(this.keys.locked, true, !v);
    if (v) {
      this.picker = false;
      this.dragEnd();
    }
  }
  #apply(l) {
    this.order = [...l.order];
    this.#saveOrder(this.order);
    this.sizes = { ...l.sizes };
    this.#saveSizes(this.sizes);
    this.setLocked(l.locked);
  }
  #url() {
    return `/api/dashboard/layout${this.tab === 'server' ? '' : `?tab=${encodeURIComponent(this.tab)}`}`;
  }
  // One GET when the tab is first shown; returns the abort cleanup for $effect.
  fetchServer() {
    const ctl = new AbortController();
    fetch(this.#url(), { signal: ctl.signal })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        this.fetched = true;
        if (!d) return;
        const l = this.#cleanLayout(d.layout);
        const s = this.saved;
        const prev = s ? canon(s.order, s.sizes, s.locked) : null;
        const next = l ? canon(l.order, l.sizes, l.locked) : null;
        // A save from another browser (or the first visit here) wins; when the server copy is the one
        // this browser already knew, keep local unsaved edits.
        if (l && next !== prev) this.#apply(l);
        this.saved = l;
        store(this.keys.saved, l, !l);
      })
      .catch(() => {});
    return () => ctl.abort();
  }
  async saveLayout() {
    if (this.saving) return;
    this.saving = true;
    this.saveErr = '';
    try {
      const r = await fetch(this.#url(), {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ order: this.order, sizes: this.sizes, locked: this.locked }),
      });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const l = this.#cleanLayout((await r.json()).layout);
      this.saved = l;
      store(this.keys.saved, l, !l);
    } catch (e) {
      this.saveErr = String(e.message || e);
    } finally {
      this.saving = false;
    }
  }

  // ---------- drag reorder (title bar only) ----------
  arm(e, id) {
    // Only the h2 title bar starts a drag; links/buttons in it and the box body stay normal.
    this.armId =
      !this.locked && e.button === 0 && e.target.closest('h2') && !e.target.closest('a,button,input') ? id : null;
  }
  dragStart(e, id) {
    if (this.locked || this.armId !== id) return e.preventDefault();
    this.dragId = id;
    e.dataTransfer.effectAllowed = 'move';
    try {
      e.dataTransfer.setData('text/plain', id);
    } catch {}
  }
  dragOver(e, id) {
    if (!this.dragId) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = 'move';
    const el = e.currentTarget;
    const r = el.getBoundingClientRect();
    const row = r.width < el.parentElement.clientWidth * 0.75;
    const after = row ? e.clientX > r.left + r.width / 2 : e.clientY > r.top + r.height / 2;
    // Only write state on change: dragover fires many times per second.
    if (this.dropId !== id) this.dropId = id;
    if (this.dropAfter !== after) this.dropAfter = after;
    if (this.dropRow !== row) this.dropRow = row;
  }
  drop(e, id) {
    if (!this.dragId) return;
    e.preventDefault();
    const order = this.order;
    const o = order.filter((x) => x !== this.dragId);
    if (this.dragId !== id) {
      const i = o.indexOf(id);
      o.splice(this.dropAfter ? i + 1 : i, 0, this.dragId);
    } else o.splice(order.indexOf(this.dragId), 0, this.dragId);
    if (o.join() !== order.join()) {
      this.order = o;
      this.#saveOrder(o);
    }
    this.dragEnd();
  }
  dragEnd() {
    this.armId = this.dragId = this.dropId = null;
  }
  #setNoauto(id, on) {
    if (!this.auto.includes(id)) return;
    const v = this.#noauto().filter((x) => x !== id);
    if (on) v.push(id);
    store(this.keys.noauto, v, !v.length);
  }
  resetLayout() {
    store(this.keys.noauto, null, true);
    this.order = [...this.defaults];
    this.#saveOrder(this.order);
    this.sizes = {};
    this.#saveSizes(this.sizes);
  }
  addBox(id) {
    if (this.order.includes(id)) return;
    this.#setNoauto(id, false);
    this.order = [...this.order, id];
    this.#saveOrder(this.order);
  }
  removeBox(id) {
    this.#setNoauto(id, true);
    this.order = this.order.filter((x) => x !== id);
    this.#saveOrder(this.order);
    if (this.sizes[id]) this.resizeReset(id); // re-added box starts at auto size
  }

  // Resize: pointer drag on the corner grip. Moves write el.style directly (one per animation frame),
  // no state writes or storage until pointerup. Grip is outside the h2, so it never arms a box drag.
  resizeStart(e, id) {
    if (this.locked || e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    this.armId = null;
    const grip = e.currentTarget;
    const el = grip.parentElement;
    const r = el.getBoundingClientRect();
    const x0 = e.clientX;
    const y0 = e.clientY;
    const maxW = el.parentElement.clientWidth;
    let w = r.width;
    let h = r.height;
    // Only the axis the user actually moved becomes manual; the other keeps its saved size or stays auto.
    let widthTouched = false;
    let heightTouched = false;
    let raf = 0;
    const apply = () => {
      raf = 0;
      if (widthTouched) {
        el.style.width = `${w}px`;
        el.style.flex = '0 1 auto';
      }
      if (heightTouched) el.style.height = `${h}px`;
    };
    const move = (ev) => {
      const dx = ev.clientX - x0;
      if (Math.abs(dx) > 2) widthTouched = true;
      if (Math.abs(ev.clientY - y0) > 2) heightTouched = true;
      w = Math.round(Math.min(Math.max(r.width + dx, MIN_W), Math.max(maxW, MIN_W)));
      h = Math.round(Math.min(Math.max(r.height + ev.clientY - y0, MIN_H), MAX_H));
      if (!raf) raf = requestAnimationFrame(apply);
    };
    const end = () => {
      grip.removeEventListener('pointermove', move);
      grip.removeEventListener('pointerup', end);
      grip.removeEventListener('pointercancel', end);
      if (raf) cancelAnimationFrame(raf);
      apply();
      const prev = this.sizes[id];
      // Untouched axis: keep the earlier saved value (or auto).
      const next = { w: widthTouched ? w : prev?.w || 0, h: heightTouched ? h : prev?.h || 0 };
      if (!next.w && !next.h) return;
      if (prev?.w !== next.w || prev?.h !== next.h) {
        this.sizes = { ...this.sizes, [id]: next };
        this.#saveSizes(this.sizes);
      }
      if (!next.w) {
        el.style.width = '';
        el.style.flex = '';
      }
      if (!next.h) el.style.height = '';
    };
    try {
      grip.setPointerCapture(e.pointerId);
    } catch {}
    grip.addEventListener('pointermove', move);
    grip.addEventListener('pointerup', end);
    grip.addEventListener('pointercancel', end);
  }
  resizeReset(id) {
    if (!this.sizes[id]) return;
    const { [id]: _, ...rest } = this.sizes;
    this.sizes = rest;
    this.#saveSizes(this.sizes);
  }
}
