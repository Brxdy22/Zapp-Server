// TV mode runtime (own lazy chunk; main.js imports it only when index.html set html.tv).
// - D-pad spatial nav: one window keydown listener that always runs after every other window keydown
//   listener and yields to any handler that used the key (e.defaultPrevented): rows, Guide, menus, players.
//   One rect batch per key (reads first, then focus + one instant scrollIntoView), max one move per frame.
// - Focus memory per history entry (scrollkeep.js paths), first item on a new page, no focus lost to <body>.
// - window.zappTV.back() for the APK's Back key, backHold() for a held one (backmenu.js); zappTV.keys() key probe; zappTV.zoom() TV scale.
//   zappTV.focus(el): focus + instant scroll + ring fit, for components that move the focus themselves.
// Pure parts: tvnav-core.js (tested).
import './tv.css';
import { DIRS, pick, pickLine, fieldLeaves, isRoot, zoomOf, okKeys, holdKind, backItems, dblBack, entryOf, dblPage, backAct, armAfter, isBackKey, STOP_MS, gridSpan, GRID_MIN, homeVert, homeEntry, homeSide, homeBack, rowScroll, winRestore, HOME_HERO, rowPick } from './tvnav-core.js';
import { P, exit as stopLive } from './player.svelte.js';
import { V } from './vod.svelte.js';
import { pathOf, at, sigOf } from './scrollkeep.js';
import { rectScale, rz, tvText } from './tv.js';
import { lazy, need, t as tt } from './i18n.svelte.js';
import { numKeydown, cancel as numCancel } from './tvnum.js';
import { CL } from './chanlist.js';

// Window size in rect px (old CSS zoom model: rects are style px, tv.js)
const winW = () => innerWidth / rectScale();
const winH = () => innerHeight / rectScale();

const SEL =
  'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex="0"], [data-nav]';
const MODAL = '[aria-modal="true"], dialog[open], [data-nav-trap]';
const WAIT = 3000; // ms a restore waits for the page (lazy chunks, API data)
const MAX = 60; // focus spots kept

const de = document.documentElement;
const mainEl = () => document.querySelector('main');
const railEl = () => document.querySelector('.app > nav');

// ---------- candidates (one batch of rect reads) ----------
function scopeOf(t) {
  const m = t?.closest?.(MODAL);
  if (m) return m;
  const all = document.querySelectorAll(MODAL);
  return all.length ? all[all.length - 1] : document.body;
}

// visibility: hidden checked by hand too: checkVisibility's visibilityProperty is Chrome 121+ (Fire TV WebView
// 118 ignores it, so the D-pad moved onto the hidden control bar under the docked player and stuck there)
const shown = (el) =>
  !el.closest('[inert], [aria-hidden="true"]') &&
  (!el.checkVisibility || el.checkVisibility({ visibilityProperty: true })) &&
  getComputedStyle(el).visibility !== 'hidden';

// Focusables in scope whose rect lies within one screen of the viewport (skips 0-size / display:none)
// rail: true = only rail items, false = no rail items, null = both
function collect(scope, skip, rail) {
  const vw = winW(),
    vh = winH();
  const rl = rail === null ? null : railEl();
  const els = [],
    rs = [];
  const near = gridsNear(scope, vh);
  for (const el of scope.querySelectorAll(SEL)) {
    if (el === skip || (el.tabIndex < 0 && !el.hasAttribute('data-nav'))) continue;
    if (near && far(el, near)) continue; // dev107: a long grid's card well off screen: no rect read
    if (rl && rl.contains(el) !== rail) continue;
    if (skip && (el.contains(skip) || skip.contains(el))) continue;
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height || r.bottom < -vh || r.top > 2 * vh || r.right < -vw || r.left > 2 * vw) continue;
    els.push(el);
    rs.push(r);
  }
  return { els, rs };
}

// dev107: long grids in scope -> {grid: Set of its children that may be within a screen} (gridSpan), or null.
// A card more than ~2 screens away fails collect's rect check anyway (rect px; a card is shorter than a screen).
function gridsNear(scope, vh) {
  let out = null;
  for (const g of scope.querySelectorAll('[data-nav-grid]')) {
    const k = g.children;
    if (k.length < GRID_MIN) continue;
    const [lo, hi] = gridSpan(k.length, (i) => k[i].getBoundingClientRect().top, -2 * vh, 2 * vh);
    const ok = new Set();
    for (let i = lo; i < hi; i++) ok.add(k[i]);
    (out ||= new Map()).set(g, ok);
  }
  return out;
}
function far(el, near) {
  const g = el.closest('[data-nav-grid]');
  const ok = g && near.get(g);
  if (!ok) return false;
  let c = el;
  while (c && c.parentElement !== g) c = c.parentElement;
  return !!c && !ok.has(c);
}

const inView = (el) => {
  const r = el.getBoundingClientRect();
  return r.width > 0 && r.height > 0 && r.bottom > 0 && r.top < winH() && r.right > 0 && r.left < winW();
};

// Text fields: focus passing by must not open the on-screen keyboard (it eats the D-pad); OK opens it
const TEXT = /^(text|search|email|url|tel|password|)$/;
const isText = (el) => el?.tagName === 'TEXTAREA' || (el?.tagName === 'INPUT' && TEXT.test((el.getAttribute('type') || '').toLowerCase()));

