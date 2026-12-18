// Pure helpers for TV mode (tvnav.js): D-pad picker, text field caret rule, Back on root pages, zoom.
// No DOM here, so node --test covers it (tvnav-core.test.js).
// Imported by tvnav.js only (lazy TV chunk); title / channel hold links: holdhref.js (shared with App.svelte).
import { HOLD_HREF } from './holdhref.js';
export { HOLD_HREF };

export const DIRS = { ArrowLeft: 'left', ArrowRight: 'right', ArrowUp: 'up', ArrowDown: 'down' };

/**
 * Best candidate for a D-pad move. from / cands: {left, top, right, bottom} (one rect batch).
 * A candidate counts when its centre AND its leading edge lie past the focused rect in that direction.
 * Tier 1: it overlaps the focused rect on the cross axis (same row / column). Tier 2 (loose only):
 * any other one, cross-axis gap weighted x2. Score: main-axis gap + cross penalty + 0.3 x centre offset.
 * Returns the index, or -1.
 */
export function pick(from, cands, dir, loose = true) {
  const H = dir === 'left' || dir === 'right';
  const sg = dir === 'right' || dir === 'down' ? 1 : -1;
  const f0 = H ? from.left : from.top,
    f1 = H ? from.right : from.bottom;
  const g0 = H ? from.top : from.left,
    g1 = H ? from.bottom : from.right;
  const fc = (f0 + f1) / 2,
    gc = (g0 + g1) / 2;
  let b1 = -1,
    s1 = Infinity,
    b2 = -1,
    s2 = Infinity;
  for (let i = 0; i < cands.length; i++) {
    const c = cands[i];
    const c0 = H ? c.left : c.top,
      c1 = H ? c.right : c.bottom;
    if (((c0 + c1) / 2 - fc) * sg <= 1) continue; // centre not past
    if ((sg > 0 ? c0 - f0 : f1 - c1) <= 0) continue; // leading edge not past (contains / behind)
    const gap = Math.max(0, sg > 0 ? c0 - f1 : f0 - c1);
    const d0 = H ? c.top : c.left,
      d1 = H ? c.bottom : c.right;
    const over = Math.min(g1, d1) - Math.max(g0, d0);
    const cd = Math.abs((d0 + d1) / 2 - gc);
    if (over > 0) {
      const s = gap + 0.3 * cd;
      if (s < s1) (s1 = s), (b1 = i);
    } else if (loose) {
      const s = gap + 2 * -over + 0.3 * cd;
      if (s < s2) (s2 = s), (b2 = i);
    }
  }
  return b1 >= 0 ? b1 : b2;
}

/**
 * Up/Down by lines (forms like Settings, [data-nav-lines]): the next line in that direction is every candidate
 * whose near edge lies within `tol` of the nearest one; of those, the one closest on the cross axis (centre).
 * The plain pick() prefers a far control that overlaps the focused one sideways over the next row's control
 * that does not (Settings: Down from "Automatic" skipped "Sync now"). Returns the index, or -1.
 */
export function pickLine(from, cands, dir, tol = 12) {
  const sg = dir === 'down' ? 1 : dir === 'up' ? -1 : 0;
  if (!sg) return -1;
  const fc = (from.top + from.bottom) / 2,
    gc = (from.left + from.right) / 2;
  const gaps = [];
  let g = Infinity;
  for (let i = 0; i < cands.length; i++) {
    const c = cands[i];
    gaps.push(null);
    if (((c.top + c.bottom) / 2 - fc) * sg <= 1) continue; // centre not past
    if ((sg > 0 ? c.top - from.top : from.bottom - c.bottom) <= 0) continue; // leading edge not past
    const gap = Math.max(0, sg > 0 ? c.top - from.bottom : from.top - c.bottom);
    gaps[i] = gap;
    if (gap < g) g = gap;
  }
  let best = -1,
    bd = Infinity;
  for (let i = 0; i < cands.length; i++) {
    if (gaps[i] == null || gaps[i] > g + tol) continue;
    const d = Math.abs((cands[i].left + cands[i].right) / 2 - gc);
    if (d < bd) (bd = d), (best = i);
  }
  return best;
}

