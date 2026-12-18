<script>
  import { UI } from './settings.svelte.js';
  import { untrack } from 'svelte';
  import { innerWidth, innerHeight } from 'svelte/reactivity/window';
  import { TV, zoom, dpadZaps, NOPOSTER } from './tv.js';
  import {
    P, T, host, attach, save, tryPlay, togglePlay, retry, setMuted, setVolume, close,
    setActive, closeTile, suspendOthers, resumeOthers, unmuteAuto, activeVideo, activeHls, exit, toggleSpotlight, zap, mvHook, MV,
    natSync, activeNp, LNOW,
  } from './player.svelte.js';
  import { fullBack, nowOf, boxOk, nowNeed, nowList } from './livefull.js';
  import { mediaAction } from './vodkeys.js';
  import { okAct } from './chanlist.js';
  import { holdFocus } from './backfocus.js';
  import { trailerKey, TRK } from './trgate.js';
  import { shownSpot } from './spotlight.js';
  import { cycleAspect, aspectOsd } from './aspect.js';
  import SeekBar from './SeekBar.svelte';
  import { pipOk, PIP, togglePip } from './pip.svelte.js';
  import { CAST, castWatch, castPick } from './cast.svelte.js'; // dev113 Cast / AirPlay (web only)
  import { AO } from './audioonly.svelte.js';
  import { lt } from './c3.svelte.js';
  import { t as tt, lazy } from './i18n.svelte.js';
  import Loader from './Loader.svelte';
  import { openActs } from './watch.svelte.js';
  import { reportItem } from './reportopen.svelte.js';
  import { isFav, toggleFav } from './data.svelte.js';
  import { DV, recNow, askWatch, record, extendRec, stopRec, cancelRec } from './dvr.svelte.js';

  let box; // moved between Live dock and floating layer; never remounted
  let layer;
  let videos = [];

  const docked = $derived(!!P.dockEl && !P.floating);
  const show = $derived(!P.off && (docked || !!P.ch));

  // Floating geometry (x, y, w); height follows 16:9 + header
  const HEAD = 36;
  const MIN_W = 240;
  let geo = $state(loadGeo());
  // Settings tab: reset floating position -> back to the default corner
  $effect(() => {
    if (UI.floatReset) geo = null;
  });

  function loadGeo() {
    try {
      const g = JSON.parse(localStorage.getItem('zapp.float'));
      if (g && typeof g.x === 'number') return g;
    } catch {}
    return null;
  }
  // Reactive window size: geometry (and the default corner) follows resizes
  function clamp(g) {
    const vw = (innerWidth.current ?? window.innerWidth) / zoom(); // TV scale: style px
    const vh = (innerHeight.current ?? window.innerHeight) / zoom();
    const w = Math.min(Math.max(MIN_W, g.w), vw - 16);
    const h = (w * 9) / 16 + HEAD;
    return {
      w,
      x: Math.min(Math.max(8, g.x), vw - w - 8),
      y: Math.min(Math.max(8, g.y), vh - h - 8),
    };
  }
  const pos = $derived.by(() => {
    if (geo) return clamp(geo);
    const w = 360;
    const vw = (innerWidth.current ?? window.innerWidth) / zoom(); // TV scale: style px
    const vh = (innerHeight.current ?? window.innerHeight) / zoom();
    return clamp({ w, x: vw - w - 16, y: vh - (w * 9) / 16 - HEAD - 16 });
  });

  $effect(() => {
    host.box = box;
    host.layer = layer;
    videos.forEach((v, i) => attach(i, v));
  });

  // Other tiles run only while docked on the Live page (TV: leaving Live keeps them playing, side spot grid)
  $effect(() => {
    const d = docked;
    untrack(() => (d ? resumeOthers() : !TV && suspendOthers()));
  });
  // TV: a saved tile set (restored after a restart) starts with the player
  let offWas = true;
  $effect(() => {
    const off = P.off || !P.ch;
    if (TV && offWas && !off) untrack(resumeOthers);
    offWas = off;
  });

  // ---- TV mode (no pop-out, no Fullscreen API, no Android custom view, so our keys keep working).
  // The player sits in the Live dock (top right) or, on other pages, in a fixed side spot (top right, tv.css);
  // it stops on the Dashboard (App.svelte). Stage = the active tile (focusable). OK on the stage brings up the
  // control bar (TvBar.svelte: live rewind, play, channel, mute, tracks, full screen). Full screen = the
  // player box covers the screen by CSS. Stage in full screen: Up/Down channel, OK / Left / Right bar, Back
  // leaves. Bar: D-pad moves (tvnav.js, bar is a data-nav-trap), OK presses, Back hides it. It hides itself
  // after BAR_MS. Back out of full screen / the bar goes to where focus came from (eg the guide grid).
  const BAR_MS = 5000;
  let stages = [];
  let bar = $state(false);
  let barT = 0;
  let barEl = $state();
  let ret = null; // focus before the player took it (guide grid, page item)
  let tilesEl = $state();
  // TV multiview (2+ tiles with a channel): the full-screen grid is one focus stop (the tiles box), MvTv.svelte
  const mvOn = $derived(TV && !P.off && T.filter((t) => t.ch).length > 1);
  const stage = () => (P.full && mvOn && tilesEl ? tilesEl : stages[P.active]);
  const mine = (el) => !!el && (box?.contains(el) ?? false);
  const focus = (el) => el?.focus({ preventScroll: true });
  // Remember where focus was outside the player before it moves in (none: it came from the docked / side
  // stage; in full screen the spot from before full screen stays)
  const keep = () => {
    const a = document.activeElement;
    if (a && a !== document.body && !mine(a)) ret = a;
    else if (!P.full) ret = null;
  };
  const backSpot = () => (ret?.isConnected && !mine(ret) ? ret : stage());
  // dev127 (TV): after native full screen the WebView can drop the focus to <body> a frame later (backfocus.js)
  let unhold = null;
  const backTo = () => {
    if (!TV) return focus(backSpot());
    unhold?.();
    const lost = (a) => !a || a === document.body || a === document.documentElement;
    unhold = holdFocus({ spot: backSpot, alt: stage, full: () => P.full, active: () => document.activeElement, focus, raf: requestAnimationFrame, lost });
  };
  function barFor(ms = BAR_MS) {
    bar = true;
    clearTimeout(barT);
    barT = setTimeout(() => (barEl?.querySelector('[role="menu"], .tbox') ? barFor() : hideBar()), ms); // open track menu: stay
  }
  // Bar gone (Back or timeout): focus back where it came from (stage in full screen)
  function hideBar() {
    clearTimeout(barT);
    if (!bar) return;
    bar = false;
    if (!barEl?.contains(document.activeElement)) return;
    if (P.full) focus(stage());
    else backTo();
  }
  // Focus moving back onto the bar (a track menu closed, its button gets focus again): a fresh BAR_MS, so the
  // bar does not vanish right after (its timer may have run out while the menu was open). One listener per bar.
  $effect(() => {
    const el = barEl;
    if (!TV || !el) return;
    const on = () => bar && barFor();
    el.addEventListener('focusin', on);
    return () => el.removeEventListener('focusin', on);
  });
  function showBar() {
    // dev144: the TV dock (Live page) and the mini card have no controls: OK / click = full screen (was: mini only,
    // the Live page dock is not `mini`, so OK there still brought the bar)
    if (TV && !P.full) return toFull(true);
    keep();
    barFor();
    queueMicrotask(() => focus(barEl?.querySelector('.tvbtns button')));
  }
  function toFull(on) {
    if (on && !barEl?.contains(document.activeElement)) keep();
    P.full = on;
  }
  // dev142: Back out of full screen. A full screen the #/live/<ch>/full route opened (TV Home card, launcher)
  // goes back to where it came from: Home = one history step only (Home stops live: no guide paint, no web player
  // start in between, the picture stays until Home is up); another page = leave + step (the side spot plays on).
  let homeT = 0;
  function leaveFull() {
    const how = fullBack(P.fullFrom);
    P.fullFrom = null;
    if (how === 'home') {
      const h = location.hash;
      history.back();
      clearTimeout(homeT); // no history step came (nothing under it): leave onto the guide
      homeT = setTimeout(() => P.full && location.hash === h && toFull(false), 400);
      return;
    }
    toFull(false);
    if (how === 'back') history.back();
  }
  // Guide: OK on the playing channel = control bar
  let ctl0 = P.ctl;
  $effect(() => {
    const n = P.ctl;
    if (!TV || n === ctl0) return;
    ctl0 = n;
    untrack(() => P.ch && !P.off && showBar());
  });
  // Enter / leave full screen: focus stays on the bar if it was there (its full screen button), else the
  // stage (enter, info shows briefly) or back where it came from (leave)
  let wasFull = false;
  $effect(() => {
    const on = P.full;
    if (!TV || on === wasFull) return;
    wasFull = on;
    untrack(() => {
      const onBar = !!barEl?.contains(document.activeElement);
      if (onBar) return barFor();
      if (on) {
        keep(); // set from the guide (OK on the playing channel): Back returns there
        if (!mvOn) barFor(3000); // multiview: its own channel names
      } else {
        clearTimeout(homeT);
        P.fullFrom = null;
        hideBar();
        if (P.off) return; // stopped (Back to Home): the page restore (tvnav.js) owns the focus, no player spot
      }
      queueMicrotask(() => (on ? focus(stage()) : backTo()));
    });
  });
  // dev125: full screen in / out, a 2nd tile: the sound tile's engine follows (native live, livegate.js)
  // dev143: dock <-> mini card too (npVer 9: the native picture moves into the new box, no restart)
  $effect(() => {
    if (TV) void (P.full, mvOn, docked, mini), untrack(natSync);
  });
  // Full screen ends with the player (exited, nothing playing)
  $effect(() => {
    if (P.full && (!P.ch || P.off)) untrack(() => toFull(false));
  });
  // dev109: TV channel list over the full-screen video (ChanList.svelte). Short OK on the full-screen stage
  // (single channel, focus not on the bar) opens it; Left / Right (and Up / Down without D-pad zap) still bring
  // the bar. It closes on OK (tune), Back, 8 s idle, and when full screen / the channel / multiview ends.
  let list = $state(false);
  function openList() {
    clearTimeout(barT);
    bar = false; // the banner / bar goes; the list takes the focus
    list = true;
  }
  function closeList() {
    list = false;
    const a = document.activeElement;
    if (!a || a === document.body || !a.isConnected || a.closest?.('.cl')) queueMicrotask(() => P.full && focus(stage())); // left full screen: the full-screen effect puts it back
  }
  $effect(() => {
    if (list && (!P.full || !P.ch || P.off || mvOn)) untrack(() => (list = false));
  });
  function zapBy(d) {
    if (!zap.step?.(d, mvOn ? (ch) => T.some((t, k) => k !== P.active && t.ch?.id === ch.id) : null)) return false;
    if (P.full && !mvOn) barFor(3000); // channel banner (multiview: its own names)
    return true;
  }

  // Full screen (web, dev90): the stage (video + the Zapp seek bar, SeekBar.svelte); no native controls anywhere. (was: bare video)
  // One listener for the player.
  let fsEl = $state(null);
  $effect(() => {
    if (TV) return;
    const on = () => (fsEl = document.fullscreenElement ?? null);
    document.addEventListener('fullscreenchange', on);
    return () => document.removeEventListener('fullscreenchange', on);
  });
  // Docked tile without native controls: a mouse click plays / pauses, a double click is full screen
  // (touch: a tap only brings up the bar). Native full screen: the browser's own handling.
  function vidClick(e, i) {
    // dev143: web mini player (floating): a click / tap on the picture = full screen
    if (!TV && !docked && i === P.active && T[i].ch) return fullscreen();
    if (TV || !docked || multi || i !== P.active || !T[i].ch || e.pointerType !== 'mouse') return;
    togglePlay();
  }
  // dev110 audio only: the airing programme from the guide's parsed EPG (zap.now, Live page), else just the channel
  function aoLive(id) {
    const p = id != null ? zap.now?.(id) : null;
    return p ? { sub: p.title, pos: Date.now() - p.s, dur: p.e - p.s } : null;
  }
  function vidDbl(i) {
    if (TV || i !== P.active || !T[i].ch) return;
    fullscreen();
  }

  function fullscreen() {
    if (TV) return P.ch && toFull(!P.full);
    const v = activeVideo();
    if (!v) return;
    // dev90: the stage (video + Zapp seek bar + menus), not the bare video: the browser's own old controls are gone
    const st = stages[P.active];
    if (document.fullscreenElement) document.exitFullscreen?.();
    else if (st?.requestFullscreen) st.requestFullscreen().catch(() => v.requestFullscreen?.().catch(() => {}));
    else if (v.requestFullscreen) v.requestFullscreen().catch(() => {});
    else v.webkitEnterFullscreen?.(); // iOS Safari
  }

  // Player keys (not while typing; element handlers that used the key win):
  // 1-4 tile, s spotlight (multiview), space/k play-pause, m mute, f fullscreen, a picture shape, up/down volume, Esc close mini player
  $effect(() => {
    const on = (e) => {
      const t = e.target;
      if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey) return;
      if (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName)) return;
      if (TV && tvKey(e, t)) return e.preventDefault();
      if (docked && !P.off && /^[1-4]$/.test(e.key)) return setActive(+e.key - 1);
      if (multi && (e.key === 's' || e.key === 'S') && !e.shiftKey) {
        e.preventDefault();
        return toggleSpotlight();
      }
      // space and arrows keep their normal job (buttons, scrolling, native
      // video controls) unless focus is on the page itself or a player tile
      // (TV: never; Up/Down move focus, the remote has its own volume keys)
      const free = !TV && (t === document.body || t === document.documentElement || (!!box?.contains(t) && t.tagName !== 'BUTTON' && t.tagName !== 'VIDEO'));
      const k = e.key.length === 1 ? e.key.toLowerCase() : e.key;
      const pk = k === 'k' || (k === ' ' && free);
      // dev92: a hero trailer (title page) owns Space / k: pause / play it; a paused live tile stays paused
      if (pk && TRK.toggle && !document.fullscreenElement) return e.preventDefault(), e.repeat || trailerKey();
      if (!P.ch) return;
      if (pk) togglePlay();
      else if (k === 'm' && !TV) setMuted(!P.muted); // TV: no mute / volume (the TV's own)
      else if (k === 'f') fullscreen();
      else if (k === 'a' && !TV && T[P.active].ch) {
        const v = activeVideo(); // dev93: cycle the picture shape (kept per channel, as the toolbox)
        aspectOsd(v, `${tt('tools.aspect')}: ${tt(`tools.mode.${cycleAspect(`ch:${T[P.active].ch.id}`, v)}`)}`);
      } else if ((k === 'ArrowUp' || k === 'ArrowDown') && free) {
        setVolume(Math.round(Math.min(1, Math.max(0, (P.muted ? 0 : P.volume) + (k === 'ArrowUp' ? 0.05 : -0.05))) * 100) / 100);
      } else if (k === 'Escape' && !docked && !TV && !document.fullscreenElement) close();
      else return;
      e.preventDefault();
    };
    addEventListener('keydown', on);
    return () => removeEventListener('keydown', on);
  });

  // TV remote keys; true = used. CH+/- (and MediaTrackNext/Previous) zap whenever a live channel plays on the Live page.
  const CH = { ChannelUp: 1, ChannelDown: -1, MediaTrackNext: 1, MediaTrackPrevious: -1 };
  function tvKey(e, t) {
    const k = e.key;
    if (CH[k] && P.ch) return zapBy(CH[k]);
    if (!P.ch || P.off) return false;
    const onBar = !!barEl?.contains(t);
    const mk = mvOn ? mvHook.key?.(e, t, onBar) : undefined; // full-screen multiview grid (MvTv.svelte)
    if (mk !== undefined) return mk;
    // Remote media keys: Play / Pause toggles the playing channel (not while multiview pick mode owns it);
    // FF / Rew are used up so they do nothing on live (the bar's seek buttons do timeshift)
    const ma = MV.pick ? null : mediaAction(e);
    // dev92: a hero trailer (title page) owns Play / Pause while live is not full screen
    if ((ma === 'toggle' || ma === 'play' || ma === 'pause') && !P.full && TRK.toggle) return e.repeat || trailerKey(ma);
    if (ma === 'toggle' || (ma === 'play' && P.paused) || (ma === 'pause' && !P.paused)) {
      if (!e.repeat) togglePlay();
      if (P.full) barFor();
      return true;
    }
    if (ma) return true;
    if (!P.full && !onBar && t !== stage()) return false;
    if (k === 'Escape') {
      // the bar with focus on it: Back hides it; the banner only (entering full screen, a zap): Back leaves at once
      if (bar && (onBar || !P.full)) hideBar();
      else if (P.full) leaveFull();
      else if (docked && !P.floating) {
        // Live dock: Back = the guide grid (not the rail)
        const g = document.querySelector('.guide .grid');
        if (!g) return false;
        focus(g);
      } else return false; // side spot: tvnav.js Back
      return true;
    }
    if (onBar) {
      barFor(); // keys on the bar keep it up; tvnav.js moves, OK presses
      return false;
    }
    // full screen D-pad Up/Down: a zap only when this TV uses them as channel keys (tv.js dpadZaps), else the bar
    if (P.full && (k === 'ArrowUp' || k === 'ArrowDown')) return dpadZaps() ? zapBy(k === 'ArrowUp' ? 1 : -1) || true : (showBar(), true);
    if (k === 'Enter' && boxOk({ full: P.full, onBar }) === 'full') return (toFull(true), true); // dev144: dock / mini
    if (k === 'Enter' && okAct({ full: P.full, mv: mvOn, onBar }) === 'list') return (openList(), true);
    if (k === 'Enter' || (P.full && (k === 'ArrowLeft' || k === 'ArrowRight'))) return (showBar(), true);
    return false;
  }

  // TV: the docked / side tile is a [data-hold="ok"]: a short OK ('tvok' from tvnav.js, on the keyup) = full screen
  // (dev144: no control bar on the dock / mini card; multiview: the full-screen grid), a long press = its action menu
  function tileOk() {
    if (P.ch && !P.off && boxOk({ full: P.full }) === 'full') toFull(true);
  }
  function tileActs(e) {
    const ch = P.ch;
    if (!ch || P.off) return;
    openActs(e.currentTarget, [
      { label: tt('guide.actFull'), run: () => toFull(true) },
      { label: tt('guide.actMv'), run: () => import('./mvtv.js').then((m) => m.startPick()) },
      { label: tt(isFav(ch.id) ? 'guide.favOff' : 'guide.favOn'), run: () => toggleFav(ch.id) },
      ...recActs(ch),
      reportItem(ch, e.currentTarget), // dev139: lazy picker chunk
      { label: tt('guide.actStop'), run: exit },
    ]);
  }
  // dev97 DVR (main profile, DVR reachable): Record = now to the programme end; while recording: Extend +30, Stop
  function recActs(ch) {
    if (!DV.ok) return [];
    const m = recNow(ch.id);
    if (!m) return [{ label: tt('player.rec'), run: () => record({ ch: ch.id, title: ch.name }) }];
    if (!m.rec) return [{ label: tt('player.recCancel'), run: () => cancelRec(m.id) }];
    return [
      { label: tt('player.recExtend'), run: () => extendRec(m.id, 30) },
      { label: tt('player.recStop'), run: () => stopRec(m.id) },
    ];
  }
  // slot asks: read only while a player is open (dvr.svelte.js also needs a start within 5 min)
  $effect(() => {
    const on = show && DV.ok;
    untrack(() => askWatch(on));
  });
  const recOn = $derived(DV.ok && !!P.ch && !P.off && !!recNow(P.ch.id));
  async function stopThen(i, id) {
    if ((await stopRec(id)) === 'ok') setTimeout(() => retry(i), 1500); // the recording's client leaves first
  }

  // dev142 TV mini player (side spot on other pages): a floating card bottom right, caption strip under the video
  // (logo, channel, airing programme from the guide's snapshot LNOW, thin progress bar, live badge). The clock
  // ticks every 30 s only while the card shows (the bar is one transform).
  const mini = $derived(TV && show && !docked && !P.full && !!P.ch && !P.off);
  let clock = $state(Date.now());
  $effect(() => {
    if (!mini) return;
    clock = Date.now();
    const t = setInterval(() => (clock = Date.now()), 30000);
    return () => clearInterval(t);
  });
  const np = $derived(mini && LNOW.id === P.ch?.id ? nowOf(LNOW.list, clock) : null);
  // 1.2.0.1: no Live visit for this channel (Home / search / launcher start) or its list ran out: one small read
  // of its airing + next programmes (server memory only), at most once a minute per channel, on the 30 s tick
  let nowAsk = null;
  $effect(() => {
    if (!mini) return;
    const id = P.ch?.id;
    const t = clock;
    if (!untrack(() => nowNeed(LNOW, id, t, nowAsk))) return;
    nowAsk = { id, at: t };
    fetch(`/api/live/${id}/now`)
      .then((r) => (r.ok ? r.json() : null))
      .then((j) => {
        const l = j && nowList(j);
        if (l?.length && P.ch?.id === id) (LNOW.id = id), (LNOW.list = l);
      })
      .catch(() => {});
  });
  // dev143: no control bar on the mini card (a bar left up from the dock goes); a click / OK on it = full screen
  $effect(() => {
    if (TV && !P.full && bar) untrack(hideBar); // dev144: dock too
  });
  const miniFull = () => TV && (mini || docked) && P.ch && !P.off && boxOk({ full: P.full }) === 'full' && toFull(true);
  let logoBad = $state(null); // logo id that failed to load

  const multi = $derived(!TV && docked && P.layout > 1); // TV: mvOn, MvTv.svelte
  // Spotlight tile (-1 none): only classes change, the videos stay put
  const spot = $derived(shownSpot(P.spot, P.layout, multi, !!T[P.spot]?.ch));
  const muted = $derived(P.muted || T[P.active].autoMuted);

  $effect(() => {
    const target = docked ? P.dockEl : layer;
    if (target && box.parentNode !== target) target.appendChild(box);
  });

  // capture = the pressed element stays in the DOM (not for pop-out, whose
  // grab bar is removed when the player starts floating)
  function drag(e, mode, capture = true) {
    if (e.button !== 0) return;
    e.preventDefault();
    const el = e.currentTarget;
    const id = e.pointerId;
    if (capture) {
      try {
        el.setPointerCapture(id);
      } catch {}
    }
    const start = { ...pos, px: e.clientX, py: e.clientY };
    // At most one geometry update per frame
    let last = null;
    let raf = 0;
    const flush = () => {
      raf = 0;
      if (!last) return;
      const dx = (last.clientX - start.px) / zoom();
      const dy = (last.clientY - start.py) / zoom();
      last = null;
      geo = clamp(mode === 'move' ? { ...start, x: start.x + dx, y: start.y + dy } : { ...start, w: start.w + dx });
    };
    const move = (m) => {
      if (m.pointerId !== id) return;
      last = m;
      if (!raf) raf = requestAnimationFrame(flush);
    };
    const up = (m) => {
      if (m.pointerId !== id) return;
      removeEventListener('pointermove', move);
      removeEventListener('pointerup', up);
      removeEventListener('pointercancel', up);
      cancelAnimationFrame(raf);
      flush();
      save('zapp.float', geo);
    };
    addEventListener('pointermove', move);
    addEventListener('pointerup', up);
    addEventListener('pointercancel', up);
  }

  // Mini player by keyboard (header focused): arrows move, shift+arrows resize
  function headKey(e) {
    if (e.target !== e.currentTarget || e.ctrlKey || e.metaKey || e.altKey) return;
    const d = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
    if (!d) return;
    e.preventDefault();
    const step = 24;
    geo = clamp(e.shiftKey ? { ...pos, w: pos.w + (d[0] || -d[1]) * step } : { ...pos, x: pos.x + d[0] * step, y: pos.y + d[1] * step });
    save('zapp.float', geo);
  }

  // Return: dock on the current page if it has a dock, else go to Live
  function dock() {
    P.floating = false;
    if (!P.dockEl && P.ch) location.hash = `#/live/${P.ch.id}`;
  }

  // Drag the docked player out: becomes the floating player under the pointer
  function popDrag(e) {
    if (e.button !== 0) return;
    const w = clamp({ x: 0, y: 0, w: geo?.w ?? 360 }).w;
    geo = clamp({ w, x: e.clientX / zoom() - w / 2, y: e.clientY / zoom() - HEAD / 2 });
    P.floating = true;
    drag(e, 'move', false);
  }