// First focusable in DOM order that is on screen, a text field only if there is nothing else
// wait: a disabled main spot (Title Play before the episodes came) is waited for (null) instead of skipped
function first(scope, wait = false) {
  if (!scope) return null;
  if (wait && scope.querySelector('[data-nav-wait]')) return null; // a page still loading its content (TvHome rows)
  const pref = scope.querySelector('[data-nav-first]'); // a page's main spot (Live: the guide grid)
  if (pref && inView(pref) && shown(pref)) {
    if (!pref.disabled) return pref;
    if (wait) return null;
  }
  let field = null;
  for (const el of scope.querySelectorAll(SEL)) {
    if (el.tabIndex < 0 || !inView(el) || !shown(el)) continue;
    if (!isText(el)) return el;
    field ||= el;
  }
  return field;
}

// The page spot to go back to: el itself while it can take focus, else (it got disabled, eg a "move up"
// button on the row now first, or removed, eg a button a form replaced) the nearest focusable on screen
// to where it was (lastRect: where the last page spot sat after its move)
let lastRect = null;
function back2(el) {
  if (!el) return null;
  const live = el.isConnected;
  if (live && !inView(el)) return null;
  if (live && !el.disabled && !el.closest('[inert]')) return el;
  const r = live ? el.getBoundingClientRect() : el === lastMain ? lastRect : null;
  const main = mainEl();
  if (!r || !main) return null;
  const { els, rs } = collect(main, live ? el : null, false);
  const cx = (r.left + r.right) / 2,
    cy = (r.top + r.bottom) / 2;
  const vw = winW(),
    vh = winH();
  let best = null,
    bd = Infinity;
  rs.forEach((c, i) => {
    if (c.bottom <= 0 || c.top >= vh || c.right <= 0 || c.left >= vw) return; // on screen only
    const d = Math.hypot((c.left + c.right) / 2 - cx, (c.top + c.bottom) / 2 - cy);
    if (d < bd && shown(els[i])) (bd = d), (best = els[i]);
  });
  return best;
}

function go(el) {
  el.focus({ preventScroll: true });
  const card = el.matches?.(HOME_CARD);
  if (card) homeShow(el); // its row first (scrollLeft), then the page shows the whole row (title too)
  const sec = card && el.closest('section.tvrow');
  // Home hero buttons, or the first row (it overlaps the hero's foot): the whole hero shows first
  const hero = (sec ? !sec.previousElementSibling : el.matches?.(HOME_HB)) && el.closest('.tvhome')?.querySelector('.thero');
  if (hero) hero.scrollIntoView({ block: 'nearest', inline: 'nearest', behavior: 'instant' });
  (sec || el).scrollIntoView({ block: 'nearest', inline: 'nearest', behavior: 'instant' });
  fit(el); // after the scroll: where it really sits
  if (el === lastMain) lastRect = el.getBoundingClientRect(); // layout is clean here (fit read it)
}

// ---------- focus ring that a clipping box would cut ----------
// The ring (outline, or the .lift tile's box-shadow + lift) reaches past the box. A scroll box / overflow
// clip it sits at the edge of (row start, page edge) would cut it: then .tvin puts the ring inside
// (tv.css). Page scroll boxes mostly leave room on their own (scroll-margin in tv.css). One ancestor walk
// per focus, reads only.
const clips = (s) => s.overflowX !== 'visible' || s.overflowY !== 'visible' || /paint|strict|content/.test(s.contain);
function fit(el) {
  if (!el?.classList || el === document.body) return;
  const was = el.classList.contains('tvin');
  if (was) el.classList.remove('tvin'); // measure the outside ring
  const cs = getComputedStyle(el);
  let tgt = el,
    reach = 0;
  if (cs.outlineStyle !== 'none' && parseFloat(cs.outlineWidth) > 0) reach = parseFloat(cs.outlineWidth) + parseFloat(cs.outlineOffset);
  else if (el.classList.contains('lift')) {
    tgt = el.querySelector('.lift-art');
    const a = tgt && getComputedStyle(tgt); // box-shadow ring 3 px (no lift on TV, tv.css), or the art's outline
    reach = a ? Math.max(3, a.outlineStyle !== 'none' ? parseFloat(a.outlineWidth) + parseFloat(a.outlineOffset) : 0) : 0;
  }
  if (!tgt || reach <= 0) return;
  const r = tgt.getBoundingClientRect();
  if (!r.width) return;
  const m = (reach * r.width) / (tgt.offsetWidth || r.width) - 0.5; // style px -> rect px
  for (let p = tgt.parentElement; p && p !== document.body && p !== de; p = p.parentElement) {
    if (!clips(getComputedStyle(p))) continue;
    const b = p.getBoundingClientRect();
    if (r.left - m < b.left || r.right + m > b.right || r.top - m < b.top || r.bottom + m > b.bottom) {
      el.classList.add('tvin');
      return;
    }
  }
}

// Player box outside the page (TV side spot, live or movie), not a full screen one (data-nav-trap)
const sideOf = (el) => !mainEl()?.contains(el) && !el.closest?.('[data-nav-trap]') && el.closest?.('.player, .vp');