// Input types where the arrows are free for nav (no caret, no own arrow job)
const NOCARET = /^(button|submit|reset|checkbox|radio|color|file|image)$/;

/**
 * May an arrow key leave this field? tag: 'INPUT' | 'TEXTAREA' | 'SELECT'; type: input type;
 * start/end: selection (null when the type has none); len: value length.
 * Up/Down always leave (except textarea and range). Left/Right only at the caret ends.
 */
export function fieldLeaves(key, tag, type, start, end, len) {
  if (tag === 'SELECT') return true; // D-pad: OK opens the Zapp picker (selmenu.js), arrows move on
  const v = key === 'ArrowUp' || key === 'ArrowDown';
  if (tag === 'INPUT' && NOCARET.test(type)) return true;
  if (tag === 'INPUT' && type === 'range') return v;
  if (v && tag !== 'TEXTAREA') return true;
  if (start == null) return v; // number / date etc.: arrows stay with the field
  if (start !== end) return false;
  if (key === 'ArrowLeft' || key === 'ArrowUp') return start === 0;
  return start === len;
}

// Rail pages: Back from their content goes to the rail first (then the app's history / exit).
// #/live/<ch> too: a playing channel is the Live page itself (TV zaps replace the entry).
const ROOT = /^#?\/?(dashboard|live|live\/\d+|movies|series|myzapp|recordings|settings)?\/?$/; // dev101: + recordings (rail page)
export const isRoot = (hash) => ROOT.test((hash || '').split('?')[0]);

/** Default TV zoom: the app lays out 1280 CSS px wide at any viewport (960 -> 0.75, 1920 -> 1.5), 0.5-2. */
export const autoZoom = (w) => Math.min(2, Math.max(0.5, Math.round(w / 12.8) / 100));

/** Stored override (localStorage zapp.tvzoom) if it is a number 0.5-3, else autoZoom. */
export function zoomOf(stored, w) {
  const z = stored == null || stored === '' ? NaN : +stored;
  return z >= 0.5 && z <= 3 ? z : autoZoom(w);
}


/**
 * How a long press works on el ({ getAttribute(name) } or null): null = not a hold target (native OK),
 * 'ok' = [data-hold="ok"], a short press sends 'tvok' (the element runs its own OK, eg the Guide grid),
 * 'click' = [data-hold] or a title / channel link (HOLD_HREF), a short press clicks it.
 */
export function holdKind(el) {
  const h = el?.getAttribute?.('data-hold');
  if (h != null) return h === 'ok' ? 'ok' : 'click';
  return el?.tagName === 'A' && HOLD_HREF.test(el.getAttribute('href') || '') ? 'click' : null;
}

/**
 * dev144: which chip a chip row ([data-nav-row]) entered from outside by Up / Down lands on: the one last focused
 * in it, else the selected one, else the first. From a player box (Live dock, mini card) the selected one wins
 * over the memory (Down from the dock: the day shown, a known spot, not the last pill passed by).
 * Args: chips or null (shown ones only). -> chip or null.
 */
export function rowPick({ last = null, on = null, first = null, fromPlayer = false }) {
  if (fromPlayer && on) return on;
  return last || on || first;
}

/**
 * OK (Enter) presses on a TV remote. A held OK reaches the page as more keydowns before the keyup, often with
 * e.repeat false (Sony WebView 157: keydown, keydown, keyup), so "held" is tracked here. One OK = one action:
 * every keydown after the first, until the keyup, is swallowed (a held OK on a menu button never fires the
 * menu's first item too). A hold target ([data-hold]) owns its press: no native click on keydown; a long press
 * (ms after the first keydown, or the first repeat, whichever comes first) calls onHold(el) once, a short one
 * returns 'click' on the keyup. A keyup lost (focus left the app) is forgiven after `lost` ms without keys.
 * down(el|null, now) -> 'pass' | 'own' | 'swallow'; up() -> { act: 'pass' | 'click' | 'swallow', el }.
 */
