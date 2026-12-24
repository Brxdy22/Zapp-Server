<script module>
  // Track grid viewport height without a resize loop per render
  function observe(node) {
    const ro = new ResizeObserver(() => node.dispatchEvent(new Event('scroll')));
    ro.observe(node);
    return { destroy: () => ro.disconnect() };
  }
  // TV: where the guide was (group, selection, scroll) when Live was left; put back when it opens again
  // (Back out of Live, another page, the player). Lives for the app session. Desktop: not used.
  const keep = { on: false, group: null, sel: null, pin: null, top: 0, left: 0, follow: true, ch: null };
</script>

<script>
  import { untrack, tick } from 'svelte';
  import {
    P, T, play, dockTarget, setDockH, dockLimits, setLayout, savedTiles, resumeOthers, maxTiles, fitTiles, zap, activeVideo, MV, mvHook, LNOW,
  } from './player.svelte.js';
  import { openActs } from './watch.svelte.js';
  import { reportItem } from './reportopen.svelte.js';
  import { remOk } from './c3-core.js';
  import { S, setSetting } from './settings.svelte.js';
  import { D, loadData, inGroup, FAV, isFav, toggleFav, hide as hideMark, collSet, collCreate } from './data.svelte.js';
  import { isColl, collSets, groupOk, collItems, memberOf } from './chancoll.js';
  import { RC, seenMap } from './recent.svelte.js';
  import { arrange } from './chorder.js';
  import { numEntry, numPad } from './numentry.js';
  import { CO, setChSort, orders } from './chorder.svelte.js';
  import { hasRem, toggleReminder } from './reminders.svelte.js';
  import { DV, fromGuide, recMark, record, cancelRec, stopRec, progBody, ruleOf, openSeries } from './dvr.svelte.js';
  import { seriesOk } from './dvrcore.js';
  import Star from './Star.svelte';
  import ScoreChip from './ScoreChip.svelte';
  import { SP, spOpen } from './spstate.svelte.js';
  import { time, range } from './time.js';
  import Splitter from './Splitter.svelte';
  import ColSplitter from './ColSplitter.svelte';
  import { t as tt, lazy, locale } from './i18n.svelte.js';
  import { H as HOUR, dayStart, dayQuery, dayPills, nextTarget, todayHours, DayCache, emptyGuide } from './epgwin.js';
  import { TV, zoom, unzoom } from './tv.js';
  import { okFull } from './tvcfg.js';
  import { mergeGroups, chipOf, splitChips } from './livechips.js';
  import { foldName } from './searchq.js';
  import { progIndex, progSearch, PQ_MIN, PQ_WAIT } from './guidesearch.js';
  import { progState, shortDur, firstLine } from './guideinfo.js';
  import { progParser, trimToday, stickX } from './guideparse.js';
  import { descStore } from './guidedesc.js';
  import { colTime, vStep, vKey, pageDue } from './guidenav.js';
  const guideDef = () => (innerHeight / zoom()) * 0.32;
  // TV: dock size fixed (no resize bar), the guide keeps the rest of the screen
  const dockH = $derived(TV ? guideDef() : (P.dockH ?? guideDef()));
  const mem = TV && keep.on ? { ...keep } : null; // TV: restore this mount from the last visit

  let { channelId = null, full = null } = $props(); // dev141: full = a #/live/<ch>/full route object (App.svelte)

  const PX = 4; // px per minute; 30 min = 120 px
  const MIN = 60000;
  const ROW_H = 52;
  const HEAD_H = 32;
  const BUF = 6;
  const TICK = 15000; // now-line update
  const REFRESH = 30 * MIN; // roll the 12 h window forward
  const LEAD = 0.18; // now line sits this far into the timeline

  // Channel column width: drag handle, persisted
  const CH_KEY = 'zapp.guideChW';
  const CH_DEF = typeof innerWidth !== 'undefined' && innerWidth / zoom() < 700 ? 128 : 220;
  const CH_MIN = 64;
  const CH_ICON = 112; // below this width: logo only
  const CH_CAP = 480;
  let chWant = $state(readChW());
  let gridW = $state(0);
  const chMax = $derived(Math.max(CH_MIN, Math.min(CH_CAP, (gridW || 1000) * 0.6)));
  const CH_W = $derived(Math.min(chWant, chMax));
  function readChW() {
    try {
      const v = Number(localStorage.getItem(CH_KEY));
      if (v) return Math.min(CH_CAP, Math.max(CH_MIN, v));
    } catch {}
    return CH_DEF;
  }
  function setChW(v, persist) {
    chWant = v == null ? CH_DEF : Math.round(Math.min(chMax, Math.max(CH_MIN, v)));
    if (!persist) return;
    try {
      if (v == null) localStorage.removeItem(CH_KEY);
      else localStorage.setItem(CH_KEY, String(chWant));
    } catch {}
  }

  // Big payload: $state.raw (no deep proxy), replaced whole on reload
  let guide = $state.raw(null);
  let gerr = $state('');
  let group = $state(mem ? mem.group : null);
  let now = $state(Date.now());
  let sel = $state.raw(mem?.sel ?? { r: 0, p: 0 }); // always replaced, never mutated
  let gridEl = $state();
  let scrollTop = $state(0);
  let viewH = $state(600);
  // Horizontal virtualisation: render only programs near the viewport.
  // scrollLeft is tracked in 30 min steps so scrolling and the follow tick
  // re-render nothing until a step is crossed.
  const XSTEP = 30 * PX;
  let xq = $state(0);
  const xa = $derived((xq - 1) * XSTEP);
  const xb = $derived((xq + 2) * XSTEP + (gridW || 2000));
  const inX = (progs, a, b) => progs.filter((p) => p.x < b && p.x + p.w > a);
  // TV: scrollLeft for the pinned titles below (.prog.stk). A sticky title is a composited layer of its own;
  // on every cell (dev38-53: ~280 layers) the TV paid for it on each D-pad move. Only the cells that begin
  // left of the view need it (about one per row). Web: every cell, as before (GPU, wheel scroll).
  let sx = $state(0);
  let scrolledToNow = !!mem; // TV restore: selection is already where it was
  let selS = null; // start of the selected program across a guide reload

  // dev58 day pills: view = local midnight of the shown day (null = Today: the base window, now-1 h on).
  // Only the shown day is parsed; fetched days wait in a small LRU (TV 2, web 3). One fetch in flight.
  let view = $state(null);
  let dayG = $state.raw(null);
  let todayH = $state(0); // 0 = the 12 h first paint; else Today runs to midnight (todayHours)
  let loadingDay = $state(null);
  let emptyFrom = $state(Infinity); // first day that came back with no EPG (it and later pills dim)
  let dayErr = $state('');
  let switching = false; // a view switch: the roll effect leaves the scroll alone (land() sets it)
  const cache = new DayCache(TV ? 2 : 3);
  let ctrl = null;
  const cur = $derived(view == null ? guide : dayG);

  let painted = false;
  function loadGuide(after) {
    const h = todayH ? Math.max(12, todayHours(Date.now() - HOUR, Date.now()) || 12) : 12;
    fetch(`/api/guide?hours=${h}`)
      .then((r) => (r.ok ? (fromGuide(r), r.json()) : Promise.reject(r.status))) // dev97: DVR markers (header)
      .then((g) => {
        if (view == null) selS = rows[sel.r]?.progs[sel.p]?.s ?? null;
        guide = trimToday(g, Date.now(), h); // dev107: the 5 min step body cut to this minute (as before)
        gerr = '';
        if (TV && !painted) (painted = true), tick().then(() => requestAnimationFrame(() => dispatchEvent(new Event('zappguidepaint')))); // dev107: hls preload may start (player.svelte.js)
        if (after && view == null) after();
      })
      .catch(() => {
        if (!guide) gerr = tt('guide.loadErr');
      });
  }

  $effect(() => {
    loadData();
    loadGuide();
    // now line: no ticks while the tab is hidden, catch up on return
    const t = setInterval(() => !document.hidden && (now = Date.now()), TICK);
    // 30 min refresh skipped while hidden (missed = load on return)
    let away = 0, missed = false;
    const g = setInterval(() => (document.hidden ? (missed = true) : loadGuide()), REFRESH);
    // back after a long spell away (TV sleep: the 30 min timer may not have run): fresh guide at once
    const vis = () => {
      if (document.hidden) return void (away = Date.now());
      now = Date.now();
      if (missed || (away && now - away > 10 * MIN)) loadGuide();
      away = 0;
      missed = false;
    };
    document.addEventListener('visibilitychange', vis);
    const woke = (e) => +e.detail > 10 * MIN && loadGuide(); // APK 0.3.3+ after sleep
    addEventListener('zappwake', woke);
    return () => {
      document.removeEventListener('visibilitychange', vis);
      removeEventListener('zappwake', woke);
      clearInterval(t);
      clearInterval(g);
      clearTimeout(settleT);
      clearTimeout(tipT);
    };
  });

  // Dispatcharr's channels / EPG changed (server change watch, data.svelte.js): fresh guide at once
  $effect(() => {
    if (!D.gen) return;
    untrack(() => {
      cache.clear();
      dsc.clear(); // dev107: EPG changed: descriptions asked again
      emptyFrom = Infinity;
      loadGuide();
      if (view != null && win && gridEl) pickDay(view, win.s + (gridEl.scrollLeft / PX) * MIN, true);
    });
  });

  const today = $derived(dayStart(now));
  const pills = $derived(dayPills(today, locale(), { today: tt('guide.today'), tomorrow: tt('guide.tomorrow') }));
  // A new day: Today is the base window again, a shown day that is now in the past goes back to Today
  let prevToday = null;
  $effect(() => {
    const d = today;
    untrack(() => {
      if (prevToday != null && d !== prevToday) {
        todayH = 0;
        emptyFrom = Infinity;
        if (view != null && view < d) showToday();
      }
      prevToday = d;
    });
  });

  // After a switch: scroll so time t sits at the left edge, the ring on the programme at t (same row)
  function land(t) {
    tick().then(() => {
      switching = false;
      if (!gridEl || !win) return;
      const row = rows[sel.r];
      if (row && sel.p >= 0) sel = { r: sel.r, p: nowIndex(row.progs, Math.max(t, win.s)) };
      gridEl.scrollLeft = Math.max(0, ((t - win.s) / MIN) * PX - (TV ? 0 : 60));
      if (sel.p >= 0) reveal();
    });
  }

  function showToday() {
    ctrl?.abort();
    ctrl = null;
    loadingDay = null;
    dayErr = '';
    if (view != null) {
      switching = true;
      view = null;
      dayG = null;
      const row = rows[sel.r];
      if (row && sel.p >= 0) sel = { r: sel.r, p: nowIndex(row.progs, now) };
    }
    follow = true;
  }

  // One local day from the pills (OK / click only: no fetch on focus) or Right past a window's end (t)
  function pickDay(day, t = null, fresh = false) {
    if (day === today) return t == null ? jumpNow() : (showToday(), (follow = false), land(t));
    ctrl?.abort();
    ctrl = null;
    const k = dayQuery(day);
    const show = (g) => {
      switching = true;
      dayG = g;
      view = day;
      follow = false;
      dayErr = '';
      if (emptyGuide(g)) emptyFrom = Math.min(emptyFrom, day);
      else if (day >= emptyFrom) emptyFrom = Infinity;
      land(t ?? day);
    };
    const hit = !fresh && cache.get(k);
    if (hit) return show(hit);
    loadingDay = day;
    const c = (ctrl = new AbortController());
    fetch(`/api/guide?${k}`, { signal: c.signal })
      .then((r) => (r.ok ? (fromGuide(r), r.json()) : Promise.reject(r.status)))
      .then((g) => {
        if (ctrl !== c) return;
        ctrl = null;
        loadingDay = null;
        cache.put(k, g);
        show(g);
      })
      .catch(() => {
        if (ctrl !== c) return; // aborted by a newer pick
        ctrl = null;
        loadingDay = null;
        dayErr = tt('guide.dayErr');
      });
  }

  // Right at the end of the window: Today grows to midnight (same start, no jump), then the next day
  function goNext() {
    if (!win || loadingDay != null) return false;
    const tgt = nextTarget(win.e, today, view, guide ? Date.parse(guide.start) : now, Date.now());
    if (!tgt) return false;
    const t = win.e;
    if (tgt.kind === 'today') {
      todayH = tgt.hours;
      loadGuide(() => land(t));
    } else pickDay(tgt.day, t);
    return true;
  }

  // Window aligned to 30-min slots
  const win = $derived.by(() => {
    if (!cur) return null;
    const s = Math.floor(Date.parse(cur.start) / (30 * MIN)) * 30 * MIN;
    const e = Math.ceil(Date.parse(cur.end) / (30 * MIN)) * 30 * MIN;
    return { s, e, w: ((e - s) / MIN) * PX };
  });
  const slots = $derived(win ? Array.from({ length: (win.e - win.s) / (30 * MIN) }, (_, i) => win.s + i * 30 * MIN) : []);

  // dev107: programmes parsed lazily, once per load and row (guideparse.js): only rows that render, or that the
  // D-pad / details touch; the title search parses all on its first query
  const parsed = $derived(progParser(cur, win, PX, MIN));

  // Search by channel name or number
  let query = $state('');
  let searchEl;
  // accent/case/apostrophe-free like the server fold: 'cafe' finds 'Café', 'nicks' finds "Nick's" (searchq.foldName)
  const fold = foldName;
  const folded = new WeakMap(); // channel object -> folded name, computed once per channel list
  const fname = (c) => {
    let f = folded.get(c);
    if (f === undefined) folded.set(c, (f = fold(c.name)));
    return f;
  };
  const q = $derived(fold(query.trim()));
  const match = (c, t) => !t || fname(c).includes(t) || String(c.number ?? '').startsWith(t);
  // dev93: programme titles too (guidesearch.js): debounced, over the loaded window, index built on the first
  // search of 2+ characters per guide load (nothing at all while the box is empty)
  let pq = $state('');
  $effect(() => {
    const v = q;
    if (v.length < PQ_MIN) return void (pq = '');
    const id = setTimeout(() => (pq = v), PQ_WAIT);
    return () => clearTimeout(id);
  });
  let pidx = null;
  let pidxOf = null;
  const ph = $derived.by(() => {
    if (pq.length < PQ_MIN) return null;
    if (pidxOf !== parsed) (pidx = progIndex(parsed.all(), fold)), (pidxOf = parsed);
    return progSearch(pidx, pq, untrack(() => now));
  });
  const chById = $derived(ph ? new Map(D.channels.map((c) => [String(c.id), c])) : null);
  const hits = $derived(ph && chById ? ph.hits.filter((h) => chById.has(h.cid) && inChip(chById.get(h.cid), gsel)) : []);
  let hitsEl = $state();
  // A hit: on now -> play the channel; later -> that programme selected in the grid (OK / R: reminder, menu)
  async function pickHit(h) {
    const r = rows.findIndex((x) => String(x.ch.id) === h.cid);
    if (r < 0) return;
    if (h.p.s <= Date.now() && h.p.e > Date.now()) return playRow(rows[r]);
    const p = rows[r].progs.findIndex((x) => x.s === h.p.s);
    sel = { r, p: Math.max(0, p) };
    pin = rows[r].ch.id;
    await tick();
    gridEl?.focus();
    reveal();
  }
  function hitsKey(e) {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      sel = { r: 0, p: -1 };
      pin = rows[0]?.ch.id ?? null;
      gridEl?.focus();
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      searchEl?.focus();
    }
  }
  const hitWhen = (p) => (p.s <= now ? tt('guide.hitNow') : `${new Date(p.s).toDateString() === new Date(now).toDateString() ? '' : new Date(p.s).toLocaleDateString(locale(), { weekday: 'short' }) + ' '}${time(p.s)}`);
  $effect(() => {
    const on = (e) => {
      const t = e.target;
      if (e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey) return;
      if (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName)) return;
      e.preventDefault();
      searchEl?.focus();
    };
    addEventListener('keydown', on);
    return () => removeEventListener('keydown', on);
  });
  let daysEl = $state(null);
  let chipsEl = $state(null);
  function searchKey(e) {
    if (e.key === 'ArrowDown' && hits.length && hitsEl) {
      e.preventDefault(); // dev93: into the programme hits first
      hitsEl.querySelector('button')?.focus();
    } else if (TV && e.key === 'ArrowDown' && (chipsEl?.querySelector('.on') || chipsEl?.querySelector('button'))) {
      e.preventDefault(); // 1.3.3.1-dev2: TV: search Down = the channel categories (the row right under it; day pills below)
      (chipsEl.querySelector('.on') || chipsEl.querySelector('button')).focus();
    } else if (e.key === 'ArrowDown' || e.key === 'Enter') {
      e.preventDefault();
      sel = { r: 0, p: -1 };
      pin = rows[0]?.ch.id ?? null;
      gridEl?.focus();
      if (gridEl) gridEl.scrollTop = 0;
    } else if (e.key === 'Escape' && query) {
      e.preventDefault(); // used up: the TV Back key (tvnav.js) clears first, then goes back
      query = '';
    }
  }

  // Group chips: near-duplicate names merged into one chip (livechips.js), once per group list
  const chipSet = $derived(mergeGroups(D.groups));
  const chipRows = $derived(splitChips(chipSet.chips)); // dev4: Teamarr groups beside search + Live now
  // The selected chip (a restored id of a group merged into another chip selects that chip)
  // Channel collections (chancoll.js): one uuid Set each, once per collections change; a deleted one -> All
  const collMap = $derived(collSets(D.colls));
  const gsel = $derived(
    group == null || group === FAV ? group : isColl(group) ? groupOk(group, collMap, D.collsOk) : chipOf(chipSet.of, group),
  );
  const inChip = (c, g) =>
    g == null || g === FAV ? inGroup(c, g) : isColl(g) ? !!collMap.get(g)?.has(c.uuid) : chipOf(chipSet.of, c.group_id) === g;

  // dev110: custom order (Favourites / collections, Settings) and the Last watched sort. The seen times are a
  // snapshot taken when the sort or group changes: zapping never reorders the list under the D-pad / CH+/-.
  const arr = $derived.by(() => {
    const sort = CO.sort;
    const ord = orders();
    if (sort === 'num' && !ord) return null;
    void gsel;
    return { sort, ord, colls: D.colls, seen: sort === 'last' ? untrack(seenMap) : null };
  });
  const noData = $derived(tt('guide.noData'));
  const rows = $derived.by(() => {
    const pp = parsed; // dev107: read here, so a new load gives new rows (the getters below only use these)
    const w = win;
    const nd = noData;
    return arrange(
      D.channels.filter((c) => inChip(c, gsel) && (match(c, q) || !!ph?.chans.has(String(c.id)))),
      gsel,
      arr,
    ).map((ch) => {
        let pr = null; // dev107: parsed on first use (a row on screen, the D-pad, details), then kept
        return {
          ch,
          get progs() {
            if (pr) return pr;
            const progs = pp.get(ch.id);
            return (pr = progs.length
              ? progs
              : w
                ? [{ title: nd, none: true, s: w.s, e: w.e, x: 0, w: w.w, description: '', j: 0 }]
                : []);
          },
        };
      });
  });

  const first = $derived(Math.max(0, Math.floor((scrollTop - HEAD_H) / ROW_H) - BUF));
  const last = $derived(Math.min(rows.length, Math.ceil((scrollTop + viewH) / ROW_H) + BUF));
  // Same row objects as `rows` (no per-scroll copies): keyed each keeps their DOM
  const visible = $derived(rows.slice(first, last));
  // TV sticky titles (one layer each): only rows on screen, not the BUF rows above / below (dev58)
  const vr0 = $derived(Math.floor((scrollTop - HEAD_H) / ROW_H));
  const vr1 = $derived(Math.ceil((scrollTop + viewH) / ROW_H));

  const nowX = $derived(win ? ((now - win.s) / MIN) * PX : 0);
  // Details: a selected program, or what is airing now on a pinned channel
  let pin = $state(mem ? mem.pin : null);

  // Wide mode: full-width player, details in a bar under it (persisted)
  // Web 4-up: the 2x2 box is capped at half the window height and keeps the details beside it (a full-width
  // 2x2 in Wide mode was taller than the window and pushed the guide off screen). CSS min(), no resize handler.
  const four = $derived(!TV && P.layout === 4);
  const wide = $derived(!TV && S.guideWide && !four); // TV: player top right, guide below (never full width)
  let previewEl = $state();
  const setWide = (v) => setSetting('guideWide', v);
  // Double-click a channel cell: player to max height (same path as dragging
  // the bar fully down); again restores the previous height.
  let prevH; // undefined = nothing to restore
  function maxToggle(row) {
    playRow(row);
    const max = dockLimits().max;
    if (prevH !== undefined && P.dockH === max) {
      setDockH(prevH);
      prevH = undefined;
    } else {
      prevH = P.dockH;
      setDockH(max);
    }
    snap(P.dockH);
  }

  // Resize bar snap: wide once the 16:9 player would pass 60% of the row
  function snap(h) {
    if (h == null) return setWide(false);
    const w = previewEl?.clientWidth || innerWidth;
    const want = ((P.layout === 2 ? 2 : 1) * h * 16) / 9 > 0.6 * w;
    if (want !== wide) setWide(want);
  }
  const detail = $derived.by(() => {
    if (pin != null) {
      const ch = D.channels.find((c) => c.id === pin);
      if (!ch) return null;
      const progs = parsed.get(ch.id);
      const prog = progs.find((p) => p.s <= now && p.e > now) || {
        title: progs.length ? tt('guide.nothingNow') : noData,
        none: true,
        description: '',
      };
      return { ch, prog };
    }
    const row = rows[sel.r];
    return row && row.progs[sel.p] ? { ch: row.ch, prog: row.progs[sel.p] } : null;
  });

  // Info strip (UI idea #4): the focused programme above the grid while no preview box shows it (player off).
  // TV: 100 ms debounce, so a held D-pad does not re-render the strip (or the preview box details) per row;
  // it reads the EPG already loaded, no network.
  let info = $state.raw(null);
  $effect(() => {
    const d = detail;
    if (!TV) return void (info = d);
    const t = setTimeout(() => (info = d), 100);
    return () => clearTimeout(t);
  });
  const shown = $derived(TV ? info : detail); // preview box details (web: at once)
  const ist = $derived(info ? progState(info.prog, now) : null);
  // dev107: descriptions on select (guidedesc.js; the grid body has none): one request per channel and data set,
  // then cached. info = the settled selection (TV: after its 100 ms debounce); dgen re-renders when one lands.
  const dsc = descStore();
  let dgen = $state(0);
  const descOf = (d, _g) => (d && !d.prog.none && d.prog.start ? (d.prog.description ?? dsc.peek(d.ch.id, d.prog.start) ?? '') : '');
  $effect(() => {
    const d = info;
    if (!d || d.prog.none || !d.prog.start || d.prog.description != null) return;
    if (dsc.peek(d.ch.id, d.prog.start) !== undefined) return;
    const row = untrack(() => parsed.get(d.ch.id));
    let live = true;
    const t = setTimeout(() => dsc.load(d.ch.id, d.prog.start, row).then(() => live && dgen++), TV ? 0 : 80);
    return () => ((live = false), clearTimeout(t));
  });
  const dst = $derived(TV && shown && !P.off ? progState(shown.prog, now) : null); // TV preview box: same bar
  const hint = $derived(TV ? tt(MV.pick ? 'guide.hintPick' : 'guide.hintTv') : tt('guide.hintWeb'));

  let pinSkipped = false;
  // A channel started some other way (Live, hash link): show what it airs now
  $effect(() => {
    const id = P.ch?.id;
    if (id == null) return;
    if (mem && id === mem.ch && !pinSkipped) return void (pinSkipped = true); // TV restore keeps its spot
    untrack(() => {
      pin = id;
      const r = rows.findIndex((x) => x.ch.id === id);
      if (r >= 0) sel = { r, p: -1 };
    });
  });

  // Keep selection valid and default it to the program airing now
  $effect(() => {
    if (!rows.length) return;
    if (sel.r >= rows.length) sel = { r: rows.length - 1, p: 0 };
    else if (sel.p >= 0 && rows[sel.r].progs.length && !rows[sel.r].progs[sel.p])
      sel = { r: sel.r, p: nowIndex(rows[sel.r].progs, now) };
    // A row with no guide data has nothing to pick: leave sel alone. Writing p = 0 there made a
    // new sel every run and looped this effect (effect_update_depth_exceeded on cold #/live).
  });

  $effect(() => {
    if (gridEl && win && !scrolledToNow) {
      scrolledToNow = true;
      const r = rows[sel.r];
      if (r) sel = { r: sel.r, p: nowIndex(r.progs, now) };
    }
  });

  function nowIndex(progs, t) {
    const i = progs.findIndex((p) => p.s <= t && p.e > t);
    return i < 0 ? 0 : i;
  }

  // Auto-follow the now line; paused by a manual horizontal scroll,
  // resumed by the Now button or scrolling back near the line.
  let follow = $state(mem ? mem.follow : true);
  let autoLeft = -1; // scrollLeft we last set while following
  let settleT;
  const followX = () => Math.max(0, nowX - (gridEl.clientWidth - CH_W) * LEAD);
  function applyFollow() {
    gridEl.scrollLeft = followX();
    autoLeft = gridEl.scrollLeft;
  }
  $effect(() => {
    if (!gridEl || !win || !follow || view != null) return;
    void nowX, CH_W, gridW; // re-run on tick, window roll, column or viewport resize
    applyFollow();
  });

  // TV: back to where the guide was on the last visit (scroll), then keep that spot up to date
  let restored2 = !mem;
  $effect(() => {
    if (restored2 || !gridEl || !win || !rows.length) return;
    restored2 = true;
    untrack(() => {
      gridEl.scrollTop = mem.top;
      if (!follow) gridEl.scrollLeft = mem.left;
    });
  });
  $effect(() => {
    if (!TV) return;
    // a later day is not kept: the next visit opens on Today (channel column of the same row)
    const day = view != null;
    Object.assign(keep, { on: true, group, sel: day ? { r: sel.r, p: -1 } : sel, pin, follow: day || follow, ch: P.ch?.id ?? null });
  });

  // Window rolled forward: keep the view on the same times when not following
  let prevS = null;
  $effect(() => {
    const s = win?.s;
    if (s == null) return;
    untrack(() => {
      if (switching) {
        prevS = s;
        selS = null;
        return;
      }
      if (prevS != null && s !== prevS) {
        if (!follow && gridEl) gridEl.scrollLeft -= ((s - prevS) / MIN) * PX;
        const row = rows[sel.r];
        if (row && selS != null && sel.p >= 0) {
          const j = row.progs.findIndex((p) => p.s === selS);
          sel = { r: sel.r, p: j >= 0 ? j : nowIndex(row.progs, now) };
        }
      }
      prevS = s;
      selS = null;
    });
  });

  function measure() {
    scrollTop = gridEl.scrollTop;
    if (TV && restored2) {
      keep.top = scrollTop;
      keep.left = gridEl.scrollLeft;
    }
    viewH = gridEl.clientHeight;
    if (gridEl.clientWidth !== gridW) gridW = gridEl.clientWidth;
    if (TV) {
      const e = stickX(gridEl.scrollLeft, PX); // dev107: changes once per minute of scroll (guideparse.js)
      if (e !== sx) sx = e;
    }
    const q = Math.floor(gridEl.scrollLeft / XSTEP);
    if (q !== xq) xq = q;
    hideTip();
    if (follow) {
      if (autoLeft >= 0 && Math.abs(gridEl.scrollLeft - autoLeft) > 2) {
        follow = false;
        autoLeft = -1;
      }
    }
    if (!follow && win) {
      clearTimeout(settleT);
      settleT = setTimeout(() => {
        if (!gridEl || follow || view != null) return; // a later day never follows the now line
        const near = Math.max(48, (gridEl.clientWidth - CH_W) * 0.08);
        if (Math.abs(gridEl.scrollLeft - followX()) < near) follow = true;
      }, 600);
    }
  }

  // Vertical: bring a row into view (centred) if it is off screen
  function revealRow(r) {
    if (!gridEl || r < 0) return;
    const top = HEAD_H + r * ROW_H;
    if (top - HEAD_H >= gridEl.scrollTop && top + ROW_H <= gridEl.scrollTop + gridEl.clientHeight) return;
    gridEl.scrollTop = Math.max(0, top - HEAD_H - (gridEl.clientHeight - HEAD_H - ROW_H) / 2);
  }
  // TV group dropdown (GroupPick.svelte): same order as the chips
  const groupItems = $derived(
    TV
      ? [
          { id: null, name: tt('guide.all') },
          { id: FAV, name: tt('guide.favs') },
          ...collItems(D.colls),
          ...chipSet.chips.map((g) => ({ id: g.id, name: g.name })),
        ]
      : [],
  );
  const playingRow = () => rows.findIndex((x) => x.ch.id === P.ch?.id);

  // Scroll to the playing channel on open and when it changes
  let shownId = mem?.ch ?? null; // TV restore: the playing channel was shown already
  $effect(() => {
    const id = P.ch?.id;
    if (id == null || id === shownId || !gridEl || !win || !rows.length) return;
    untrack(() => {
      const r = playingRow();
      if (r < 0) return;
      shownId = id;
      if (TV && sel.r !== r) sel = { r, p: sel.p < 0 ? -1 : nowIndex(rows[r].progs, now) };
      revealRow(r);
    });
  });

  // TV double-tap Back (tvnav.js 'tvtop'), a held Up on the first row, OK on the Today pill: first channel row,
  // top of the list, time back to now. dev144: the ring on the programme airing now (was the channel column); a
  // later day shown: the Today rows come a tick later, the ring follows them.
  function toTop(grid = false) {
    if (!rows.length) return;
    showToday();
    const at = () => rows[0] && (sel = { r: 0, p: TV && rows[0].progs.length ? nowIndex(rows[0].progs, now) : -1 });
    at();
    pin = rows[0].ch.id;
    follow = true;
    if (gridEl) gridEl.scrollTop = 0;
    if (gridEl && win) applyFollow();
    tick().then(at);
    if (grid) gridEl?.focus({ preventScroll: true });
  }

  function jumpNow() {
    showToday();
    follow = true;
    if (gridEl && win) applyFollow();
    revealRow(playingRow());
  }

  // Channel hover card (mouse only, after a short delay, kept on screen)
  let tip = $state.raw(null);
  let tipEl = $state();
  let tipT;
  function tipEnter(e, ch) {
    if (e.pointerType !== 'mouse') return;
    clearTimeout(tipT);
    const el = e.currentTarget;
    tipT = setTimeout(() => {
      if (!el.isConnected) return;
      const r = el.getBoundingClientRect();
      tip = { ch, l: r.left, r: r.right, y: r.top + r.height / 2 };
    }, 300);
  }
  function hideTip() {
    clearTimeout(tipT);
    if (tip) tip = null;
  }
  const tipGroup = $derived(tip ? chipSet.chips.find((g) => g.id === chipOf(chipSet.of, tip.ch.group_id))?.name : null);
  $effect(() => {
    if (!tip || !tipEl) return;
    const z = zoom(); // TV scale: style px = screen px / zoom
    const b = unzoom(tipEl.getBoundingClientRect(), z);
    const vw = innerWidth / z,
      vh = innerHeight / z;
    let x = tip.r / z + 8;
    if (x + b.width > vw - 8) x = tip.l / z - b.width - 8;
    x = Math.max(8, Math.min(x, vw - b.width - 8));
    const y = Math.max(8, Math.min(tip.y / z - b.height / 2, vh - b.height - 8));
    tipEl.style.transform = `translate(${Math.round(x)}px,${Math.round(y)}px)`;
    tipEl.style.visibility = 'visible';
  });

  let asked = null; // TV: channel OK just started (P.ch follows on the route change)
  let fullFor = $state(null);
  let fromFor = null; // dev142: fullFor set by a /full route: the hash before it (P.fullFrom once full screen is on)
  // dev140: the guide is a sports surface (status poll asks '?sp=1', chips + Live now pill); Live now view = a
  // lazy dialog (LiveNow.svelte, strings 'sports') opened by the pill; OK there plays like a guide OK
  // (not while the player is full screen over it: the TV channel list is its own surface then)
  // dev142: back from full screen the surface opens again 1.5 s later (its pull + chip re-render stay out of the
  // Back frame); the first open (page mount) is at once
  let spLate = false;
  $effect(() => {
    if (P.full) return void (spLate = true);
    if (!spLate) return untrack(spOpen);
    let close = null;
    const t = setTimeout(() => (close = spOpen()), 1500);
    return () => (clearTimeout(t), close?.());
  });
  let lnOpen = $state(false);
  let lnBtn = $state();
  function lnPlay(cid) {
    const ch = D.channels.find((c) => c.id === cid);
    if (!ch) return;
    lnOpen = false;
    if (!TV) return playRow({ ch });
    if (!P.off && P.ch?.id === ch.id) return (P.full = true);
    playRow({ ch });
    fullFor = ch.id; // TV: full screen (native player) once it is on
    fromFor = null;
  }
  $effect(() => {
    if (fullFor == null) return;
    if (P.ch?.id === fullFor && !P.off) (P.fullFrom = fromFor), (P.full = true);
    if (P.ch?.id === fullFor || asked !== fullFor) (fullFor = null), (fromFor = null);
  });
  function playRow(r) {
    if (!r) return;
    asked = r.ch.id;
    const h = `#/live/${r.ch.id}`;
    if (location.hash === h) {
      P.handled = r.ch.id;
      if (P.ch?.id !== r.ch.id) play(r.ch);
    } else if (TV && location.hash.startsWith('#/live')) location.replace(h); // TV: Back leaves Live, not zaps
    else location.hash = h;
  }

  // dev109: the TV channel list (ChanList.svelte) over full-screen video reads the guide's group (to open
  // on it), sets it after a tune from another group (CH+/- walk that group then; the search clears), and the
  // programme airing now from the parsed EPG (memoized per channel; Today view only, else none). No fetch.
  $effect(() => {
    // dev110: zap.now on the web too (audio-only card in the live player shows the airing programme)
    zap.now = (id) => {
      if (view != null || !win) return null;
      const t = Date.now();
      for (const p of parsed.get(id)) if (p.s <= t && t < p.e) return p;
      return null;
    };
    if (TV) {
      zap.group = () => gsel;
      zap.setGroup = (g) => ((query = ''), (group = g));
    }
    return () => (keepNow(), (zap.group = zap.setGroup = zap.now = null));
  });

  // dev142: leaving the Live page: the playing channel's airing + next programmes for the TV mini player caption
  // (Player.svelte; other pages have no guide data). Today view only, at most 4, no fetch.
  function keepNow() {
    const id = P.ch?.id;
    const l = [];
    if (TV && id != null && view == null && win) {
      const t = Date.now();
      for (const p of parsed.get(id)) if (p.e > t && !p.none && (l.push({ t: p.title || '', s: p.s, e: p.e }), l.length >= 4)) break;
    }
    LNOW.id = l.length ? id : null;
    LNOW.list = l;
  }

  // dev110: web channel number entry (same state machine as the TV, numentry.js): digits on the Live page
  // gather top right with the matching channel, 1.5 s after the last one (or Enter) it plays; Esc cancels. Not
  // while typing, in a dialog / menu, or in multiview (1-4 pick a tile there). TV: tvnum.js (everywhere).
  $effect(() => {
    if (TV) return;
    const pad = numPad('webnumpad', () => tt('guide.numNone'));
    const N = numEntry({
      list: () => D.channels,
      ready: () => D.loaded,
      go: (c) => playRow({ ch: c }),
      show: pad.show,
      hide: pad.hide,
      busy: () => P.layout > 1 || !!document.querySelector('[aria-modal="true"], dialog[open], [role="menu"], [role="dialog"]'),
    });
    const on = (e) => {
      const a = document.activeElement;
      const typing = !!a && (a.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName));
      if (N.keydown(e, typing)) {
        e.preventDefault();
        e.stopImmediatePropagation();
      }
    };
    addEventListener('keydown', on, true);
    return () => {
      removeEventListener('keydown', on, true);
      N.cancel();
    };
  });

  // TV remote: channel up/down (Player.svelte) walks this page's list (group / search) and wraps
  $effect(() => {
    if (!TV) return;
    // skip(ch): multiview passes over channels another tile already shows
    zap.step = (d, skip) => {
      const n = rows.length;
      if (!n) return false;
      const i = rows.findIndex((x) => x.ch.id === P.ch?.id);
      let j = i < 0 ? (d > 0 ? 0 : n - 1) : (i + d + n) % n;
      for (let k = 1; k < n && skip?.(rows[j].ch); k++) j = (j + d + n) % n;
      playRow(rows[j]);
      return true;
    };
    return () => (zap.step = null);
  });

  // Multiview: restore other tiles' channels once channels load
  let restored = false;
  $effect(() => {
    if (restored || !D.loaded) return;
    restored = true;
    untrack(() => {
      const byId = (id) => D.channels.find((c) => c.id === id);
      for (let i = 0; i < P.layout; i++) {
        const ch = byId(savedTiles.ids?.[i]);
        if (i !== P.active && ch && !T[i].ch) T[i].ch = ch;
      }
      // Fresh open: no autoplay, guide only
      if ((channelId != null || P.ch) && P.dockEl && !P.floating) resumeOthers();
    });
  });
  const LAYOUTS = $derived([1, 2, 4].filter((n) => n <= maxTiles()));
  $effect(() => {
    if (P.layout > maxTiles()) untrack(fitTiles); // cap lowered in Settings (or by another browser)
  });
  const distinct = $derived(new Set(T.slice(0, P.layout).map((t) => t.ch?.id).filter((x) => x != null)).size);
  const dockW = $derived(((P.layout === 2 && !TV ? 2 : 1) * dockH * 16) / 9); // TV: multiview grid inside one 16:9 box

  // Route -> playback in the preview dock
  let fullSeen = null;
  $effect(() => {
    const id = channelId;
    const ch = D.channels.find((c) => c.id === id);
    // dev141: launcher card (#/live/<ch>/full): straight to the full-screen player (TV: native), once per route;
    // the same channel already on = full screen only (never a second start)
    if (ch && TV && full && full !== fullSeen) {
      fullSeen = full;
      untrack(() => {
        P.handled = id;
        if (!P.off && P.ch?.id === id) return void ((P.fullFrom = full.from ?? null), (P.full = true));
        asked = id;
        play(ch);
        fullFor = id;
        fromFor = full.from ?? null;
      });
      return;
    }
    if (ch && id !== P.handled) {
      P.handled = id;
      if (P.ch?.id !== id) play(ch);
    }
  });

  function reveal() {
    const p = rows[sel.r]?.progs[sel.p];
    if (!gridEl) return;
    const top = HEAD_H + sel.r * ROW_H;
    if (top - HEAD_H < gridEl.scrollTop) gridEl.scrollTop = top - HEAD_H;
    else if (top + ROW_H > gridEl.scrollTop + gridEl.clientHeight) gridEl.scrollTop = top + ROW_H - gridEl.clientHeight;
    if (!p) return;
    // Sideways only when too little of the programme shows: a long show that started earlier keeps the
    // timeline still while Up/Down walk the channels (no jitter)
    const vw = gridEl.clientWidth - CH_W;
    const x0 = gridEl.scrollLeft;
    const need = Math.min(p.w, TV ? 64 : vw / 3);
    if (p.x + p.w < x0 + need) gridEl.scrollLeft = Math.max(p.x, p.x + p.w - vw);
    else if (p.x > x0 + vw - need) gridEl.scrollLeft = p.x + Math.min(p.w, vw) - vw;
  }

  // OK on a row (TV: a short press, the grid is a [data-hold="ok"], tvnav.js sends 'tvok' on the keyup).
  // TV: OK on the channel already playing (or just started: OK twice) = full screen. Its control bar
  // is OK on the player itself (Player.svelte). Phase 2: TV config ok_fullscreen (default on, okFull) = the
  // first OK plays and goes full (the Live now lnPlay path); off = the two-step above. Back = the grid as left.
  function okRow(row) {
    if (!row) return;
    if (TV && MV.pick) return mvHook.pick?.(row.ch); // multiview pick mode (MvPick.svelte)
    if (TV && !P.off && (P.ch?.id === row.ch.id || asked === row.ch.id)) {
      if (P.ch?.id === row.ch.id) return (P.full = true);
      fromFor = null;
      return (fullFor = row.ch.id); // still switching: full screen once it is on
    }
    playRow(row);
    if (TV && okFull()) (fullFor = row.ch.id), (fromFor = null); // full screen once it is on
  }
  // Action menu of a channel / programme (TV: hold OK on the grid, desktop: right-click a cell). ActMenu sits at
  // the cell; on TV focus goes back to the grid. Short OK is unchanged (okRow).
  function rowActs(r, p, anchor) {
    const row = rows[r];
    if (!row) return;
    const ch = row.ch;
    const prog = p >= 0 ? row.progs[p] : null;
    const on = !P.off && P.ch?.id === ch.id;
    const full = () => {
      if (TV) {
        if (on) return (P.full = true);
        playRow(row);
        fullFor = ch.id;
        fromFor = null;
      } else {
        playRow(row);
        activeVideo()?.requestFullscreen?.().catch(() => {}); // still inside the click (user gesture)
      }
    };
    const items = [{ label: tt('guide.actFull'), run: full }];
    if (!on) items.push({ label: tt('guide.actPlay'), run: () => playRow(row) });
    // TV multiview: into the next free tile (lazy TV module)
    if (TV) items.push({ label: tt('guide.actMv'), run: () => (MV.pick ? mvHook.pick?.(ch) : (MV.pick = { tile: -1, id: ch.id })) });
    items.push({ label: tt(isFav(ch.id) ? 'guide.favOff' : 'guide.favOn'), run: () => toggleFav(ch.id) });
    if (prog && remOk(prog, Date.now()))
      items.push({ label: tt(hasRem(ch.id, prog.s) ? 'guide.remindOff' : 'guide.remind'), run: () => toggleReminder(ch, prog) });
    // dev97 DVR (main profile only: DV.ok is never set for kids or while the DVR is unreachable)
    if (DV.ok && prog && !prog.none && prog.e > Date.now()) {
      const m = recMark(ch.id, prog.s, prog.e);
      if (!m) items.push({ label: tt('guide.rec'), run: () => record(progBody(ch, prog)) });
      else if (m.rec) items.push({ label: tt('guide.recStop'), run: () => stopRec(m.id) });
      else items.push({ label: tt('guide.recCancel'), run: () => cancelRec(m.id) });
    }
    // dev103: Record series (a Dispatcharr series rule on this channel), or Stop recording series when one exists
    if (DV.ok && seriesOk(prog)) {
      const rule = ruleOf(prog.title, ch.id);
      if (rule) items.push({ label: tt('guide.recSeriesStop'), run: () => openSeries({ stop: rule, title: rule.title, ch: ch.id }) });
      else items.push({ label: tt('guide.recSeries'), run: () => openSeries({ title: prog.title, ch: ch.id, channel: ch.name }) });
    }
    // Hide (Settings > Hidden brings it back): this profile only, the row leaves the list at once
    items.push({ label: tt('guide.hideCh'), run: () => hideIt('channel', ch.id) });
    const chip = ch.group_id != null && chipSet.chips.find((g) => g.id === chipOf(chipSet.of, ch.group_id));
    if (chip) items.push({ label: tt('guide.hideGroup', { name: chip.name }), run: () => hideIt('group', chip.ids) });
    if (ch.uuid) items.push({ label: tt('guide.coll.menu'), run: () => collActs(ch, anchor) });
    items.push(reportItem(ch, TV ? gridEl : anchor)); // dev139: lazy picker chunk, nothing loads before the pick
    openActs(anchor || gridEl, items, TV ? gridEl : null);
  }
  // "Collections..." sub menu: each collection with a check (OK toggles, the menu stays for more), then New
  function collActs(ch, anchor) {
    const items = memberOf(D.colls, ch.uuid).map((c) => ({
      label: `${c.on ? '✓' : '\u2003'} ${c.name}`,
      run: () => {
        const done = collSet(c.id, ch.uuid, !c.on); // the list changes at once: menu again with the new check
        // out of the collection the guide shows: the row leaves, so no menu at it; focus stays in the grid
        if (c.on && gsel === `c:${c.id}`) {
          if (TV) queueMicrotask(() => gridEl?.focus({ preventScroll: true }));
        } else collActs(ch, anchor);
        done.then((r) => flash(r, c.on ? 'guide.coll.out' : 'guide.coll.in', c.name));
      },
    }));
    items.push({ label: tt('guide.coll.new'), run: () => (nameFor = ch) });
    openActs(anchor?.isConnected ? anchor : gridEl, items, TV ? gridEl : null); // the row may have left the list
  }
  let nameFor = $state.raw(null); // channel the "New collection" dialog adds to
  async function newColl(name) {
    const ch = nameFor;
    const r = await collCreate(name);
    if (r.err) return r.err; // the dialog shows it and stays open
    nameFor = null;
    if (ch) flash(await collSet(r.id, ch.uuid, true), 'guide.coll.in', name);
    if (TV) queueMicrotask(() => gridEl?.focus({ preventScroll: true }));
    return '';
  }
  function flash(r, ok, name) {
    hideMsg = r === 'ok' ? tt(ok, { name }) : tt(r === 'kid' ? 'guide.coll.kid' : r === 'full' ? 'guide.coll.full' : 'guide.hideErr');
    clearTimeout(hideT);
    hideT = setTimeout(() => (hideMsg = ''), 4000);
  }
  let hideMsg = $state('');
  let hideT = 0;
  async function hideIt(kind, id) {
    let r = 'ok';
    for (const x of Array.isArray(id) ? id : [id]) if ((r = await hideMark(kind, x)) !== 'ok') break; // a merged chip: every group in it
    hideMsg = r === 'ok' ? tt('guide.hidden') : r === 'all' ? tt('guide.hideAll') : tt('guide.hideErr');
    clearTimeout(hideT);
    hideT = setTimeout(() => (hideMsg = ''), 5000);
    if (r === 'ok' && TV) queueMicrotask(() => gridEl?.focus({ preventScroll: true })); // the row is gone: stay in the grid
  }
  function holdSel() {
    rowActs(sel.r, sel.p, gridEl?.querySelector('.chanbtn.sel, .prog.sel'));
  }
  function ctxCell(e) {
    const b = e.target.closest?.('[data-r]');
    if (!b || e.shiftKey) return;
    e.preventDefault();
    const r = +b.dataset.r,
      p = +b.dataset.p;
    sel = { r, p };
    pin = p < 0 ? rows[r]?.ch.id : null;
    rowActs(r, p, b);
  }

  // TV: one grid move per frame. A held D-pad repeats faster than a TV paints the guide; every repeat used
  // to queue a move + render, so the ring lagged and kept going after the key was let go.
  let moving = false;
  // dev144: held = e.repeat, or a 2nd keydown of the same key before its keyup (Sony WebView sends no repeat flag);
  // keyup / blur clears it. col = the time column Up / Down keep ({r, p, t}: valid while sel is still that cell).
  let downK = '',
    pageT = -1e9,
    col = null;
  const keyUp = () => (downK = '');
  const viewT = () => (win ? win.s + ((gridEl?.scrollLeft ?? 0) / PX) * MIN : now); // time at the view's left edge
  function onKey(e) {
    const held = TV && (e.repeat || downK === e.key);
    downK = e.key;
    if (TV && moving && held && e.key.startsWith('Arrow')) return e.preventDefault();
    const row = rows[sel.r];
    if (!row) return;
    let { r, p } = sel;
    // TV: Left from the channel column and Up from the first row leave the grid (tvnav.js: rail, filters: day
    // pills); a held Up stops on the first row (no fly-out), held there = first channel + Now + list top
    if (TV && e.key === 'ArrowUp' && r === 0 && !held && MV.pick && mvHook.up?.()) return e.preventDefault(); // pick banner
    const vk = vKey(e.key, r, held);
    if (TV && ((e.key === 'ArrowLeft' && p < 0) || vk === 'leave')) return;
    const vd = vk === 'leave' ? -1 : vk?.d; // web: Up on the first row stays (clamped)
    if (vk === 'top' || (vk && Math.abs(vk.d) > 1)) {
      // page steps / top: one per PAGE_MS while held (a TV repeat is faster than a page can be read)
      e.preventDefault();
      if (held && !pageDue(pageT, e.timeStamp || performance.now())) return;
      pageT = e.timeStamp || performance.now();
      if (vk === 'top') return toTop();
    }
    // TV: Right from the channel lands on the first programme in view (not hours back); Left walks back
    // to the programme on now (or the first in view), then the channel, then the rail
    const x0 = TV ? (gridEl?.scrollLeft ?? 0) + 4 : -Infinity;
    const seen = (q) => q && (q.x + q.w > x0 || q.e > now);
    if (TV && e.key === 'ArrowRight' && p < 0) {
      const j = nowIndex(row.progs, now); // on now if in view, else the first in view
      p = row.progs[j] && row.progs[j].x + row.progs[j].w > x0 ? j : Math.max(0, row.progs.findIndex(seen));
    }
    else if (TV && e.key === 'ArrowLeft') p = seen(row.progs[p - 1]) ? p - 1 : -1;
    else if (e.key === 'ArrowRight' && p >= 0 && p === row.progs.length - 1 && row.progs[p].e >= win.e - MIN) {
      if (!e.repeat) goNext(); // last programme reaches the window end: next chunk (held key: no chain)
      return e.preventDefault();
    } else if (e.key === 'ArrowRight') p = Math.min(row.progs.length - 1, p + 1);
    else if (e.key === 'ArrowLeft') p = Math.max(-1, p - 1);
    else if (vd) {
      // dev144: the time column stays put (was the programme start: long shows walked the ring to the left)
      const t = p < 0 ? null : col && col.r === r && col.p === p ? col.t : colTime(row.progs[p], viewT(), now);
      ({ r, p } = vStep(rows, sel, vd, t));
      col = t == null ? null : { r, p, t };
    } else if (e.key === 'Enter') {
      e.preventDefault();
      return okRow(row);
    } else if (e.key === 'r' || e.key === 'R') {
      if (toggleReminder(row.ch, row.progs[p])) e.preventDefault(); // future programme only
      return;
    } else return;
    e.preventDefault();
    sel = { r, p };
    pin = p < 0 ? rows[r].ch.id : null;
    reveal();
    if (TV) {
      moving = true;
      requestAnimationFrame(() => (moving = false));
    }
  }

  const hide = (e) => (e.currentTarget.style.visibility = 'hidden');
  // Clickable row bits are positioned off --cw (channel column width) so a
  // column drag rewrites one custom property, not every block's style.