// ---------- the move ----------
let lastMain = null; // last focused element in <main>
let lastKey = null; // history entry it was focused on

function move(t, dir) {
  const main = mainEl();
  if (!t || t === document.body || t === de || !t.isConnected) {
    const el = back2(lastMain) || first(main) || first(scopeOf(null));
    if (el) go(el);
    return !!el;
  }
  // The rail is its own column: Up/Down stay in it, Right leaves it (back to where you were in the page);
  // the page reaches it with Left only
  const scope = scopeOf(t);
  if (scope === document.body && homeMove(t, dir)) return true;
  const fromRail = !!railEl()?.contains(t);
  if (dir === 'right' && fromRail && lastMain?.isConnected && inView(lastMain)) {
    go(lastMain);
    return true;
  }
  // Left from the page: only a target in the same row of the page (strict), else the rail (left column)
  const toRail = dir === 'left' && !fromRail && scope === document.body;
  const rail = scope !== document.body ? null : fromRail ? dir !== 'right' : false;
  const { els, rs } = collect(scope, t, rail);
  const from = t.getBoundingClientRect();
  if (toRail) {
    for (let n = 0; n < 16; n++) {
      const i = pick(from, rs, dir, false);
      if (i < 0) break;
      if (shown(els[i])) {
        go(els[i]);
        return true;
      }
      els.splice(i, 1);
      rs.splice(i, 1);
    }
    const a = railEl()?.querySelector('a.on') || railEl()?.querySelector('a');
    if (!a) return false;
    go(a);
    return true;
  }
  // Forms ([data-nav-lines], Settings): Up/Down go line by line, nearest sideways (pickLine)
  const lines = (dir === 'up' || dir === 'down') && !fromRail && t.closest?.('[data-nav-lines]');
  if (lines) {
    const ix = [],
      sub = [];
    els.forEach((el, i) => lines.contains(el) && (ix.push(i), sub.push(rs[i])));
    for (let n = 0; n < 16; n++) {
      const j = pickLine(from, sub, dir);
      if (j < 0) break;
      if (shown(els[ix[j]])) {
        go(els[ix[j]]);
        return true;
      }
      ix.splice(j, 1);
      sub.splice(j, 1);
    }
  }
  // Right is strict (end of a row stays put, no diagonal jump); the others may go diagonal (Left -> rail)
  for (let n = 0; n < 16; n++) { // skips hidden ones (eg a whole hidden control bar) one by one
    const i = pick(from, rs, dir, dir !== 'right');
    if (i < 0) return false;
    if (shown(els[i])) {
      // into the rail from the page: its current item (Live, Movies...), not the one that happens to be level
      const on = !fromRail && railEl()?.contains(els[i]) && railEl().querySelector('a.on');
      go(on || rowEntry(els[i], t, dir));
      return true;
    }
    els.splice(i, 1);
    rs.splice(i, 1);
  }
  return false;
}

// Chip / tab rows ([data-nav-row]: Live groups, Movies categories, Dashboard tabs): Up / Down into the row from
// outside lands on the chip last focused in it, else the selected one, else the first, never the one that
// happens to sit under the focus (mid-row). Moves inside the row are untouched.
function rowEntry(el, t, dir) {
  if (dir !== 'up' && dir !== 'down') return el;
  const row = el.closest?.('[data-nav-row]');
  if (!row || row.contains(t)) return el;
  const last = row._navLast;
  const on = row.querySelector('.on, [aria-current="page"], [aria-pressed="true"]');
  let first = null;
  for (const c of row.querySelectorAll(SEL)) if ((c.tabIndex >= 0 || c.hasAttribute('data-nav')) && shown(c) && (first = c)) break;
  const ok = (x) => (x?.isConnected && row.contains(x) && shown(x) ? x : null);
  return rowPick({ last: ok(last), on: on && shown(on) ? on : null, first, fromPlayer: !!t?.closest?.('.player') }) || el;
}
addEventListener('focusin', (e) => {
  const r = e.target?.closest?.('[data-nav-row]');
  if (r) r._navLast = e.target;
  if (e.target?.matches?.(HOME_CARD)) e.target.parentElement._navI = +e.target.getAttribute('data-i'); // column memory
});