export function okKeys({ ms = 450, lost = 1000, set = setTimeout, clear = clearTimeout, onHold }) {
  let isDown = false,
    el = null,
    fired = false,
    timer = 0,
    last = 0;
  const fire = () => {
    if (!el || fired) return;
    fired = true;
    clear(timer);
    onHold(el);
  };
  return {
    down(target, now) {
      if (isDown && now - last < lost) {
        last = now;
        fire();
        return 'swallow';
      }
      clear(timer);
      isDown = true;
      fired = false;
      last = now;
      el = target || null;
      if (!el) return 'pass';
      timer = set(fire, ms);
      return 'own';
    },
    up() {
      const was = el,
        f = fired;
      clear(timer);
      isDown = false;
      el = null;
      fired = false;
      return { act: !was ? 'pass' : f ? 'swallow' : 'click', el: was };
    },
    reset() {
      clear(timer);
      isDown = false;
      el = null;
      fired = false;
    },
  };
}

/**
 * Hold-Back menu items (APK: a held Back key, backmenu.js), top to bottom. native: the APK bridge can close
 * the app (window.ZappApp.exit). settings: APK 0.6.0+ has its own settings (ZappApp.settings: server address,
 * update notice). "Go to Dashboard" only when another page shows.
 */
export function backItems(hash, native, settings = false) {
  const page = (hash || '').replace(/^#\/?/, '').split(/[/?]/)[0] || 'dashboard';
  const a = native ? ['exit'] : [];
  if (native && settings) a.push('tvapp');
  a.push('reload');
  if (page !== 'dashboard') a.push('dash');
  a.push('cancel');
  return a;
}

/**
 * Double-tap Back (TV): a second short Back within `ms` of the first, both on a plain page (no full-screen
 * player, multiview, dialog, menu or keyboard), jumps to the top of the page instead of a step. The first
 * press always does its normal step (no added delay). Gaps under `min` ms are key repeats (old APK sent one
 * Back per repeat of a held key), never a double tap. tap(now, plain) -> true = jump.
 */
export function dblBack(ms = 350, min = 80) {
  let last = 0;
  return {
    tap(now, plain) {
      const gap = now - last;
      if (plain && last && gap >= min && gap <= ms) {
        last = 0;
        return true;
      }
      last = plain ? now : 0;
      return false;
    },
  };
}

/**
 * Double-tap Back after a first Back that went back in history (zappTV.back() said false, the APK stepped
 * back): the jump belongs to the page the user was on. step = { hash, at } of that first Back (or null).
 * 'forward': the route already changed, go forward to it first; 'guard': not yet (the APK step is still on its
 * way), undo it when it lands; 'here': no history step, jump on the page showing.
 */
export function dblPage(step, hash, now, ms = 500) {
  if (!step || now - step.at > ms) return 'here';
  return step.hash === hash ? 'guard' : 'forward';
}

/**
 * First entry of a page (double-tap Back target): groups are candidate lists in priority order (tvnav.js:
 * [data-nav-first] spots, then the focusables of each [data-nav-list] content box in DOM order); ok(el) =
 * usable (on screen, enabled, not a text field, not in [data-nav-skip] like a shelf's View all link).
 * Returns the first usable one of the first group that has one, else null (caller: first focusable).
 */
export function entryOf(groups, ok) {
  for (const g of groups) for (const el of g) if (ok(el)) return el;
  return null;
}

/**
 * TV select picker (selmenu.js) rows from a <select>'s options in order: opts = [{ label, value, disabled,
 * group }] (group: its <optgroup> label, or null; a disabled optgroup disables its options). A group header
 * row { g } comes before the first option of each group. Option rows: { o: option index, label, value,
 * disabled, on: the selected one }. at = row index of the selected option (else the first enabled, else -1).
 */
export function selRows(opts, selected) {
  const rows = [];
  let g = null,
    at = -1;
  opts.forEach((o, k) => {
    if ((o.group ?? null) !== g && (g = o.group ?? null) != null) rows.push({ g });
    const on = k === selected;
    if (on && !o.disabled) at = rows.length;
    rows.push({ o: k, label: o.label, value: o.value, disabled: !!o.disabled, on });
  });
  if (at < 0) at = rows.findIndex((r) => r.o != null && !r.disabled);
  return { rows, at };
}

/** Next enabled option row from row i, dir +1 / -1, wrapping; headers and disabled options skipped. -1: none. */
export function selStep(rows, i, dir) {
  const n = rows.length;
  for (let k = 1; k <= n; k++) {
    const j = (((i + dir * k) % n) + n) % n;
    if (rows[j].o != null && !rows[j].disabled) return j;
  }
  return -1;
}

/**
 * TV channel number entry (tvnum.js). numKey: a remote / keypad digit key ('0'-'9'), else null. numPush: the
 * typed digits plus one, at most `max` (older ones drop). numFind: the channel whose number equals the digits as
 * a number ("07" = 7, "101" = 101 = 101.0), first in list order, else null.
 */
export { numKey, numPush, numFind } from './chnum.js'; // dev110: shared with the web Live page

/**
 * Back while a mini player plays (dev56): "Press Back again to stop playback". One Back = one call
 * (zappTV.back(), APK sends one per short press; held Back is backHold()). Precedence:
 * 1 channel number typed (caller, before this), 1b TV channel list open (dev109, `list`) -> 'list' (close it),
 * 2 native fullscreen ->
 * 'native', 3 hint up + plain + plays -> 'stop', 4 nothing plays + double tap -> 'top' (first entry),
 * 5/6 'step': an Escape handler, else the page step (side spot -> page, root -> rail, else history / exit).
 * s = { list, fs, plain, playing, since (ms since the Back that showed the hint, null = no hint), dbl (dblBack hit,
 * computed only when nothing plays) }. A Back < min ms after the armed one is a key repeat (old APK): a step.
 */
export const STOP_MS = 3000;
export function backAct({ list = false, fs = false, plain = false, playing = false, since = null, dbl = false }, ms = STOP_MS, min = 80) {
  if (list) return 'list'; // dev109: the TV channel list over full-screen video closes first (chanlist.js CL)
  if (fs) return 'native';
  if (plain && playing && since != null && since >= min && since <= ms) return 'stop';
  if (dbl && !playing) return 'top';
  return 'step';
}
/** After a 'step': show the hint when it reached the page level (no Escape handler used it) on a plain page while playing */
export const armAfter = ({ plain = false, playing = false, used = false }) => plain && playing && !used;
/** Keys that are Back themselves (never cancel the hint) */
export const isBackKey = (k) => k === 'Escape' || k === 'GoBack' || k === 'BrowserBack';

// dev107 (P3): D-pad candidates in a long grid (Movies / Series, [data-nav-grid], thousands of cards after a long
// scroll). collect() read every card's rect per key (O(cards)); now a binary search over the grid's children
// (row-major: tops never go down with the index) finds the ones that can be near the screen in O(log n) reads,
// widened by `pad` items on each side; only those get the usual rect check, so the candidates are the same.
export const GRID_MIN = 120; // children before a grid is windowed (short grids: as before)
export const GRID_PAD = 40;
/** [lo, hi) of the n children whose top may lie in [top0, bot0]; topOf(i) = child i's top (rect px). */
export function gridSpan(n, topOf, top0, bot0, pad = GRID_PAD) {
  let a = 0,
    b = n;
  while (a < b) {
    const m = (a + b) >> 1;
    if (topOf(m) < top0) a = m + 1;
    else b = m;
  }
  let c = a,
    d = n;
  while (c < d) {
    const m = (c + d) >> 1;
    if (topOf(m) <= bot0) c = m + 1;
    else d = m;
  }
  return [Math.max(0, a - pad), Math.min(n, c + pad)];
}

// ---------- Phase 2 TV Home D-pad (tvnav.js home*; TvHome.svelte DOM: search, hero, then section.tvrow rows) ----------
// Row index ri: -1 = the search box on top, HOME_HERO (-2) = the hero's buttons (1.1.6: the billboard between
// search and the rows), 0.. = the rows shown (n). Cards are indexes inside a row.
export const HOME_HERO = -2;
/**
 * Up / Down on Home. hero: the page has hero buttons. -> row index to enter, 'hero', 'search', 'stay' (last row
 * Down: the key is used, nothing moves), or null (not Home's: the normal spatial move, eg Up from the search box).
 * Order top to bottom: search, hero, rows.
 */
export function homeVert(ri, n, dir, hero = false) {
  if (ri === HOME_HERO) {
    if (dir === 'down') return n > 0 ? 0 : 'stay';
    if (dir === 'up') return 'search';
    return null;
  }
  if (dir === 'down') {
    if (ri < 0 && hero) return 'hero';
    return ri + 1 < n ? ri + 1 : ri < 0 ? null : 'stay';
  }
  if (dir === 'up') return ri > 0 ? ri - 1 : ri === 0 ? (hero ? 'hero' : 'search') : null;
  return null;
}
/**
 * Card a row is entered on (Up / Down into it, Down from search, Back to the first row). Column memory: the
 * card last focused in that row, clamped to the cards rendered (n, windowed rows); else the card whose centre
 * is nearest x among those inside the row's box [lo, hi] (cs: card centres, same px as x), else the first.
 */
export function homeEntry(mem, n, cs = [], x = null, lo = -Infinity, hi = Infinity) {
  if (!(n > 0)) return -1;
  if (mem != null && mem >= 0) return Math.min(mem, n - 1);
  if (x == null || !cs.length) return 0;
  let best = -1,
    bd = Infinity;
  for (let pass = 0; pass < 2 && best < 0; pass++)
    for (let i = 0; i < Math.min(n, cs.length); i++) {
      if (!pass && (cs[i] < lo || cs[i] > hi)) continue; // on screen first, any card next
      const d = Math.abs(cs[i] - x);
      if (d < bd) (bd = d), (best = i);
    }
  return best < 0 ? 0 : best;
}
/** Left / Right inside a row of n rendered cards: the next index, 'stay' at the row end (Right), or null (Left
 *  from the first card: the normal move, ie the rail). */
export function homeSide(i, n, dir) {
  if (dir === 'right') return i + 1 < n ? i + 1 : 'stay';
  if (dir === 'left') return i > 0 ? i - 1 : null;
  return null;
}
/** Back on Home: a lower row -> the first row (0), the first row / the hero -> 'search', the search box -> null
 *  (the normal Back: the rail). */
export function homeBack(ri) {
  if (ri > 0) return 0;
  if (ri === 0 || ri === HOME_HERO) return 'search';
  return null;
}
/**
 * Horizontal scroll (rect px, + = right) that keeps a focused card inside its row box with a peek of its
 * neighbours: pad = 0.6 card, at most what the box has to spare. c / b: {left, right} of card / box. 0 = none.
 */
export function rowScroll(c, b, k = 0.6) {
  const w = c.right - c.left;
  const pad = Math.max(0, Math.min(w * k, (b.right - b.left - w) / 2));
  if (c.left - pad < b.left) return c.left - pad - b.left;
  if (c.right + pad > b.right) return c.right + pad - b.right;
  return 0;
}
/**
 * Focus restore into a windowed row ([data-nav-win], TvHome: only the first cards render): the remembered
 * index i against the n rendered. -> i (there), 'want' (ask the row to render it: 'tvwant' event, retry next
 * frame), or the last rendered card (asked already / the row has fewer now), -1 = empty row.
 */
export function winRestore(i, n, asked) {
  if (i < n) return i;
  if (!asked) return 'want';
  return n > 0 ? n - 1 : -1;
}