</script>

{#snippet days()}
  <!-- Day pills: OK / click loads that day (cached), Left / Right between them on TV, Down to the grid -->
  <div class="days" data-nav-row bind:this={daysEl} role="group" aria-label={tt('guide.daysAria')}>
    {#each pills as d, i (d.day)}
      {@const on = (view ?? today) === d.day}
      <button
        class="chip day"
        class:on
        class:dim={d.day >= emptyFrom}
        class:busy={loadingDay === d.day}
        aria-pressed={on}
        title={d.day >= emptyFrom ? tt('guide.dayNoData') : undefined}
        onclick={() => (i === 0 ? (TV ? toTop(true) : jumpNow()) : pickDay(d.day))}>{d.label}</button
      >
    {/each}
  </div>
{/snippet}

<div class="guide" class:off={P.off}>
  <div class="preview" class:wide bind:this={previewEl} style={four ? `--dock-h:min(${dockH}px, 50vh);--dock-w:calc(var(--dock-h) * 16 / 9)` : `--dock-h:${dockH}px;--dock-w:${dockW}px`}>
    <div class="dock" use:dockTarget></div>
    {#if P.floating && P.ch}
      <div class="ph">
        <span>{tt('guide.miniPlaying')}</span>
        <button class="play" onclick={() => (P.floating = false)}>{tt('guide.dock')}</button>
      </div>
    {/if}
    <details class="info" open>
      <summary>{shown ? shown.prog.title : tt('guide.details')}</summary>
      {#if shown}
        <p class="meta">
          <!-- one string: whitespace before {/if} is trimmed ("4:30 AM ·7 NBC") -->
          {[shown.prog.none ? '' : `${range(shown.prog.s, shown.prog.e)} ·`, shown.ch.number, shown.ch.name].filter((x) => x != null && x !== '').join(' ')}
        </p>
        {#if dst?.at === 'now'}
          <p class="meta prow"><span class="ibar"><i style="transform:scaleX({dst.f})"></i></span>{tt('guide.leftShort', { t: shortDur(dst.leftMin) })}</p>
        {/if}
        {#if TV}<p class="meta small">{hint}{MV.pick ? '' : ` · ${tt('guide.hintNav')}`}</p>{/if}
        {#if descOf(shown, dgen)}<p class="desc">{descOf(shown, dgen)}</p>{/if}
        {#if !TV}<!-- TV: OK on the guide plays; one focus stop less between guide and player -->
          <button class="play" onclick={() => playRow({ ch: shown.ch })}>
            {P.ch?.id === shown.ch.id ? tt('guide.watching') : tt('guide.watch')}
          </button>
        {/if}
        {#if !shown.prog.none && shown.prog.s > now}
          {#await lazy(import('./RemindBtn.svelte'), 'reminders') then M}<M.default ch={shown.ch} prog={shown.prog} />{/await}
        {/if}
      {:else}
        <p class="meta">{tt('guide.select')}</p>
      {/if}
    </details>
  </div>
  {#if !TV}<!-- TV: no layout buttons, multiview follows the tiles added (hold OK > Add to multiview) -->
  <div class="barrow">
    {#if !TV}<Splitter def={guideDef} onchange={snap} />{/if}
    {#if LAYOUTS.length > 1}
      <div class="layouts" role="group" aria-label={tt('guide.layoutAria')}>
        {#each LAYOUTS as n (n)}
          <button class="mode" class:on={P.layout === n} aria-pressed={P.layout === n} aria-label={tt('guide.tilesAria', { n })} title={tt('guide.tilesAria', { n })} onclick={() => setLayout(n)}>{n}</button>
        {/each}
      </div>
    {/if}
    {#if !TV && !four}<!-- 4-up is never wide (see `four`) -->
      <button class="mode" onclick={() => setWide(!wide)} aria-pressed={wide} title={tt('guide.widthTitle')}>{wide ? tt('guide.normal') : tt('guide.wide')}</button>
    {/if}
  </div>
  {/if}

  {#if distinct >= 3}
    <p class="hint">{tt('guide.connHint')}</p>
  {/if}
  {#if hideMsg}<p class="hint" role="status">{hideMsg}</p>{/if}
  {#if nameFor}
    {#await lazy(import('./CollName.svelte'), 'chancoll') then M}<M.default onsave={newColl} oncancel={() => (nameFor = null)} />{/await}
  {/if}
  {#if RC.list.some((c) => c.id !== P.ch?.id)}
    {#await import('./RecentRow.svelte') then M}<M.default />{/await}
  {/if}
  <div class="filters">
  <input
    class="search"
    type="search"
    placeholder={tt('guide.search')}
    aria-label={tt('guide.searchAria')}
    bind:value={query}
    bind:this={searchEl}
    onkeydown={searchKey}
  />
  {#if SP.n > 0}<!-- dev140: Live now (only while the status carries 'sp' and a game is on / starting) -->
    <button class="chip livenow" bind:this={lnBtn} onclick={() => (lnOpen = true)} title={tt('guide.liveNowTitle')}
      ><i aria-hidden="true"></i>{tt('guide.liveNow')} <b>{SP.n}</b></button
    >
  {/if}
  {#each chipRows.ta as g (g.id)}<!-- dev4: Teamarr groups beside search + Live now -->
    <button class="chip" class:on={gsel === g.id} onclick={() => (group = g.id)}>{g.name}</button>
  {/each}
  <!-- dev110: sort Number (default / custom order) <-> Last watched (this browser's seen times) -->
  <button
    class="mode sortb"
    class:on={CO.sort === 'last'}
    aria-pressed={CO.sort === 'last'}
    title={tt('guide.sortHint')}
    onclick={() => setChSort(CO.sort === 'last' ? 'num' : 'last')}>{tt(CO.sort === 'last' ? 'guide.sortLast' : 'guide.sortNum')}</button
  >
  <button
    class="mode now-btn"
    class:on={follow && view == null}
    aria-pressed={follow && view == null}
    title={tt('guide.nowTitle')}
    onclick={jumpNow}>{tt('guide.now')}</button
  >
  </div>
  <!-- groups: own row under search + Live now (web + TV) -->
  <div class="chips" data-nav-row bind:this={chipsEl}>
    <button class="chip" class:on={gsel === null} onclick={() => (group = null)}>{tt('guide.all')}</button>
    <button class="chip" class:on={gsel === FAV} onclick={() => (group = FAV)}>{tt('guide.favs')}</button>
    {#each D.colls as c (c.id)}
      {@const k = `c:${c.id}`}
      <button class="chip coll" class:on={gsel === k} onclick={() => (group = k)} title={tt('guide.coll.pill')}
        ><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 6h14M5 12h14M5 18h9" /></svg>{c.name}</button
      >
    {/each}
    {#each chipRows.main as g (g.id)}
      <button class="chip" class:on={gsel === g.id} onclick={() => (group = g.id)}>{g.name}</button>
    {/each}
  </div>
  <!-- 1.3.3.1-dev2: TV day pills sit under the channel categories (own row; dev146 gave them a row of their own) -->
  {#if TV}{@render days()}{/if}
  {#if hits.length}
    <!-- dev93: programme title hits (this guide window); one row, D-pad Left / Right, Down = the grid -->
    <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
    <div class="hits" role="list" aria-label={tt('guide.hitsAria', { n: ph.total })} data-nav-row bind:this={hitsEl} onkeydown={hitsKey}>
      {#each hits as h (h.cid + ':' + h.p.s)}
        {@const c = chById.get(h.cid)}
        <button class="hit" role="listitem" onclick={() => pickHit(h)} title={h.p.title}>
          <b>{h.p.title}</b><span>{hitWhen(h.p)} · {c.number != null ? `${c.number} ` : ''}{c.name}</span>
        </button>
      {/each}
    </div>
  {/if}
  {#if !TV}{@render days()}{/if}
  {#if dayErr}<p class="meta" role="status">{dayErr}</p>{/if}

  <!-- TV multiview pick banner: right above the grid (Up from its top row = Play) -->
  {#if TV && MV.pick}
    {#await lazy(import('./MvPick.svelte'), 'mv') then M}<M.default />{/await}
  {/if}
  {#if P.off && win}
    <!-- Info strip: fixed height (no layout shift as focus moves), text only, bar by transform -->
    <div class="istrip">
      {#if info}
        <div class="il1">
          <b class="it">{info.prog.title}</b>
          <span class="im">{[info.prog.none ? '' : range(info.prog.s, info.prog.e), info.ch.number, info.ch.name].filter((x) => x != null && x !== '').join(' · ')}</span>
          {#if ist?.at === 'now'}
            <span class="ibar"><i style="transform:scaleX({ist.f})"></i></span><span class="im">{tt('guide.leftShort', { t: shortDur(ist.leftMin) })}</span>
          {:else if ist?.at === 'next'}
            <span class="im">{tt('guide.inShort', { t: shortDur(ist.inMin) })}</span>
          {/if}
          <span class="ihint">{hint}</span>
        </div>
        <p class="idesc">{firstLine(descOf(info, dgen))}</p>
      {:else}
        <div class="il1"><span class="im">{tt('guide.select')}</span><span class="ihint">{hint}</span></div>
      {/if}
    </div>
  {/if}
  {#if gerr || D.error}<p class="meta">{gerr || D.error}</p>{/if}
  {#if D.loaded && !rows.length}
    <p class="meta empty">{q ? tt('guide.empty.search', { q: query.trim() }) : gsel === FAV ? tt('guide.empty.favs') : isColl(gsel) ? tt('guide.empty.coll') : tt('guide.empty.group')}</p>
  {/if}

  <div class="gridwrap">
  {#if win}
    <ColSplitter value={CH_W} min={CH_MIN} max={chMax} label={tt('guide.resizeCol')} onchange={setChW} />
  {/if}
  <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
  <div
    class="grid"
    class:icon={CH_W < CH_ICON}
    bind:this={gridEl}
    onpointerleave={hideTip}
    onscroll={measure}
    onkeydown={onKey}
    onkeyup={keyUp}
    onblur={keyUp}
    data-hold={TV ? 'ok' : undefined}
    ontvok={() => okRow(rows[sel.r])}
    ontvhold={holdSel}
    ontvtop={toTop}
    oncontextmenu={ctxCell}
    tabindex="0"
    data-nav-first
    role="grid"
    aria-label={tt('guide.aria')}
    use:observe
  >
    {#if win}
      <div class="inner" style="--cw:{CH_W}px;width:calc(var(--cw) + {win.w}px);height:{HEAD_H + rows.length * ROW_H}px">
        <div class="head">
          <div class="corner"></div>
          {#each slots as t, i (t)}
            <div class="slot" style="left:calc(var(--cw) + {i * 30 * PX}px)">{time(t)}</div>
          {/each}
          {#if nowX > 0 && nowX < win.w}
            <div class="nowtag" style="left:calc(var(--cw) + {nowX}px)">{time(now)}</div>
          {/if}
        </div>
        {#each visible as row, k (row.ch.id)}
          {@const i = first + k}
          {@const sc = SP.map[row.ch.id]}
          <div class="row" style="top:{HEAD_H + i * ROW_H}px">
            <div class="chan" class:playing={P.ch?.id === row.ch.id}>
              <button
                class="chanbtn"
                ondblclick={() => maxToggle(row)}
                class:sel={sel.r === i && sel.p === -1}
                data-r={i}
                data-p="-1"
                tabindex="-1"
                onpointerenter={(e) => tipEnter(e, row.ch)}
                onpointerleave={hideTip}
                onpointerdown={hideTip}
                onclick={() => {
                  sel = { r: i, p: -1 };
                  pin = row.ch.id;
                  playRow(row);
                }}
              >
                <span class="logo"
                  >{#if row.ch.logo_id}<img src={`/api/logo/${row.ch.logo_id}`} alt="" loading="lazy" decoding="async" onerror={hide} />{/if}</span
                >
                <span class="num">{row.ch.number ?? ''}</span>
                <span class="name">{row.ch.name}</span>
              </button>
              <Star id={row.ch.id} />
            </div>
            {#each inX(row.progs, xa, xb) as p (p)}
              <button
                class="prog"
                class:none={p.none}
                class:clip={p.clip}
                class:stk={!TV || (p.x < sx && p.x + p.w > sx && i >= vr0 && i <= vr1)}
                class:air={p.s <= now && p.e > now}
                class:playing={!p.none && P.ch?.id === row.ch.id && p.s <= now && p.e > now}
                aria-current={!p.none && P.ch?.id === row.ch.id && p.s <= now && p.e > now ? 'true' : undefined}
                class:sel={sel.r === i && sel.p === p.j}
                data-r={i}
                data-p={p.j}
                class:rem={!p.none && hasRem(row.ch.id, p.s)}
                class:rec={DV.ok && !p.none && !!recMark(row.ch.id, p.s, p.e)}
                style="left:calc(var(--cw) + {p.x}px);width:{p.w}px"
                tabindex="-1"
                onclick={() => {
                  sel = { r: i, p: p.j };
                  pin = null;
                }}
                ondblclick={() => playRow(row)}
                ><b>{p.title}</b>{#if sc && p.s <= now && p.e > now}<small class="scw"><ScoreChip c={sc} /></small>{:else if !p.none}<small>{range(p.s, p.e)}</small>{/if}</button
              >
            {/each}
          </div>
        {/each}
        {#if nowX >= 0 && nowX <= win.w}<div class="now" style="left:calc(var(--cw) + {nowX}px)"></div>{/if}
      </div>
    {:else if !gerr}
      <p class="meta pad">{tt('guide.loading')}</p>
    {/if}
  </div>
  </div>
  {#if lnOpen}
    {#await lazy(import('./LiveNow.svelte'), 'sports') then M}<M.default onplay={lnPlay} onclose={() => ((lnOpen = false), lnBtn?.focus({ preventScroll: true }))} />{/await}
  {/if}
  {#if tip}
    <div class="tip" role="tooltip" bind:this={tipEl}>
      <b>{tip.ch.name}</b>
      {#if tip.ch.number != null || tipGroup}
        <small>{#if tip.ch.number != null}{tt('guide.ch', { n: tip.ch.number })}{/if}{#if tip.ch.number != null && tipGroup}{' · '}{/if}{tipGroup ?? ''}</small>
      {/if}
    </div>
  {/if}
</div>


<style>
  /* dev110 web number entry pad (numentry.js numPad, on <body>): fixed top right, no focus, no layout shift */
  :global(.webnumpad:not([hidden])) {
    position: fixed;
    top: 72px;
    right: 24px;
    z-index: 2147483001;
    display: flex;
    flex-direction: column;
    align-items: flex-end;
    gap: 2px;
    min-width: 96px;
    padding: 8px 14px;
    border-radius: 10px;
    color: #fff;
    background: rgba(0, 0, 0, 0.82);
    pointer-events: none;
  }
  :global(.webnumpad b) {
    font-size: 2rem;
    line-height: 1;
    font-variant-numeric: tabular-nums;
  }
  :global(.webnumpad span) {
    max-width: 40vw;
    font-size: 0.9rem;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    color: #ddd;
  }
  :global(.webnumpad.none span) {
    color: #f99;
  }
  .guide {
    display: flex;
    flex-direction: column;
    gap: 12px;
    height: 100%;
    min-height: 0;
  }
  /* Player exited: preview, resize bar and hint go, the grid fills the tab */
  .guide.off > .preview,
  .guide.off > .barrow,
  .guide.off > .hint {
    display: none;
  }
  .barrow {
    flex: none;
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .barrow :global(.split) {
    flex: 1;
  }
  .mode {
    flex: none;
    padding: 2px 10px;
    font: inherit;
    font-size: 0.75rem;
    color: var(--muted);
    background: none;
    border: 1px solid var(--border);
    border-radius: 999px;
    cursor: pointer;
  }
  .layouts {
    display: flex;
    gap: 4px;
  }
  .mode.on,
  .mode.on:hover {
    color: var(--on-accent);
    background: var(--accent);
    border-color: var(--accent);
  }
  .hint {
    flex: none;
    margin: -4px 0 0;
    font-size: 0.8rem;
    color: var(--muted);
  }
  .mode:hover {
    color: var(--text);
    background: var(--hover);
  }
  .preview.wide {
    flex-direction: column;
  }
  .preview.wide .dock,
  .preview.wide .ph {
    width: 100%;
  }
  .preview.wide .info {
    height: auto;
    max-height: 18vh;
  }
  .preview {
    flex: none;
    display: flex;
    gap: 12px;
    min-width: 0;
  }
  .dock {
    flex: none;
    width: min(60%, var(--dock-w));
  }
  .dock:empty {
    display: none;
  }
  .ph {
    flex: none;
    width: min(60%, var(--dock-w));
    height: var(--dock-h);
    box-sizing: border-box;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 8px;
    color: var(--muted);
    border: 1px dashed var(--border);
    border-radius: var(--radius);
  }
  .info {
    flex: 1;
    min-width: 0;
    height: var(--dock-h);
    box-sizing: border-box;
    overflow-y: auto;
    padding: 12px 16px;
    background: var(--surface);
    border-radius: var(--radius);
  }
  summary {
    font-weight: 600;
    font-size: 1.1rem;
    cursor: pointer;
  }
  .meta {
    color: var(--muted);
    margin: 6px 0;
  }
  .pad {
    padding: 12px;
  }
  .desc {
    margin: 8px 0;
    line-height: 1.45;
  }
  .small {
    font-size: 0.8rem;
  }
  .prow {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  /* Info strip above the grid (player off): two fixed lines, nothing in it changes its height */
  .istrip {
    flex: none;
    box-sizing: border-box;
    height: 3.4em;
    padding: 6px 12px;
    overflow: hidden;
    background: var(--surface);
    border-radius: var(--radius);
    contain: layout paint;
  }
  .il1 {
    display: flex;
    align-items: center;
    gap: 10px;
    min-width: 0;
    white-space: nowrap;
    line-height: 1.4;
  }
  .it {
    flex: 0 1 auto;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .im,
  .ihint {
    flex: none;
    font-size: 0.85rem;
    color: var(--muted);
  }
  .ihint {
    margin-left: auto;
    padding-left: 12px;
    font-size: 0.8rem;
  }
  .ibar {
    flex: none;
    display: block;
    width: 72px;
    height: 4px;
    overflow: hidden;
    background: var(--border);
    border-radius: 2px;
  }
  .ibar i {
    display: block;
    height: 100%;
    background: var(--accent);
    transform-origin: 0 0;
  }
  .idesc {
    margin: 2px 0 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-size: 0.85rem;
    line-height: 1.4;
    color: var(--muted);
  }
  .play {
    margin-top: 4px;
    padding: 7px 18px;
    font: inherit;
    font-weight: 600;
    color: var(--on-accent);
    background: var(--accent);
    border: 0;
    border-radius: 999px;
    cursor: pointer;
  }
  .filters {
    flex: none;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
    min-width: 0;
  }
  .hits {
    display: flex;
    gap: 6px;
    overflow-x: auto;
    padding: 2px 0 6px;
    scrollbar-width: thin;
  }
  .hit {
    flex: none;
    display: grid;
    max-width: 260px;
    padding: 5px 10px;
    border: 1px solid var(--border);
    border-radius: 8px;
    background: var(--block);
    color: inherit;
    font: inherit;
    text-align: left;
    cursor: pointer;
  }
  .hit b,
  .hit span {
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
  }
  .hit span {
    font-size: 0.85em;
    color: var(--muted);
  }
  .hit:hover,
  .hit:focus-visible {
    border-color: var(--accent);
  }
  .search {
    flex: none;
    width: 220px;
    box-sizing: border-box;
    padding: 6px 12px;
    font: inherit;
    color: var(--text);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 999px;
  }
  .chips {
    flex: none;
    min-width: 0;
    display: flex;
    gap: 6px;
    overflow-x: auto;
    padding-bottom: 2px;
  }
  .chip {
    flex: none;
    padding: 5px 12px;
    font: inherit;
    font-size: 0.85rem;
    color: var(--text);
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 999px;
    cursor: pointer;
  }
  .chip:hover {
    background: var(--hover);
  }
  /* dev140: Live now pill (red dot = live) */
  .chip.livenow {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    flex: none;
  }
  .chip.livenow i {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: #e53935;
  }
  .prog small.scw {
    line-height: 1;
  }
  .chip.coll {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    border-style: dashed;
  }
  .chip.coll svg {
    width: 14px;
    height: 14px;
    fill: none;
    stroke: currentColor;
    stroke-width: 2.4;
    stroke-linecap: round;
  }
  .chip.on {
    background: var(--accent);
    border-color: var(--accent);
    color: var(--on-accent);
  }
  .gridwrap {
    position: relative;
    flex: 1;
    min-height: 200px;
    display: flex;
    flex-direction: column;
  }
  .now-btn {
    padding: 4px 12px;
  }
  .days {
    flex: none;
    display: flex;
    gap: 6px;
    min-width: 0;
    overflow-x: auto;
    padding-bottom: 2px;
  }
  .filters .sortb {
    margin-left: auto;
  }
  .filters .days {
    flex: 0 1 auto;
  }
  .chip.day.dim:not(.on) {
    opacity: 0.55;
  }
  .chip.day.busy {
    border-style: dashed;
  }
  .grid.icon .chanbtn {
    padding-inline: 0;
    flex-direction: column;
    justify-content: center;
    gap: 1px;
  }
  .grid.icon .logo {
    display: grid;
    width: 100%;
    height: 26px;
  }
  .grid.icon .logo img {
    max-width: 44px;
    max-height: 24px;
  }
  .grid.icon .logo:empty {
    display: none !important;
  }
  .grid.icon .name,
  .grid.icon .chan :global(button:not(.chanbtn)) {
    display: none;
  }
  .grid.icon .num {
    display: block;
    font-size: 0.72rem;
    line-height: 1;
  }
  .tip {
    position: fixed;
    top: 0;
    left: 0;
    z-index: 50;
    visibility: hidden;
    max-width: min(320px, calc(100vw - 16px));
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding: 6px 10px;
    font-size: 0.85rem;
    line-height: 1.3;
    color: var(--text);
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 6px;
    box-shadow: 0 4px 16px rgb(0 0 0 / 0.35);
    pointer-events: none;
    overflow-wrap: anywhere;
  }
  .tip small {
    color: var(--muted);
    font-size: 0.75rem;
  }
  .grid {
    flex: 1;
    min-height: 0;
    overflow: auto;
    background: var(--surface);
    border-radius: var(--radius);
    overscroll-behavior: contain;
    contain: strict; /* size comes from the flex layout: inner changes stay inside */
  }
  .inner {
    position: relative;
  }
  .head {
    position: sticky;
    top: 0;
    z-index: 3;
    height: 32px;
    background: var(--panel);
    border-bottom: 1px solid var(--border);
  }
  .corner {
    position: sticky;
    left: 0;
    width: var(--cw);
    height: 100%;
    background: var(--panel);
    z-index: 1;
  }
  .nowtag {
    position: absolute;
    top: 6px;
    transform: translateX(-50%);
    padding: 1px 6px;
    font-size: 0.7rem;
    font-weight: 600;
    line-height: 18px;
    white-space: nowrap;
    color: var(--on-accent);
    background: var(--accent);
    border-radius: 999px;
    z-index: 1;
    font-variant-numeric: tabular-nums;
  }
  .slot {
    position: absolute;
    top: 0;
    line-height: 32px;
    padding-left: 6px;
    font-size: 0.8rem;
    white-space: nowrap;
    font-variant-numeric: tabular-nums;
    color: var(--muted);
    border-left: 1px solid var(--border);
  }
  .row {
    position: absolute;
    left: 0;
    width: 100%;
    height: 52px;    box-shadow: inset 0 -1px 0 var(--divider);
  }
  .chan {
    position: sticky;
    left: 0;
    z-index: 2;
    width: var(--cw);
    box-sizing: border-box;
    height: 100%;
    display: flex;
    align-items: center;
    gap: 8px;
    gap: 2px;
    padding: 0 2px 0 4px;
    background: var(--panel);
    border-right: 1px solid var(--border);
    border-bottom: 1px solid var(--divider);
  }
  .chanbtn {
    flex: 1;
    min-width: 0;
    height: 46px;
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 0 6px;
    font: inherit;
    color: inherit;
    text-align: left;
    background: var(--block);
    border: 1px solid transparent;
    border-radius: 6px;
    cursor: pointer;
  }
  .chanbtn:hover {
    background: var(--block-hover);
  }
  .chan.playing .chanbtn {
    background: var(--accent-soft);
    border-color: var(--accent);
  }
  .chanbtn.sel {
    outline: 2px solid var(--accent);
    outline-offset: -2px;
  }
  .logo {
    flex: none;
    width: 34px;
    height: 24px;
    display: grid;
    place-items: center;
  }
  .logo img {
    max-width: 100%;
    max-height: 100%;
    object-fit: contain;
  }
  .num {
    flex: none;
    color: var(--accent);
    font-size: 0.85rem;
    font-variant-numeric: tabular-nums;
  }
  .name {
    flex: 1;
    min-width: 0;
    font-size: 0.9rem;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .prog {
    position: absolute;
    top: 3px;
    height: 46px;
    box-sizing: border-box;
    display: flex;
    flex-direction: column;
    justify-content: center;
    padding: 0 8px;
    overflow: hidden;
    overflow: clip; /* not a scroll box (hidden is one): the sticky title below pins to the grid */
    font: inherit;
    text-align: left;
    color: var(--text);
    background: var(--block);
    border: 1px solid transparent;
    border-radius: 6px;
    cursor: pointer;
    contain: strict;
    font-variant-numeric: tabular-nums;
  }
  .prog.rec::before {
    /* dev97: scheduled / recording (DVR) */
    content: '';
    position: absolute;
    top: 5px;
    right: 15px;
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: #e53935;
  }
  .prog.rec:not(.rem)::before {
    right: 5px;
  }
  /* dev101 TV (10 ft): a bigger dot */
  :global(html.tv) .prog.rec::before {
    width: 10px;
    height: 10px;
    right: 18px;
  }
  :global(html.tv) .prog.rec:not(.rem)::before {
    right: 6px;
  }
  .prog.rem::after {
    /* reminder set (Settings > Reminders) */
    content: '';
    position: absolute;
    top: 5px;
    right: 5px;
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--accent);
  }
  .prog b,
  .prog small {
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    align-self: flex-start;
    max-width: 100%;
    box-sizing: border-box;
  }
  /* A show that began left of the view keeps its title + time readable: pinned just right of the sticky
     channel column until the cell ends (compositor only, no scroll handler). TV: only cells that begin
     left of the view (class stk, see sx), web: all */
  .prog.stk b,
  .prog.stk small {
    position: sticky;
    left: calc(var(--cw) + 8px);
  }
  .prog b {
    font-weight: 500;
    font-size: 0.88rem;
  }
  .prog small {
    color: var(--muted);
    font-size: 0.75rem;
  }
  .prog:hover {
    background: var(--block-hover);
    border-color: var(--accent-soft);
  }
  .prog.air {
    background: color-mix(in srgb, var(--accent) 14%, var(--block));
  }
  .prog.playing {
    background: color-mix(in srgb, var(--accent) 32%, var(--block));
    border: 2px solid var(--accent);
    padding: 0 7px;
  }
  .prog.playing b {
    font-weight: 700;
  }
  .prog.none {
    color: var(--muted);
    font-style: italic;
  }
  .prog.clip {
    border-left: 3px solid var(--muted);
    border-top-left-radius: 0;
    border-bottom-left-radius: 0;
  }
  .prog.sel {
    outline: 2px solid var(--accent);
    outline-offset: -2px;
  }
  .now {
    position: absolute;
    top: 0;
    bottom: 0;
    width: 2px;
    background: var(--accent);
    z-index: 1;
    pointer-events: none;
  }
  @media (max-width: 700px) {
    .filters {
      flex-direction: column;
      align-items: stretch;
    }
    .search {
      width: 100%;
    }
    .guide {
      height: auto;
    }
    .preview {
      flex-direction: column;
    }
    .dock,
    .ph {
      width: 100%;
    }
    .ph {
      height: auto;
      padding: 12px;
    }
    .info {
      height: auto;
      max-height: none;
    }
    .gridwrap {
      flex: none;
      height: 60vh;
    }
    .grid {
      flex: 1;
    }
    .logo {
      display: none;
    }
    .grid.icon .logo {
      display: grid;
    }
  }
</style>