// ---------- Phase 2 TV Home (TvHome.svelte) ----------
// Search box on top, then rows: section.tvrow > .sc[data-nav-win] > a.card[data-i] (only the first cards render,
// the row grows as the focus nears its end). Up / Down: row to row, onto the card last focused in that row
// (column memory, clamped to the cards rendered), else the one under the focus; Up from the first row = search,
// Down from search = first row, Down on the last row stays. Left / Right: card to card (Left from the first =
// the rail, normal move); Right at the end stays. Back: a lower row -> first row -> search -> rail (back()).
// 1.1.6 hero (.thero, a billboard between search and rows): its buttons sit between them in Up / Down (first row
// Up = hero, hero Up = search, search Down = hero); Left / Right between its buttons, Back = search.
// Rows scroll by an instant scrollLeft that keeps a neighbour card in view (rowScroll). Reads only the cards
// it needs (no page-wide rect batch). Pure parts: tvnav-core home*, rowScroll, winRestore.
const HOME_CARD = '.tvhome section.tvrow a.card[data-i]';
const HOME_IN = '.tvhome .srch input';
const HOME_HB = '.tvhome .thero a.hbtn'; // 1.1.6 hero buttons (Play, More info): between search and the rows
// row index of a Home spot: -1 = search box, null = not a Home spot (search results, empty-page link...)
function homeRi(t, rows) {
  if (t.matches?.(HOME_IN)) return -1;
  if (t.matches?.(HOME_HB)) return HOME_HERO;
  if (!t.matches?.(HOME_CARD)) return null;
  const i = Array.prototype.indexOf.call(rows, t.closest('section.tvrow'));
  return i < 0 ? null : i;
}
// the card to enter a row on; from: the focused card (nearest under it when the row has no memory yet)
function homeCard(sec, from) {
  const sc = sec?.querySelector('[data-nav-win]');
  const k = sc?.children;
  if (!k?.length) return null;
  const cs = [];
  let x = null,
    lo,
    hi;
  if (sc._navI == null && from) {
    const f = from.getBoundingClientRect();
    const b = sc.getBoundingClientRect();
    x = (f.left + f.right) / 2;
    lo = b.left;
    hi = b.right;
    for (const c of k) {
      const r = c.getBoundingClientRect();
      cs.push((r.left + r.right) / 2);
    }
  }
  const i = homeEntry(sc._navI, k.length, cs, x, lo, hi);
  return i < 0 ? null : k[i];
}
function homeMove(t, dir) {
  const home = t.closest?.('.tvhome');
  if (!home) return false;
  const rows = home.querySelectorAll('section.tvrow');
  const ri = homeRi(t, rows);
  if (ri === null) return false;
  if (dir === 'left' || dir === 'right') {
    if (ri === -1) return false;
    const k = t.parentElement.children; // hero: its buttons box holds only the buttons
    const j = homeSide(ri === HOME_HERO ? Array.prototype.indexOf.call(k, t) : +t.getAttribute('data-i'), k.length, dir);
    if (j === null) return false;
    if (j !== 'stay' && k[j]) go(k[j]);
    return true;
  }
  const hb = home.querySelector(HOME_HB);
  const v = homeVert(ri, rows.length, dir, !!hb);
  if (v === null) return false;
  if (v === 'stay') return true;
  const el = v === 'search' ? home.querySelector(HOME_IN) : v === 'hero' ? hb : homeCard(rows[v], ri < 0 ? null : t);
  if (!el) return false;
  go(el);
  return true;
}
// Back on Home: the spot to go to, or null (the normal Back)
function homeBackTo(t) {
  const home = t?.closest?.('.tvhome');
  if (!home) return null;
  const rows = home.querySelectorAll('section.tvrow');
  const ri = homeRi(t, rows);
  if (ri === null) return null;
  const v = homeBack(ri);
  return v === null ? null : v === 'search' ? home.querySelector(HOME_IN) : homeCard(rows[v], null);
}
// keep a card inside its row box with a neighbour peeking (one read pair, one scrollLeft write)
function homeShow(card) {
  const sc = card.parentElement;
  if (!sc) return;
  const d = rowScroll(card.getBoundingClientRect(), sc.getBoundingClientRect());
  if (d) sc.scrollLeft += d / rz(); // rect px -> style px
}
// Focus restore into a windowed row ([data-nav-win]): the remembered card may not be rendered yet (a row
// starts with its first cards): ask the row for it once ('tvwant', detail = index; TvHome renders up to it),
// then the card, or the last rendered one. -> element, 'want' (retry next frame) or null.
function winAt(main, s, asked) {
  if (!s.path.length) return null;
  const box = at(main, s.path.slice(0, -1));
  if (!box?.hasAttribute?.('data-nav-win')) return null;
  const want = s.path[s.path.length - 1];
  const r = winRestore(want, box.children.length, asked);
  if (r === 'want') {
    box.dispatchEvent(new CustomEvent('tvwant', { detail: want }));
    return 'want';
  }
  const el = r >= 0 ? box.children[r] : null;
  return el && sigOf(el) === s.sig ? el : null;
}

let busy = false;
function onKey(e) {
  if (e.defaultPrevented || e.isComposing || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
  const t = document.activeElement;
  if (e.key === 'Enter') {
    // OK on a [data-nav] element that has no native activation
    if (t?.hasAttribute?.('data-nav') && !/^(A|BUTTON|INPUT|SELECT|TEXTAREA|SUMMARY)$/.test(t.tagName)) {
      e.preventDefault();
      t.click();
    } else if (t?.tagName === 'INPUT' && t.type === 'search') {
      // the keyboard's action key (Fire TV "Next") on a search box nobody used it on (Movies / Series filter):
      // down to the results, focus leaving the field closes the keyboard
      if (move(t, 'down')) e.preventDefault();
    }
    return;
  }
  const dir = DIRS[e.key];
  if (!dir) return;
  // a text field the keyboard is not open on: no caret to move with a remote, the arrows move on
  if (t && /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) && !(isText(t) && t !== kb && t.tagName === 'INPUT')) {
    let s = null,
      en = null;
    try {
      s = t.selectionStart;
      en = t.selectionEnd;
    } catch {}
    if (!fieldLeaves(e.key, t.tagName, (t.type || '').toLowerCase(), s, en, (t.value || '').length)) return;
  }
  if (busy) return e.preventDefault(); // key repeat: max one move per frame
  if (move(t, dir)) {
    e.preventDefault();
    busy = true;
    requestAnimationFrame(() => (busy = false));
  } else if (t?.closest?.(MODAL)) e.preventDefault(); // trap edge: the WebView's own spatial nav must not leave it
  // no target: the key keeps its native job (eg scroll a text page)
}