</script>

<div class="layer" bind:this={layer}></div>

<div
  bind:this={box}
  class="player"
  class:docked
  class:floating={!docked}
  class:tvfs={TV && P.full}
  class:tvmini={mini}
  data-nav-trap={TV && P.full ? '' : undefined}
  hidden={!show}
  style={docked || TV ? '' : `left:${pos.x}px;top:${pos.y}px;width:${pos.w}px`}
>
  {#if !docked && !TV}
    <div
      class="head"
      onpointerdown={(e) => drag(e, 'move')}
      onkeydown={headKey}
      role="toolbar"
      tabindex="0"
      aria-label={tt('player.mini')}
    >
      <span class="title">{P.ch?.name ?? ''}</span>
      <button onpointerdown={(e) => e.stopPropagation()} onclick={togglePlay} aria-label={P.paused ? tt('player.play') : tt('player.pause')}>
        <svg viewBox="0 0 24 24"><path d={P.paused ? 'M7 5l12 7-12 7z' : 'M7 5h4v14H7zM13 5h4v14h-4z'} /></svg>
      </button>
      <button onpointerdown={(e) => e.stopPropagation()} onclick={() => setMuted(!P.muted)} aria-label={muted ? tt('player.unmute') : tt('player.mute')}>
        <svg viewBox="0 0 24 24"><path d={muted ? 'M4 9h4l5-4v14l-5-4H4zM17 9l5 6M22 9l-5 6' : 'M4 9h4l5-4v14l-5-4H4zM17 8a5 5 0 0 1 0 8'} /></svg>
      </button>
      <input
        class="vol"
        type="range"
        min="0"
        max="1"
        step="0.05"
        value={muted ? 0 : P.volume}
        oninput={(e) => setVolume(+e.currentTarget.value)}
        onpointerdown={(e) => e.stopPropagation()}
        aria-label={tt('player.volume')}
      />
      {#if CAST.ok}<button class:on={CAST.on} onpointerdown={(e) => e.stopPropagation()} onclick={() => castPick(activeVideo())} aria-label={lt('pip.cast')} title={lt('pip.cast')}><svg viewBox="0 0 24 24"><path d="M2 8V5h20v14h-7M2 12a8 8 0 0 1 8 8M2 16a4 4 0 0 1 4 4M2 20h.01" /></svg></button>{/if}
      {#if pipOk}<button onpointerdown={(e) => e.stopPropagation()} onclick={() => togglePip(activeVideo())} aria-label={lt(PIP.on ? 'pip.exit' : 'pip.enter')} title={lt(PIP.on ? 'pip.exit' : 'pip.enter')}><svg viewBox="0 0 24 24"><path d="M3 5h18v14H3zM12 12h7v5h-7z" /></svg></button>{/if}
      <button onpointerdown={(e) => e.stopPropagation()} onclick={dock} aria-label={tt('guide.dock')}>
        <svg viewBox="0 0 24 24"><path d="M4 5h16v14H4zM4 10h16" /></svg>
      </button>
      <button onpointerdown={(e) => e.stopPropagation()} onclick={close} aria-label={tt('common.close')} title={tt('player.closeEsc')}>
        <svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18" /></svg>
      </button>
      <button onpointerdown={(e) => e.stopPropagation()} onclick={exit} aria-label={tt('player.exitAria')} title={tt('player.exitTitle')}>
        <svg viewBox="0 0 24 24"><path d="M12 3v8M7.5 6.2a7 7 0 1 0 9 0" /></svg>
      </button>
    </div>
  {/if}
  <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
  <div
    class="tiles"
    bind:this={tilesEl}
    class:mvtv={mvOn}
    tabindex={mvOn && P.full ? 0 : undefined}
    data-hold={mvOn && P.full ? 'ok' : undefined}
    role={mvOn && P.full ? 'grid' : undefined}
    aria-label={mvOn && P.full ? tt('player.mvAria') : undefined}
    class:multi
    class:four={multi && P.layout === 4} class:spot={spot >= 0} class:spot2={spot >= 0 && P.layout === 2} class:spot4={spot >= 0 && P.layout === 4}>
    {#each [0, 1, 2, 3] as i (i)}
      {@const t = T[i]}
      {@const act = i === P.active}
      <!-- svelte-ignore a11y_no_static_element_interactions, a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
      <div
        class="screen"
        class:active={multi && act}
        class:sp={i === spot}
        hidden={TV ? !(mvOn ? t.ch : act) : !(docked ? i < P.layout : act)}
        onpointerdown={() => setActive(i)}
        onclick={() => act && miniFull()}
        onkeydown={(e) => {
          if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ') && !act) {
            e.preventDefault();
            setActive(i);
          }
        }}
        bind:this={stages[i]}
        data-hold={TV && act && t.ch && !P.full ? 'ok' : undefined}
        ontvok={tileOk}
        ontvhold={tileActs}
        tabindex={(multi || (TV && act && t.ch)) && !(TV && P.full) ? 0 : -1}
        role="group"
        aria-label={tt(act ? 'player.tileActive' : 'player.tileSelect', { n: i + 1, name: t.ch?.name ?? tt('player.empty') })}
      >
        <!-- svelte-ignore a11y_media_has_caption -->
        <video bind:this={videos[i]} poster={NOPOSTER} class:aohide={act && AO.on && t.ch} onclick={(e) => vidClick(e, i)} ondblclick={() => vidDbl(i)} use:castWatch controlslist={TV ? 'nodownload noplaybackrate noremoteplayback' : 'nodownload noplaybackrate'} disableremoteplayback={TV || undefined} autoplay playsinline></video>
        {#if act && AO.on && t.ch}
          <!-- dev110: audio only (Toolbox): logo + channel + airing programme, the sound plays on -->
          {#await import('./AudioOnly.svelte') then M}<M.default img={t.ch.logo_id ? `/api/logo/${t.ch.logo_id}` : null} title={t.ch.name} info={() => aoLive(t.ch?.id)} onclick={(e) => vidClick(e, i)} />{/await}
        {/if}
        {#if docked && !t.ch}
          <!-- Empty tile: what to do next (web: this tile becomes the target, then a guide channel) -->
          <div class="empty" class:target={multi && act}>
            <span><b>{tt('player.pick')}</b><small>{tt(TV ? 'player.pickHintTv' : multi && act ? 'player.pickHintNow' : 'player.pickHint')}</small></span>
          </div>
        {/if}
        {#if multi && t.ch}
          <div class="thead" onpointerdown={(e) => act && popDrag(e)}>
            <span class="title">{i + 1}. {t.ch.name}</span>
            <button
              onpointerdown={(e) => e.stopPropagation()}
              onclick={() => (act ? setMuted(!P.muted) : setActive(i))}
              aria-label={act ? (muted ? tt('player.unmute') : tt('player.mute')) : tt('player.soundFrom', { n: i + 1 })}
            >
              <svg viewBox="0 0 24 24"
                ><path d={act && !muted ? 'M4 9h4l5-4v14l-5-4H4zM17 8a5 5 0 0 1 0 8' : 'M4 9h4l5-4v14l-5-4H4zM17 9l5 6M22 9l-5 6'} /></svg
              >
            </button>
            <button
              onpointerdown={(e) => e.stopPropagation()}
              onclick={() => toggleSpotlight(i)}
              aria-pressed={i === spot}
              aria-label={i === spot ? tt('spotlight.off') : tt('spotlight.on', { n: i + 1 })}
              title={i === spot ? tt('spotlight.off') : tt('spotlight.on', { n: i + 1 })}
            >
              <svg viewBox="0 0 24 24"><path d={i === spot ? 'M3 5h18v14H3zM12 5v14M3 12h18' : 'M3 5h18v14H3zM15 5v14M15 9.7h6M15 14.3h6'} /></svg>
            </button>
            <button onpointerdown={(e) => e.stopPropagation()} onclick={() => closeTile(i)} aria-label={tt('player.closeTile')} title={tt('player.closeTile')}>
              <svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18" /></svg>
            </button>
            {#if act}
              <button onpointerdown={(e) => e.stopPropagation()} onclick={exit} aria-label={tt('player.exitAria')} title={tt('player.exitTitle')}>
                <svg viewBox="0 0 24 24"><path d="M12 3v8M7.5 6.2a7 7 0 1 0 9 0" /></svg>
              </button>
            {/if}
          </div>
        {:else if docked && act && t.ch && !TV}
          <div class="grab" onpointerdown={popDrag} title={tt('player.popOut')}><span></span></div>
          {#if CAST.ok}<button class="exit castb" class:on={CAST.on} onpointerdown={(e) => e.stopPropagation()} onclick={() => castPick(activeVideo())} aria-label={lt('pip.cast')} title={lt('pip.cast')}><svg viewBox="0 0 24 24"><path d="M2 8V5h20v14h-7M2 12a8 8 0 0 1 8 8M2 16a4 4 0 0 1 4 4M2 20h.01" /></svg></button>{/if}
          {#if pipOk}<button class="exit pipb" onpointerdown={(e) => e.stopPropagation()} onclick={() => togglePip(activeVideo())} aria-label={lt(PIP.on ? 'pip.exit' : 'pip.enter')} title={lt(PIP.on ? 'pip.exit' : 'pip.enter')}><svg viewBox="0 0 24 24"><path d="M3 5h18v14H3zM12 12h7v5h-7z" /></svg></button>{/if}
          <button class="exit" onpointerdown={(e) => e.stopPropagation()} onclick={exit} aria-label={tt('player.exitAria')} title={tt('player.exitTitle')}>
            <svg viewBox="0 0 24 24"><path d="M12 3v8M7.5 6.2a7 7 0 1 0 9 0" /></svg>
          </button>
        {/if}
        {#if act && t.ch && !t.error && !TV}
          <!-- audio/subtitle menu (lazy chunk) -->
          <span class="trk" class:fl={!docked}>{#await import('./LiveTracks.svelte') then M}<M.default />{/await}{#await import('./Toolbox.svelte') then M}<M.default live look="overlay" video={activeVideo} hls={activeHls} np={activeNp} akey={() => `ch:${T[P.active].ch?.id}`} />{/await}</span>
        {/if}
        {#if act && t.ch && !t.error && !TV}
          <!-- bottom edge, auto-hides; docked: the tile's control bar (no native controls outside native full
               screen, whose seeks still count as a rewind: player.svelte.js onSeek) -->
          <SeekBar dock={docked} onfull={fullscreen} />
        {/if}
        {#if act && recOn && !t.error}<span class="recdot" role="img" aria-label={tt('player.recOn')} title={tt('player.recOn')}></span>{/if}
        {#if t.error}
          <div class="err" role="alert">
            <p>{tt('player.failed')}</p>
            <small>{t.error}</small>
            {#if t.rec}
              <div class="recacts">
                <button class="retry" onclick={() => stopThen(i, t.rec.id)} onpointerdown={(e) => e.stopPropagation()}>{tt('player.recStop')}</button>
                <button class="retry" onclick={() => closeTile(i)} onpointerdown={(e) => e.stopPropagation()}>{tt('common.cancel')}</button>
              </div>
            {:else}
              <button class="retry" onclick={() => retry(i)}>{tt('player.retry')}</button>
            {/if}
          </div>
        {:else if t.wait}
          <div class="wait" role="status">{tt('player.reconnecting')}</div>
        {:else if t.slow}
          <div class="err slow" role="status">
            <p>{tt('player.slowStart')}</p>
            {#if t.src}<small class="src">{tt('player.slowSource', { n: t.src.n, m: t.src.m })}</small>{/if}
            <small>{tt('player.slowHint')}</small>
            <button class="retry" onclick={() => retry(i)} onpointerdown={(e) => e.stopPropagation()}>{tt('player.retry')}</button>
          </div>
        {:else if t.autoMuted && act}
          <button class="chip" onclick={() => unmuteAuto(i)} onpointerdown={(e) => e.stopPropagation()}>
            <svg viewBox="0 0 24 24"><path d="M4 9h4l5-4v14l-5-4H4zM17 9l5 6M22 9l-5 6" /></svg>
            {tt('player.tapUnmute')}
          </button>
        {:else if t.blocked}
          <button class="overlay" onclick={() => tryPlay(i)} aria-label={tt('player.play')}>
            <svg viewBox="0 0 24 24"><path d="M7 5l12 7-12 7z" /></svg>
          </button>
        {:else if t.load && t.ch && !(act && AO.on)}
          <!-- dev129: start screen until the first frame (both engines) -->
          <Loader img={t.ch.logo_id ? `/api/logo/${t.ch.logo_id}` : null} title={t.ch.name} />
        {/if}
      </div>
    {/each}
  </div>
  {#if mini}
    <!-- dev142: caption strip of the TV mini card (fixed height: the video never moves when a title comes or goes) -->
    <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
    <div class="mcap" aria-hidden="true" onclick={miniFull}>
      {#if P.ch.logo_id && logoBad !== P.ch.logo_id}<img class="mlogo" src={`/api/logo/${P.ch.logo_id}`} alt="" decoding="async" onerror={() => (logoBad = P.ch?.logo_id)} />{/if}
      <span class="mtxt"><b>{P.ch.name}</b>{#if np?.t}<small>{np.t}</small>{/if}</span>
      <span class="mlive">{tt('player.seek.live')}</span>
      <i class="mbar"><i style:transform={`scaleX(${np ? np.f : 0})`}></i></i>
    </div>
  {/if}
  {#if mvOn}
    {#await lazy(import('./MvTv.svelte'), 'mv') then M}<M.default host={tilesEl} {stages} full={P.full} onbar={showBar} onfull={toFull} refocus={() => P.full && focus(stages[P.active])} />{/await}
  {/if}
  {#if TV && P.ch && !P.off}
    {#await lazy(import('./TvBar.svelte'), 'mv') then M}<M.default on={bar} full={P.full} onzap={zapBy} onfull={() => toFull(!P.full)} onrecent={() => (focus(stage()), barFor(3000))} bind:el={barEl} />{/await}
  {/if}
  {#if TV && list && P.full}
    {#await lazy(import('./ChanList.svelte'), 'guide', 'recent') then M}<M.default onclose={closeList} />{/await}
  {/if}
  {#if !docked && !TV}
    <!-- svelte-ignore a11y_no_static_element_interactions -->
    <div class="grip" onpointerdown={(e) => drag(e, 'size')}></div>
  {/if}
</div>

<style>
  .player {
    background: #000;
    border-radius: var(--radius);
    overflow: hidden;
  }
  .player.floating {
    position: fixed;
    z-index: 50;
    background: var(--surface);
    border: 1px solid var(--border);
    box-shadow: 0 10px 30px rgba(0, 0, 0, 0.45);
  }
  .tiles {
    display: grid;
    gap: 3px;
    background: #000;
  }
  .tiles.multi {
    grid-template-columns: 1fr 1fr;
  }
  .multi video {
    max-height: var(--dock-h, 55vh);
  }
  .four video {
    max-height: calc(var(--dock-h, 55vh) / 2 - 2px);
  }
  .screen:fullscreen {
    background: #000;
  }
  .screen:fullscreen video {
    width: 100%;
    height: 100%;
    max-height: none;
    object-fit: contain;
  }
  .screen[hidden] {
    display: none;
  }
  /* Spotlight: one tile larger, the rest beside it (CSS only, no reload).
     4 tiles: 3fr + 1fr columns fit three 16:9 tiles exactly beside one. */
  .tiles.spot2 {
    grid-template-columns: minmax(0, 2fr) minmax(0, 1fr);
    align-items: center;
  }
  .tiles.spot4 {
    grid-template-columns: minmax(0, 3fr) minmax(0, 1fr);
    align-content: center;
  }
  .spot .screen {
    grid-column: 2;
  }
  .spot .screen.sp {
    grid-column: 1;
    grid-row: 1;
  }
  .spot4 .screen.sp {
    grid-row: 1 / span 3;
    align-items: center;
  }
  .spot4 video {
    max-height: calc(var(--dock-h, 55vh) / 3 - 2px);
  }
  .spot .sp video {
    max-height: var(--dock-h, 55vh);
  }
  .spot .screen:not(.sp) .thead {
    padding-left: 6px;
  }
  /* Active ring: rounded like the player box, whose overflow clips square corners
     away wherever a tile touches the player's rounded corners (any tile, any layout). */
  .screen.active::after {
    content: '';
    position: absolute;
    inset: 0;
    border: 2px solid var(--accent);
    border-radius: var(--radius);
    pointer-events: none;
    z-index: 2;
  }
  .empty {
    position: absolute;
    inset: 6px;
    display: grid;
    place-items: center;
    padding: 6px;
    text-align: center;
    color: #aaa;
    font-size: 0.9rem;
    overflow: hidden;
    border: 1px dashed rgba(255, 255, 255, 0.22);
    pointer-events: none;
  }
  .empty.target {
    color: #ddd;
    border-color: var(--accent);
  }
  .empty b {
    display: block;
    font-weight: 600;
  }
  .empty small {
    display: block;
    margin-top: 4px;
    font-size: 0.78rem;
    opacity: 0.85;
  }
  .thead {
    position: absolute;
    top: 0;
    left: 0;
    right: 0;
    z-index: 3;
    display: flex;
    align-items: center;
    gap: 2px;
    padding: 2px 4px 2px 10px;
    color: #fff;
    background: linear-gradient(rgba(0, 0, 0, 0.7), transparent);
    opacity: 0;
    transition: opacity 0.15s;
    touch-action: none;
  }
  .screen.active .thead {
    cursor: grab;
  }
  .screen:hover .thead,
  .screen:focus-within .thead {
    opacity: 1;
  }
  .thead button {
    color: #fff;
  }
  .screen {
    position: relative;
    display: flex;
    justify-content: center;
    background: #000;
  }
  video.aohide {
    visibility: hidden; /* dev110 audio only: no picture paint, the sound plays on */
  }
  video {
    display: block;
    width: 100%;
    aspect-ratio: 16 / 9;
    background: #000;
  }
  .docked video {
    max-height: var(--dock-h, 55vh);
  }
  /* Idle (SeekBar.svelte auto-hide): the cursor and the tile's overlays go with the bar; a focused one stays */
  .screen:global(.idle),
  .screen:global(.idle) video {
    cursor: none;
  }
  .screen:global(.idle) .grab:not(:focus-visible),
  .screen:global(.idle) .exit:not(:focus-visible),
  .screen:global(.idle) .trk:not(:focus-within),
  .screen:global(.idle) .thead:not(:focus-within) {
    opacity: 0;
  }
  @media (prefers-reduced-motion: reduce) {
    .grab,
    .exit,
    .trk,
    .thead {
      transition: none;
    }
  }
  .head {
    display: flex;
    align-items: center;
    gap: 2px;
    height: 36px;
    padding: 0 4px 0 10px;
    cursor: move;
    touch-action: none;
    user-select: none;
  }
  .title {
    flex: 1;
    min-width: 0;
    font-size: 0.85rem;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  button {
    flex: none;
    display: grid;
    place-items: center;
    width: 30px;
    height: 30px;
    padding: 0;
    color: var(--text);
    background: none;
    border: 0;
    border-radius: 8px;
    cursor: pointer;
  }
  button:hover {
    background: var(--hover);
  }
  .vol {
    width: 64px;
    accent-color: var(--accent);
  }
  svg {
    width: 18px;
    height: 18px;
    fill: none;
    stroke: currentColor;
    stroke-width: 1.8;
    stroke-linecap: round;
    stroke-linejoin: round;
  }
  .grab {
    position: absolute;
    top: 0;
    left: 0;
    right: 0;
    height: 28px;
    display: grid;
    place-items: center;
    cursor: grab;
    touch-action: none;
    opacity: 0;
    background: linear-gradient(rgba(0, 0, 0, 0.55), transparent);
    transition: opacity 0.15s;
  }
  .screen:hover .grab {
    opacity: 1;
  }
  .exit {
    position: absolute;
    top: 0;
    right: 4px;
    z-index: 3;
    color: #fff;
    opacity: 0;
    transition: opacity 0.15s;
  }
  .exit.pipb {
    right: 36px;
  }
  .exit.castb {
    right: 68px;
  }
  .exit:hover {
    background: rgba(255, 255, 255, 0.15);
  }
  .screen:hover .exit,
  .exit:focus-visible {
    opacity: 1;
  }
  .trk {
    position: absolute;
    top: 0;
    right: 38px;
    z-index: 3;
    opacity: 0;
    transition: opacity 0.15s;
  }
  .multi .trk {
    top: 32px;
    right: 4px;
  }
  .trk.fl {
    right: 4px;
  }
  .screen:hover .trk,
  .trk:focus-within {
    opacity: 1;
  }
  /* dev94: an open track menu / toolbox (fixed panels in this box) paints over the seek bar (z 4) */
  .trk:focus-within {
    z-index: 5;
  }
  .grab span {
    width: 40px;
    height: 4px;
    border-radius: 2px;
    background: rgba(255, 255, 255, 0.8);
  }
  .wait {
    position: absolute;
    left: 50%;
    top: 12px;
    transform: translateX(-50%);
    padding: 4px 12px;
    border-radius: 999px;
    font-size: 0.85em;
    color: #eee;
    background: rgba(0, 0, 0, 0.7);
    pointer-events: none;
  }
  .recdot {
    position: absolute;
    top: 10px;
    left: 10px;
    z-index: 3;
    width: 12px;
    height: 12px;
    border-radius: 50%;
    background: #e53935;
    box-shadow: 0 0 0 2px rgba(0, 0, 0, 0.45);
    pointer-events: none;
  }
  /* dev101 TV full screen: bigger dot, inside the overscan-safe area (6 vh / vw in the zoomed layout, about 4.5 % of the screen) */
  .player.tvfs .recdot {
    top: max(10px, 6vh);
    left: max(10px, 6vw);
    width: 18px;
    height: 18px;
    box-shadow: 0 0 0 3px rgba(0, 0, 0, 0.5);
  }
  .recacts {
    display: flex;
    gap: 8px;
  }
  .err {
    position: absolute;
    inset: 0;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 6px;
    padding: 12px;
    text-align: center;
    color: #eee;
    background: rgba(0, 0, 0, 0.75);
  }
  .err p {
    margin: 0;
    font-weight: 600;
  }
  .err.slow {
    background: rgba(0, 0, 0, 0.55);
  }
  .err small {
    color: #bbb;
    word-break: break-word;
  }
  .err small.src {
    color: #eee;
    font-variant-numeric: tabular-nums;
  }
  .retry {
    width: auto;
    padding: 6px 16px;
    font: inherit;
    color: var(--on-accent);
    background: var(--accent);
    border-radius: 999px;
  }
  .retry:hover {
    background: var(--accent);
  }
  .chip {
    position: absolute;
    left: 10px;
    bottom: 48px;
    z-index: 4;
    width: auto;
    height: auto;
    display: flex;
    gap: 6px;
    padding: 6px 12px;
    font: inherit;
    font-size: 0.85rem;
    color: #fff;
    background: rgba(0, 0, 0, 0.7);
    border: 1px solid rgba(255, 255, 255, 0.3);
    border-radius: 999px;
  }
  .chip:hover {
    background: rgba(0, 0, 0, 0.85);
  }
  .screen:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: -2px;
  }
  .overlay {
    position: absolute;
    inset: 0;
    margin: auto;
    width: 64px;
    height: 64px;
    border-radius: 50%;
    background: var(--accent);
    color: var(--on-accent);
  }
  .overlay:hover {
    background: var(--accent);
  }
  .overlay svg {
    width: 28px;
    height: 28px;
    fill: currentColor;
  }
  .grip {
    position: absolute;
    right: 0;
    bottom: 0;
    width: 16px;
    height: 16px;
    cursor: nwse-resize;
    touch-action: none;
    background: linear-gradient(135deg, transparent 50%, var(--accent) 50%);
    opacity: 0.7;
    z-index: 6;
  }
  @media (max-width: 700px) {
    .player.floating {
      left: auto !important;
      top: auto !important;
      right: 8px;
      bottom: calc(64px + env(safe-area-inset-bottom, 0px));
      width: 220px !important;
    }
    .head {
      cursor: default;
    }
    .vol,
    .grip {
      display: none;
    }
    /* narrow: spotlight full width on top, the others in a row under it */
    .tiles.spot2 {
      grid-template-columns: repeat(4, minmax(0, 1fr));
    }
    .tiles.spot4 {
      grid-template-columns: repeat(3, minmax(0, 1fr));
    }
    .spot .screen {
      grid-column: auto;
      grid-row: 2;
    }
    .spot2 .screen:not(.sp) {
      grid-column: 2 / span 2;
    }
    .spot .screen.sp,
    .spot4 .screen.sp {
      grid-column: 1 / -1;
      grid-row: 1;
    }
  }
  /* dev142 TV mini card (side spot on other pages). Bottom right inside the page gutter (main.tvside), so it never
     covers a row / rail focus target. The video stays square and unclipped (TV WebViews show video through a hole
     in the page: no radius / overflow clip / transform / opacity on it); the rounded frame is a ::before behind the
     tiles, and only it and the caption animate in (opacity / transform, once). Focus: the card's own ring. */
  :global(html.tv) .player.tvmini {
    top: auto !important;
    left: auto !important;
    right: 20px !important;
    bottom: 24px !important;
    width: var(--tvside-w, 320px) !important;
    box-sizing: border-box;
    padding: 6px;
    background: transparent;
    border: 0;
    box-shadow: none;
    overflow: visible;
  }
  :global(html.tv) .player.tvmini::before {
    content: '';
    position: absolute;
    top: 0;
    right: 0;
    bottom: 0;
    left: 0;
    z-index: -1;
    background: #15171c;
    border: 1px solid rgba(255, 255, 255, 0.14);
    border-radius: 14px;
    box-shadow: 0 10px 28px rgba(0, 0, 0, 0.55);
    animation: mframe 0.18s ease-out;
  }
  :global(html.tv) .player.tvmini:focus-within::before {
    border-color: #fff;
    box-shadow: 0 0 0 4px var(--accent), 0 10px 28px rgba(0, 0, 0, 0.55);
  }
  :global(html.tv) .player.tvmini .screen:focus-visible::after {
    display: none; /* the card rings itself */
  }
  /* dev143: no controls on the card: pointer + a lighter frame on hover, a click / OK = full screen */
  :global(html.tv) .player.tvmini .screen,
  :global(html.tv) .player.tvmini .mcap {
    cursor: pointer;
  }
  :global(html.tv) .player.tvmini:hover::before {
    border-color: rgba(255, 255, 255, 0.42);
  }
  /* dev143 native mini (html.npm, npVer 9): the app draws under the page, seen through a hole over the video
     (nativeplay.js .nphole, radius 9). The frame turns see-through and the card colour comes from a 5 px ring
     around the video (outer radius 14 = the frame's) and the caption strip, so the card stays opaque around the
     picture and nothing else lets the video show through. */
  :global(html.npm) .player.tvmini::before {
    background: transparent;
  }
  :global(html.npm) .player.tvmini .screen {
    border-radius: 9px;
    box-shadow: 0 0 0 5px #15171c;
  }
  :global(html.npm) .player.tvmini .mcap {
    background: #15171c;
    box-shadow: -5px 0 0 #15171c, 5px 0 0 #15171c, 0 5px 0 #15171c;
  }
  .mcap {
    position: relative;
    display: flex;
    align-items: center;
    gap: 10px;
    height: 52px;
    padding: 7px 4px 0;
    color: #fff;
    animation: mcap 0.22s ease-out;
  }
  .mlogo {
    flex: none;
    width: 40px;
    height: 30px;
    object-fit: contain;
  }
  .mtxt {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    line-height: 1.25;
  }
  .mtxt b,
  .mtxt small {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .mtxt b {
    font-size: 0.92rem;
    font-weight: 600;
  }
  .mtxt small {
    font-size: 0.78rem;
    color: rgba(255, 255, 255, 0.68);
  }
  .mlive {
    flex: none;
    padding: 2px 7px;
    border-radius: 4px;
    font-size: 0.66rem;
    font-weight: 700;
    letter-spacing: 0.04em;
    color: #fff;
    background: #d32f2f;
  }
  .mbar {
    position: absolute;
    top: 0;
    left: 0;
    right: 0;
    height: 3px;
    border-radius: 2px;
    background: rgba(255, 255, 255, 0.16);
    overflow: hidden;
  }
  .mbar i {
    display: block;
    height: 100%;
    background: var(--accent);
    transform-origin: 0 50%;
  }
  @keyframes mframe {
    from {
      opacity: 0;
      transform: scale(0.96);
    }
  }
  @keyframes mcap {
    from {
      opacity: 0;
      transform: translateY(6px);
    }
  }
  @media (prefers-reduced-motion: reduce) {
    :global(html.tv) .player.tvmini::before,
    .mcap {
      animation: none;
    }
  }
  /* dev113: the Cast / AirPlay button while playing on a remote device */
  button.on {
    color: var(--accent);
  }
</style>