// Keep onKey the LAST window keydown listener (bubble), so component and player window listeners run
// first and their preventDefault wins. Listeners added later (lazy players, pages) re-queue it.
const add = window.addEventListener;
window.addEventListener = function (type, fn, opt) {
  add.call(this ?? window, type, fn, opt);
  if (type === 'keydown' && fn !== onKey && !(opt === true || opt?.capture)) {
    removeEventListener('keydown', onKey);
    add.call(window, 'keydown', onKey);
  }
};
add.call(window, 'keydown', onKey);
// "Press Back again to stop playback" hint (back() below): any other key cancels it silently and keeps its
// normal job. First capture listener of all (number entry stops the event), returns at once with no hint.
add.call(window, 'keydown', (e) => stopAt && e.isTrusted && !e.repeat && !isBackKey(e.key) && unarm(), true);
add.call(window, 'pointerdown', () => stopAt && unarm(), true);
// Channel number entry (tvnum.js): digits, then OK / Back while a number shows; first of all key handlers
add.call(
  window,
  'keydown',
  (e) => {
    if (numKeydown(e, isText(document.activeElement) || !!kb)) {
      e.preventDefault();
      e.stopImmediatePropagation();
    }
  },
  true
);

// inputmode=none only while the focus lands (newer WebViews open the keyboard on a D-pad focus), then
// dropped: the WebView handles OK (DPAD_CENTER) on a text field natively and opens the keyboard, and Fire TV
// (WebView 118) never sends that OK to the page, and with inputmode=none it did nothing at all.
// Fallback: an OK that does reach the page as Enter (capture phase, before the field's own Enter) while
// inputmode=none is still on re-focuses the field without it, which opens the keyboard.
let kb = null; // field the user opened the keyboard on
let imT = 0;
addEventListener('focusin', (e) => {
  const t = e.target;
  if (t !== kb && isText(t) && !t.hasAttribute('inputmode')) {
    t.setAttribute('inputmode', 'none');
    t.dataset.tvim = '';
    clearTimeout(imT);
    imT = setTimeout(() => {
      if (document.activeElement !== t || t.getAttribute('inputmode') !== 'none') return;
      t.removeAttribute('inputmode');
      delete t.dataset.tvim; // from now on OK is the WebView's, and an Enter (keyboard action key) the field's
    }, 250);
  }
});
addEventListener('focusout', (e) => {
  const t = e.target;
  if (t === kb) kb = null;
  if (t.dataset && 'tvim' in t.dataset) {
    if (t.getAttribute('inputmode') === 'none') t.removeAttribute('inputmode');
    delete t.dataset.tvim;
  }
});
add.call(
  window,
  'keydown',
  (e) => {
    const t = e.target;
    if (e.key !== 'Enter' || !e.isTrusted || !t?.dataset || !('tvim' in t.dataset) || e.isComposing) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    t.blur(); // focusout drops inputmode=none
    kb = t;
    t.focus({ preventScroll: true }); // focus again: the keyboard opens
  },
  true,
);

// ---------- focus memory, new pages, watchdog ----------
const mem = new Map(); // history entry key -> { path, sig }
let typed = 0; // user keys seen (a running restore stops at the first one)
add.call(window, 'keydown', () => typed++, true);

// ---------- OK presses: one OK = one action; long press (hold) on a hold target sends it a 'tvhold' event ----------
// Hold targets (holdKind): [data-hold], title / channel links (App.svelte opens their menu). Short press: a
// click on the keyup, or a 'tvok' event for [data-hold="ok"] (the element runs its own OK).
// Capture phase, before every page handler. Text fields keep their own Enter (keyboard).
const ok = okKeys({ onHold: (el) => el.isConnected && el.dispatchEvent(new CustomEvent('tvhold', { bubbles: true })) });
const okStop = (e) => (e.preventDefault(), e.stopImmediatePropagation());
// <select>: the Zapp picker (selmenu.js, own lazy chunk) instead of the system one; opens on the OK keyup
// (a held OK's extra keydowns never pick in it), or on a pointer press. One delegated listener, no per-select.
let selOk = null,
  sm = null;
function selOpen(el) {
  (sm ||= import('./selmenu.js')).then((m) => m.open(el)).catch(() => (sm = null));
}
add.call(
  window,
  'mousedown',
  (e) => {
    const el = e.target?.closest?.('select');
    if (!el || el.disabled || e.button) return;
    e.preventDefault();
    el.focus({ preventScroll: true });
    selOpen(el);
  },
  true,
);
add.call(
  window,
  'keydown',
  (e) => {
    if (e.key !== 'Enter' || e.isComposing) return;
    const t = document.activeElement;
    if (t?.tagName === 'SELECT' && !t.disabled) {
      selOk = t;
      return okStop(e);
    }
    if (isText(t)) return;
    if (ok.down(holdKind(t) ? t : null, e.timeStamp || performance.now()) !== 'pass') okStop(e);
  },
  true,
);
add.call(
  window,
  'keyup',
  (e) => {
    if (e.key !== 'Enter') return;
    if (selOk) {
      const el = selOk;
      selOk = null;
      okStop(e);
      if (el.isConnected && document.activeElement === el) selOpen(el);
      return;
    }
    const { act, el } = ok.up();
    if (act === 'pass') return;
    okStop(e);
    if (act === 'click' && el.isConnected) holdKind(el) === 'ok' ? el.dispatchEvent(new CustomEvent('tvok')) : el.click();
  },
  true,
);
addEventListener('blur', () => (ok.reset(), (selOk = null)));

addEventListener('focusin', (e) => {
  const t = e.target;
  if (mainEl()?.contains(t)) {
    lastMain = t;
    lastKey = history.state?.zk ?? null;
  }
  fit(t);
  if (t === lastMain) lastRect = t.getBoundingClientRect(); // fit just read layout; go() reads it again after its scroll
  tip(t);
});

// Runs before App's hashchange handler (registered first): the page being left is still in the DOM
addEventListener('hashchange', () => {
  const main = mainEl();
  if (main && lastKey && lastMain?.isConnected && main.contains(lastMain)) {
    const path = pathOf(main, lastMain);
    if (path) {
      mem.delete(lastKey);
      mem.set(lastKey, { path, sig: sigOf(lastMain) });
      if (mem.size > MAX) mem.delete(mem.keys().next().value);
    }
  }
  restore();
});

// After a route change: put focus back on the remembered spot (Back), or the first item of the page.
// Only while focus is on <body> or the rail, and never after the user pressed a key.
let stopR = 0;
let pend = false; // a restore runs: the focus watchdog below leaves the page to it
function restore(wait = WAIT) {
  cancelAnimationFrame(stopR);
  const t0 = performance.now(),
    k0 = typed;
  let asked = false; // a windowed row was asked for the remembered card (winAt)
  pend = true;
  const tick = () => {
    pend = false;
    if (typed !== k0) return;
    const a = document.activeElement;
    // something else took focus (a player tile left behind by the page change does not count)
    if (a && a !== document.body && a !== de && !railEl()?.contains(a) && !sideOf(a)) return;
    const main = mainEl();
    const late = performance.now() - t0 > wait;
    pend = !late;
    if (!main) return late || (stopR = requestAnimationFrame(tick)); // app not mounted yet
    const s = mem.get(history.state?.zk);
    let el = null;
    if (s) {
      const n = at(main, s.path);
      if (n && sigOf(n) === s.sig && n.isConnected) el = n;
      else if (!n) {
        const w = winAt(main, s, asked);
        if (w === 'want') asked = true;
        else el = w;
        // Home with its rows in: a spot that is gone for good (a search result, the panel is closed) waits for
        // nothing, its first card now instead of after WAIT
        if (!el && w !== 'want' && main.querySelector('.tvhome:not([data-nav-wait])')) el = first(main);
      }
    }
    if (!el && (!s || late)) el = first(main, !late);
    if (el) {
      pend = false;
      el.focus({ preventScroll: true }); // scrollkeep.js puts the scroll back
      if (el.matches?.(HOME_CARD)) homeShow(el); // a row card rendered late: scrollkeep may have clamped its row
      return fit(el);
    }
    if (!late) stopR = requestAnimationFrame(tick);
  };
  stopR = requestAnimationFrame(tick);
}

// Focus dropped to <body> (element removed, list re-render): take it back next frame
addEventListener('focusout', (e) => {
  if (e.relatedTarget) return;
  requestAnimationFrame(() => {
    const a = document.activeElement;
    if (pend || (a && a !== document.body && a !== de)) return;
    const el = back2(lastMain) || first(mainEl()) || first(scopeOf(null));
    el?.focus({ preventScroll: true });
  });
});

// First paint: focus the first item of the page once the app is mounted (sign-in / profile picker focus themselves)
restore(10000);

// ---------- icon-only buttons: their label under them while focused ----------
let tipEl = null,
  tipRaf = 0;
function tip(t) {
  cancelAnimationFrame(tipRaf);
  // switches sit next to their row label: no tip
  const lab =
    (t?.tagName === 'BUTTON' || t?.tagName === 'A') && t.getAttribute('role') !== 'switch' && !t.textContent.trim() && (t.getAttribute('aria-label') || t.title);
  if (!lab) {
    if (tipEl) tipEl.hidden = true;
    return;
  }
  tipRaf = requestAnimationFrame(() => {
    if (!tipEl) {
      tipEl = document.createElement('div');
      tipEl.className = 'tvtip';
      tipEl.setAttribute('aria-hidden', 'true');
      de.appendChild(tipEl); // outside the zoomed <body>: rect px = style px
    }
    const k = rectScale(); // tip lives outside the zoomed <body>: screen px
    const b = t.getBoundingClientRect();
    const r = { left: b.left * k, width: b.width * k, top: b.top * k, bottom: b.bottom * k };
    tipEl.textContent = lab;
    tipEl.hidden = false;
    const below = r.bottom + 40 < innerHeight;
    const h = tipEl.offsetWidth / 2 + 8; // keep it on screen
    tipEl.style.left = `${Math.max(h, Math.min(r.left + r.width / 2, innerWidth - h))}px`;
    tipEl.style.top = `${below ? r.bottom + 8 : r.top - 8}px`;
    tipEl.classList.toggle('up', !below);
  });
}

// ---------- Back key (APK: evaluateJavascript("window.zappTV&&window.zappTV.back()")) ----------
// true: the web used it (closed a menu / dialog / mini player, or moved to the rail). false: the APK goes
// back in history or exits. Fullscreen video: false, the APK leaves its fullscreen view first.
// Double-tap Back (dblBack): the second press goes to the first entry of the page showing, on a plain page
// only (full-screen players and multiview are [data-nav-trap], dialogs aria-modal; menus, hold-Back menu,
// multiview pick banner, keyboard). First entry (entryOf): the page's [data-nav-first] spot (Guide grid, Title
// Play), else the first item of its first [data-nav-list] content box (VOD grid, Dashboard boxes, My Zapp
// shelves, Settings), never a toolbar / chip / search row above it nor a [data-nav-skip] link; scroll boxes
// around it go back to the top / start and it gets a 'tvtop' event (Guide: first channel, time back to now).
// No entry (yet: page chunk still loading after a history step): first focusable on screen, else the rail.
const dbl = dblBack();
const BUSY = `${MODAL}, [role="menu"], .tvbm, .mvpick`; // .tvbm: hold-Back menu and select picker
const plain = () => !document.querySelector(BUSY) && !isText(document.activeElement);
const usable = (el) =>
  (el.tabIndex >= 0 || el.hasAttribute('data-nav')) && !el.disabled && !isText(el) && !el.closest('[data-nav-skip]') && shown(el) && el.getClientRects().length > 0;
function* entries(main) {
  yield main.querySelectorAll('[data-nav-first]');
  for (const box of main.querySelectorAll('[data-nav-list]')) yield box.querySelectorAll(SEL);
}
const unscroll = (from, stop) => {
  for (let n = from; n && n !== stop; n = n.parentElement) {
    if (n.scrollTop > 0) n.scrollTop = 0;
    if (n.scrollLeft > 0) n.scrollLeft = 0;
  }
};
// Scroll the page back up, then focus its first entry, waiting (each frame, up to 1.5 s) for the page the
// jump is for (want: its hash; a history step being undone) and for its entry (lazy page chunk, API data).
let topR = 0;
function toTop(want = null) {
  cancelAnimationFrame(topR);
  const t0 = performance.now();
  let reset = false;
  const tick = () => {
    const main = mainEl();
    const late = performance.now() - t0 > 1500;
    if (!main || (want != null && location.hash !== want)) return late || (topR = requestAnimationFrame(tick));
    if (!reset) {
      reset = true;
      const a = document.activeElement;
      const seed = main.contains(a) ? a : lastMain?.isConnected ? lastMain : null;
      unscroll(seed?.parentElement, main);
      if (main.scrollTop > 0) main.scrollTop = 0;
      if (document.scrollingElement?.scrollTop > 0) document.scrollingElement.scrollTop = 0;
    }
    const el = entryOf(entries(main), usable);
    if (!el && !late && want != null) return (topR = requestAnimationFrame(tick)); // page still coming
    cancelAnimationFrame(stopR); // a route restore never moves it afterwards
    pend = false;
    if (el) {
      if (el === got) return settle(el);
      unscroll(el.parentElement, main);
      el.dispatchEvent(new CustomEvent('tvtop'));
      go((got = el));
      return settle(el);
    }
    const f = first(main) || railEl()?.querySelector('a.on');
    if (f && document.activeElement !== f) go((got = f));
    settle(f);
  };
  // Settle (up to 1 s): rows that come in later (profiles, Continue watching) can put a new first entry above;
  // follow it while the focus still sits where this jump put it
  let got = null;
  const settle = (el) => {
    if (performance.now() - t0 < 1000 && document.activeElement === el) topR = requestAnimationFrame(tick);
  };
  tick();
}
// A first Back that left the page (history step by the APK), for a double tap that follows (dblPage)
let step = null;
let guardOff = null;
function undoStep(want) {
  if (location.hash !== want) history.forward();
  toTop(want);
}

// ---------- Back twice = stop playback (dev56) ----------
// A mini player plays (live dock / side spot, not full screen; or the VOD mini player) and a Back reaches the
// page level on a plain page: the normal step happens and a hint shows for STOP_MS; a 2nd Back in that time
// stops ALL streams (live exit() frees every tile slot and clears the dock; the VOD player reports its spot and
// releases on unmount), whatever page it lands on. While something plays a quick double Back is this stop, not
// the first-entry jump (dblBack); nothing playing = unchanged. Menus, dialogs, Toolbox, PIN pad, banner, full
// screen players, multiview and text fields are not plain: their Back closes / steps them first, never stops.
// Precedence table: tvnav-core backAct().
const playing = () => (!!P.ch && !P.off && !P.full) || !!V.id;
const calm = () => plain() && !document.querySelector('.tbox, [role="dialog"]');
let stopAt = 0;
let hintEl = null;
let hintT = 0;
function unarm() {
  stopAt = 0;
  clearTimeout(hintT);
  if (hintEl) hintEl.hidden = true;
}
function arm(now) {
  stopAt = now;
  clearTimeout(hintT);
  hintT = setTimeout(unarm, STOP_MS);
  need('tvback').then(() => {
    if (stopAt !== now) return; // cancelled meanwhile
    if (!hintEl) {
      hintEl = document.createElement('div');
      hintEl.className = 'tvhint';
      hintEl.setAttribute('role', 'status');
      hintEl.setAttribute('aria-live', 'polite');
      document.body.append(hintEl);
    }
    hintEl.textContent = tt('tvback.stopHint');
    hintEl.hidden = false;
  });
}
function stopAll() {
  unarm();
  if (P.ch && !P.off) stopLive();
  if (V.id) V.id = null;
}

function back() {
  if (numCancel()) return unarm(), true; // typing a channel number: Back drops it
  const now = performance.now() || 1;
  const play = playing();
  const pl = calm();
  const fs = !!document.fullscreenElement;
  const list = CL.open && !!CL.close;
  const act = backAct({ list, fs, plain: pl, playing: play, since: stopAt ? now - stopAt : null, dbl: !list && !fs && !play && dbl.tap(now, plain()) });
  unarm();
  if (act === 'list') return CL.close(), true; // dev109: channel list over full-screen video
  if (act === 'native') return false;
  if (act === 'stop') {
    dbl.tap(now, false); // no double tap right after
    step = null;
    stopAll();
    return true;
  }
  if (play) dbl.tap(now, false);
  if (act === 'top') {
    const how = dblPage(step, location.hash, now);
    const want = step?.hash;
    step = null;
    guardOff?.();
    if (how === 'forward') undoStep(want);
    else if (how === 'guard') {
      // the APK's history step lands after this: undo it then (one hashchange, within 600 ms)
      const on = () => (guardOff(), undoStep(want));
      const tm = setTimeout(() => guardOff(), 600);
      addEventListener('hashchange', on);
      guardOff = () => (removeEventListener('hashchange', on), clearTimeout(tm), (guardOff = null));
      toTop(want);
    } else toTop();
    return true;
  }
  step = null;
  const t = document.activeElement || document.body;
  const ev = new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', bubbles: true, cancelable: true });
  if (!t.dispatchEvent(ev)) return true; // an Escape handler took it
  if (armAfter({ plain: pl, playing: play, used: false })) arm(now);
  const main = mainEl();
  // side spot player: Back = back to the page
  if (sideOf(t)) {
    const el = back2(lastMain) || first(main);
    if (el) {
      go(el);
      return true;
    }
  }
  // Home: lower row -> first row -> search (then the rail, below)
  const h = main?.contains(t) ? homeBackTo(t) : null;
  if (h) {
    go(h);
    return true;
  }
  if (main?.contains(t) && isRoot(location.hash)) {
    const a = railEl()?.querySelector('a.on') || railEl()?.querySelector('a');
    if (a) {
      go(a);
      return true;
    }
  }
  step = { hash: location.hash, at: now }; // the APK goes back in history (or exits)
  return false;
}

// Held Back (APK 0.3.2+: zappTV.backHold() after 600 ms): "What do you want to do?" menu, own lazy chunk.
// true: the web shows it (the APK falls back to its own Exit / Cancel dialog on false).
let bm = null;
function backHold() {
  unarm();
  (bm ||= lazy(import('./backmenu.js'), 'tvback')).then((m) => m.open(backItems(location.hash, !!window.ZappApp?.exit, !!window.ZappApp?.settings))).catch(() => (bm = null));
  return true;
}

// ---------- key probe + zoom (Settings > Layout in TV mode; ?tvkeys) ----------
const ls = (k, v) => {
  try {
    if (v === undefined) return localStorage.getItem(k);
    if (v === null) localStorage.removeItem(k);
    else localStorage.setItem(k, v);
  } catch {}
  return null;
};
let probe = null;
function keys(on) {
  ls('zapp.tvkeys', on ? '1' : null);
  if (on) return import('./tvkeys.js').then((m) => (probe = m).show());
  probe?.hide();
}
function zoom(v) {
  ls('zapp.tvzoom', v ? String(v) : null);
  const z = zoomOf(v ? String(v) : null, innerWidth);
  de.style.setProperty('--tvzoom', z);
  return z;
}

function text(v) {
  ls('zapp.tvtext', v || null);
  de.style.setProperty('--tvfs', tvText(v) + 'px');
  de.style.fontSize = tvText(v) + 'px';
}

// focus: a component moving the D-pad focus itself (ring fit + scroll); pending: a route focus restore still runs
// (a page that focuses its own first spot when its data lands, TvHome, leaves it to the restore)
window.zappTV = { back, backHold, keys, zoom, text, focus: go, pending: () => pend };
if (/[?&]tvkeys(=|&|$)/.test(location.search) || ls('zapp.tvkeys') === '1') import('./tvkeys.js').then((m) => (probe = m).show());
